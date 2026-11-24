"""Local integration harness with SQLite projects and session history."""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import logging
import os
import re
import shutil
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .bedrock_gateway import configured_gateway, GatewayConfigurationError
from .decision_workflow import SessionDecisionWorkflow
from .documents import MAX_FILE_BYTES, parse_document
from .embeddings import configured_embedding_provider
from .mariadb_vector_store import open_vector_store
from .question_generation import EvidenceExcerpt, QuestionGenerator
from .session_policy import AnswerStatus, InputQuality, SessionFailureBudget, QuestionCandidate, select_next_question
from . import lab_store

logger = logging.getLogger('ptssam.lab')

router = APIRouter(prefix='/api/lab')
_sessions: dict[str, dict] = {}
_sessions_lock = threading.Lock()


class AnswerBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    transcript: str = Field(min_length=1, max_length=30000)


class ProjectBody(BaseModel):
    title: str = Field(min_length=1, max_length=255)


@router.get('/projects')
def projects():
    return {'projects': lab_store.list_projects()}


@router.post('/projects')
def create_project(body: ProjectBody):
    try:
        return {'project': lab_store.create_project(body.title)}
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


@router.patch('/projects/{project_id}')
def update_project(project_id: str, body: ProjectBody):
    try:
        return {'project': lab_store.update_project(project_id, body.title)}
    except KeyError:
        return JSONResponse({'error': '프로젝트를 찾을 수 없습니다.'}, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


@router.delete('/projects/{project_id}')
def delete_project(project_id: str):
    try:
        lab_store.delete_project(project_id)
        return {'deleted': True}
    except KeyError:
        return JSONResponse({'error': '프로젝트를 찾을 수 없습니다.'}, status_code=404)


@router.get('/projects/{project_id}/sessions')
def project_sessions(project_id: str):
    if lab_store.get_project(project_id) is None:
        return JSONResponse({'error': '프로젝트를 찾을 수 없습니다.'}, status_code=404)
    return {'sessions': lab_store.list_sessions(project_id)}


@router.get('/sessions')
def sessions():
    return {'sessions': lab_store.list_sessions()}


def _serialize_session(session: dict) -> dict:
    return {**{key: value for key, value in session.items() if key not in {'lock', 'budget', 'completed'}},
            'failure_counts': session['budget'].snapshot(), 'completed': sorted(session['completed'])}


def _persist_session(session_id: str, session: dict) -> None:
    lab_store.save_session(session_id, _serialize_session(session))


def _get_session(session_id: str) -> dict | None:
    # Always check persisted ownership before consulting the shared process cache.
    state = lab_store.get_session(session_id)
    if state is None:
        return None
    with _sessions_lock:
        session = _sessions.get(session_id)
        if session is None:
            counts = state.pop('failure_counts', {})
            session = {**state, 'budget': SessionFailureBudget(_counts=counts),
                       'completed': set(state.get('completed', [])), 'lock': threading.Lock()}
            _sessions[session_id] = session
        return session


def parse_qas(text: str) -> list[tuple[str, str | None]]:
    """Extract explicit Q/A blocks; never invent missing questions."""
    pattern = re.compile(r'(?im)^\s*(?:#{1,6}\s*)?(?:Q(?:uestion)?\s*\d*|질문\s*\d*)[.：:\-]\s*(?:\[[^\]]+\]\s*)?(.+?)\s*$')
    matches = list(pattern.finditer(text))
    result = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        answer = text[match.end():end].strip()
        answer = re.sub(r'^(?:A(?:nswer)?|답변|답)\s*[.：:\-]\s*', '', answer, flags=re.I)
        result.append((match.group(1).strip(), answer or None))
    return result


def public_question(question: dict | None) -> dict | None:
    if question is None:
        return None
    return {'id': question['id'], 'text': question['question_text'], 'criterion_key': question['criterion_key']}


@router.get('/status')
def lab_status():
    required = ('BEDROCK_OPENAI_BASE_URL', 'BEDROCK_API_KEY', 'BEDROCK_MODEL_INITIAL_QUESTIONS', 'BEDROCK_MODEL_SESSION_UPDATES')
    model_dir = Path(__file__).resolve().parents[2] / 'models' / 'voice'
    sherpa = bool(importlib.util.find_spec('sherpa_onnx'))
    stt = []
    if shutil.which('ffmpeg'):
        if sherpa and (model_dir / 'sherpa-onnx-streaming-zipformer-korean-2024-06-16' / 'encoder-epoch-99-avg-1.int8.onnx').is_file():
            stt.append('zipformer-ko')
        if sherpa and (model_dir / 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17' / 'model.int8.onnx').is_file():
            stt.append('sensevoice')
        if importlib.util.find_spec('faster_whisper') and (Path.home() / '.cache/huggingface/hub/models--Systran--faster-whisper-small').exists():
            stt.append('faster-whisper')
        if importlib.util.find_spec('faster_whisper') and (Path.home() / '.cache/huggingface/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo').exists():
            stt.append('faster-whisper-turbo')
    provider = os.environ.get('PTSSAM_AI_PROVIDER', 'bedrock').strip().lower()
    bedrock_available = all(os.environ.get(name, '').strip() for name in required)
    ai_available = bool(os.environ.get('OPENAI_API_KEY', '').strip()) if provider == 'openai' else (bedrock_available if provider == 'bedrock' else False)
    embedding_available = importlib.util.find_spec('sentence_transformers') is not None
    remote = bool(os.environ.get('PTSSAM_INFERENCE_URL', '').strip())
    if remote:
        try:
            from .inference_client import InferenceClient
            remote_status = InferenceClient(timeout=2).readiness()
            provider = remote_status.get('provider', 'unknown')
            ai_available = remote_status.get('status') == 'configuration_present'
            embedding_available = bool(remote_status.get('embedding_loaded'))
        except Exception:
            ai_available = False
            embedding_available = False
    embed_remote = bool(os.environ.get('PTSSAM_EMBED_URL', '').strip())
    if embed_remote:
        try:
            from .embeddings import configured_embedding_provider
            embedding_available = bool(configured_embedding_provider().readiness().get('embedding_loaded'))
        except Exception:
            embedding_available = False
    return {'provider': provider, 'ai_available': ai_available, 'bedrock_available': bedrock_available,
            'inference_remote': remote, 'embedding_remote': embed_remote,
            'tts_available': bool(os.environ.get('OPENAI_API_KEY', '').strip()),
            'stt_models': stt,
            'embedding': 'BAAI/bge-m3',
            'embedding_runtime_available': embedding_available}


class QuestionGenerationFailed(RuntimeError):
    pass


SIMILARITY_THRESHOLD = 0.85
MAX_PROPAGATION_CANDIDATES = 5


def _question_store(session_id: str, project_id: str | None, provider):
    return open_vector_store(namespace=f'q:{session_id}', model_id=provider.model_id,
                             dimensions=provider.dimensions, kind='QUESTION',
                             project_id=project_id, session_id=session_id)


def _index_questions(session_id: str, project_id: str | None, questions: list[dict], *, origin: str, provider) -> None:
    if not questions:
        return
    vectors = provider.embed([item['question_text'] for item in questions])
    _question_store(session_id, project_id, provider).upsert_many([
        (item['id'], vector.vector, {'question_id': item['id'], 'criterion_key': item['criterion_key'],
                                     'question_text': item['question_text'], 'origin': origin})
        for item, vector in zip(questions, vectors, strict=True)])


def _propagate_similar(session: dict, session_id: str, current: dict, transcript: str, workflow, provider) -> list[dict]:
    """After a COMPLETE answer, mark verified-equivalent unasked questions complete too.

    Vector search (cosine >= 0.85) only nominates candidates; Luna must confirm the same
    criterion/answer scope, and the server guard in verify_similarity_candidate has the final say.
    """
    asked = {item['question']['id'] for item in session.get('history', [])} | {current['id']}
    status = session.setdefault('question_status', {})
    query = provider.embed([current['question_text']])[0]
    matches = _question_store(session_id, session.get('project_id'), provider).query(
        vector=query.vector, filters={}, limit=MAX_PROPAGATION_CANDIDATES + 10)
    by_id = {item['id']: item for item in session['questions']}
    candidates = [m for m in matches if m['score'] >= SIMILARITY_THRESHOLD and m['vector_id'] in by_id
                  and m['vector_id'] not in asked and status.get(m['vector_id']) != 'complete'][:MAX_PROPAGATION_CANDIDATES]

    def verify(match):
        question = by_id[match['vector_id']]
        try:
            decision, _ = workflow.verify_similarity_candidate(
                candidate_question_id=question['id'], candidate_criterion_key=question['criterion_key'],
                answered_criterion_key=current['criterion_key'], answer_transcript=transcript,
                candidate_question_text=question['question_text'], cosine_similarity=round(match['score'], 4))
            return question, decision
        except Exception:
            logger.exception('similarity verification failed for %s', question['id'])
            return question, None

    with ThreadPoolExecutor(max_workers=max(1, len(candidates))) as pool:
        results = list(pool.map(verify, candidates)) if candidates else []
    records = []
    for question, decision in results:
        if decision is None:
            continue
        record = {'source_question_id': current['id'], 'question_id': question['id'],
                  'question_text': question['question_text'], 'cosine_similarity': decision['cosine_similarity'],
                  'semantic_relation': decision['semantic_relation'], 'propagated': decision['propagate_status'],
                  'reason': decision['reason']}
        if decision['propagate_status']:
            status[question['id']] = 'complete'
        records.append(record)
    session.setdefault('propagations', []).extend(records)
    return records


def _prepare(files: list[tuple[str, str, bytes]], project_id: str | None = None) -> dict:
    if project_id and lab_store.get_project(project_id) is None:
        raise ValueError('프로젝트를 찾을 수 없습니다.')
    gateway = configured_gateway()
    with tempfile.TemporaryDirectory(prefix='ptssam-lab-') as directory:
        parsed = []
        for index, (name, kind, data) in enumerate(files):
            suffix = Path(name).suffix.lower()
            if suffix not in {'.txt', '.md', '.pdf', '.docx'}:
                raise ValueError('PDF, DOCX, TXT, Markdown 파일을 지원합니다.')
            path = Path(directory) / f'{index}{suffix}'
            path.write_bytes(data)
            parsed.append(parse_document(path, file_id=f'{kind.lower()}-{index}', source_type=kind))
        qa_text = '\n'.join(item.quote for item in parsed[2].excerpts)
        qas = parse_qas(qa_text)
        if not qas:
            raise ValueError('예상 Q&A에서 Q1. 질문 / A: 답변 형식을 찾지 못했습니다.')
        # Embed the supplied source excerpts with the selected BGE-M3 model.
        excerpts = [item for doc in parsed for item in doc.excerpts]
        provider = configured_embedding_provider()
        # Persist evidence vectors keyed by the upload's content hash, so re-uploading the same
        # RFP/proposal/QA set (next practice round) reuses the stored embeddings.
        digest = hashlib.sha256()
        for name, kind, data in files:
            digest.update(kind.encode()); digest.update(hashlib.sha256(data).digest())
        doc_namespace = f'doc:{digest.hexdigest()[:40]}'
        vector_store = open_vector_store(namespace=doc_namespace, model_id=provider.model_id,
                                         dimensions=provider.dimensions, kind='DOCUMENT', project_id=project_id)
        reused_vectors = vector_store.count() == len(excerpts)
        if not reused_vectors:
            vectors = provider.embed([item.quote for item in excerpts])
            vector_store.upsert_many([(str(index), vector.vector, item.as_dict())
                                      for index, (item, vector) in enumerate(zip(excerpts, vectors, strict=True))])
        generator = QuestionGenerator(gateway)
        # Retrieve evidence up front (local, fast), then generate all QA batches concurrently:
        # each initial-25 call takes 1~3 minutes, so sequential generation multiplied the wait.
        jobs = []
        for qa_index, (question, answer) in enumerate(qas, 1):
            query = provider.embed([question])[0]
            matches = vector_store.query(vector=query.vector, filters={}, limit=min(12, len(excerpts)))
            jobs.append((qa_index, question, answer, [EvidenceExcerpt(**match['metadata']) for match in matches]))

        def generate(job):
            qa_index, question, answer, evidence = job
            try:
                return generator.generate_initial_25(expected_qa_item_id=str(qa_index), expected_question=question,
                                                     expected_answer=answer, evidence=evidence), None
            except Exception as exc:
                logger.exception('initial question generation failed for expected QA %s', qa_index)
                return None, f'Q{qa_index}: {type(exc).__name__}: {exc}'

        workers = max(1, min(len(jobs), int(os.environ.get('PTSSAM_GENERATION_CONCURRENCY', '5'))))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(generate, jobs))
        questions = []
        model_id = ''
        failures = [error for _, error in outcomes if error]
        for result, _ in outcomes:
            if result is None:
                continue
            model_id = result.model_id
            for item in result.data['questions']:
                questions.append({**item, 'id': str(uuid.uuid4())})
        if not questions:
            raise QuestionGenerationFailed('; '.join(failures))
    session_id = str(uuid.uuid4())
    # Index every question so similar-question status propagation can find candidates.
    _index_questions(session_id, project_id, questions, origin='INITIAL', provider=provider)
    with _sessions_lock:
        _sessions[session_id] = {'questions': questions, 'index': 0, 'budget': SessionFailureBudget(),
                                 'completed': set(), 'history': [], 'ended': False, 'lock': threading.Lock(),
                                 'project_id': project_id, 'doc_namespace': doc_namespace,
                                 'question_status': {}, 'propagations': []}
        _persist_session(session_id, _sessions[session_id])
    return {'session_id': session_id, 'question': public_question(questions[0]), 'question_count': len(questions),
            'expected_qa_count': len(qas), 'evidence_count': len(excerpts), 'model': model_id,
            'project_id': project_id,
            'notices': [f"BGE-M3 근거 검색 및 {os.environ.get('PTSSAM_AI_PROVIDER', 'bedrock')} 질문 생성",
                        f"벡터 DB({os.environ.get('PTSSAM_VECTOR_BACKEND', 'sqlite')})에 근거 {len(excerpts)}개"
                        f"{'(기존 임베딩 재사용)' if reused_vectors else ''}·질문 {len(questions)}개 저장",
                        '세션 이력은 로컬 SQLite에 저장됩니다.']
                       + ([f'예상 Q&A {len(failures)}개 문항은 질문 생성에 실패해 제외했습니다.'] if failures else [])}


@router.post('/prepare')
async def prepare(rfp: UploadFile = File(...), proposal: UploadFile = File(...), expected_qa: UploadFile = File(...), project_id: str | None = Form(default=None)):
    files = []
    for upload, kind in ((rfp, 'RFP'), (proposal, 'PROPOSAL'), (expected_qa, 'EXPECTED_QA')):
        data = await upload.read(MAX_FILE_BYTES + 1)
        if not data or len(data) > MAX_FILE_BYTES:
            return JSONResponse({'error': '파일은 비어 있지 않아야 하며 25MB를 넘을 수 없습니다.'}, status_code=400)
        files.append((upload.filename or '', kind, data))
    try:
        return await asyncio.to_thread(_prepare, files, project_id or None)
    except GatewayConfigurationError as exc:
        return JSONResponse({'error': str(exc)}, status_code=503)
    except (ValueError, UnicodeError) as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
    except QuestionGenerationFailed as exc:
        return JSONResponse({'error': f'AI 질문 생성에 실패했습니다. ({str(exc)[:300]})'}, status_code=502)
    except Exception as exc:
        logger.exception('prepare failed')
        return JSONResponse({'error': f'문서 처리 또는 AI 질문 생성에 실패했습니다. ({type(exc).__name__}: {str(exc)[:200]})'}, status_code=502)


def _followup_evidence(session: dict, current: dict, transcript: str, missing_points: list[str], provider) -> list:
    """Current question's evidence plus excerpts retrieved for what the answer left out."""
    evidence = [EvidenceExcerpt(**item) for item in current['evidence_refs']]
    namespace = session.get('doc_namespace')
    if not namespace:
        return evidence
    try:
        query = provider.embed(['\n'.join([current['question_text'], *missing_points, transcript[:500]])])[0]
        store = open_vector_store(namespace=namespace, model_id=provider.model_id, dimensions=provider.dimensions)
        for match in store.query(vector=query.vector, filters={}, limit=6):
            item = EvidenceExcerpt(**match['metadata'])
            if item not in evidence:
                evidence.append(item)
    except Exception:
        logger.exception('follow-up evidence retrieval failed; using the question evidence only')
    return evidence[:12]


def _answer(body: AnswerBody) -> dict:
    if not body.transcript.strip():
        raise ValueError('답변 전사가 비어 있습니다.')
    session = _get_session(body.session_id)
    if session is None:
        raise KeyError('세션을 찾지 못했습니다. 자료를 다시 준비해 주세요.')
    with session['lock']:
        index = session['index']
        if index is None or session.get('ended', False):
            raise ValueError('이미 종료된 세션입니다.')
        current = session['questions'][index]
        gateway = configured_gateway()
        workflow = SessionDecisionWorkflow(gateway)
        judgment, model_run = workflow.judge_answer(question_id=current['id'], criterion_key=current['criterion_key'],
            question_text=current['question_text'], answer_transcript=body.transcript,
            evidence=current['evidence_refs'])
        status = AnswerStatus(judgment['status'])
        failure = session['budget'].record(criterion_key=current['criterion_key'], input_quality=InputQuality.VALID_TRANSCRIPT,
                                            answer_status=status)
        session.setdefault('question_status', {})[current['id']] = status.value
        if status == AnswerStatus.COMPLETE:
            session['completed'].add(current['criterion_key'])
        notices = [failure.reason]
        provider = configured_embedding_provider()
        propagations = []
        if status == AnswerStatus.COMPLETE:
            try:
                propagations = _propagate_similar(session, body.session_id, current, body.transcript, workflow, provider)
                done = [item for item in propagations if item['propagated']]
                notices.append(f'유사 질문 {len(propagations)}개 검증 · {len(done)}개 완료 처리' if propagations
                               else '완료 처리할 유사 질문 후보(유사도 0.85 이상)가 없습니다.')
            except Exception:
                logger.exception('similar question propagation failed')
                notices.append('유사 질문 상태 전파에 실패해 이번 답변만 반영했습니다.')
        if status == AnswerStatus.INCOMPLETE and not failure.related_questions_blocked and judgment['missing_points']:
            try:
                generated = QuestionGenerator(gateway).generate_dynamic_questions(
                    criterion_key=current['criterion_key'], current_question=current['question_text'],
                    answer_transcript=body.transcript, missing_points=judgment['missing_points'],
                    evidence=_followup_evidence(session, current, body.transcript, judgment['missing_points'], provider),
                    already_asked=[item['question']['text'] for item in session.get('history', [])] + [current['question_text']],
                )
                additions = [{**item, 'id': str(uuid.uuid4())} for item in generated.data['questions']]
                # Generated follow-ups can only consume the current criterion's remaining budget.
                additions = [item for item in additions if item['criterion_key'] == current['criterion_key']]
                session['questions'][index + 1:index + 1] = additions
                _index_questions(body.session_id, session.get('project_id'), additions, origin='DYNAMIC', provider=provider)
                notices.append(f'추가 확인 질문 {len(additions)}개 생성')
            except Exception:
                logger.exception('dynamic question generation failed')
                notices.append('추가 질문 생성에 실패해 기존 질문 후보로 계속합니다.')
        session.setdefault('history', []).append({'question': public_question(current), 'transcript': body.transcript,
                                                'judgment': judgment})
        asked_ids = {item['question']['id'] for item in session['history']}
        last_status = {item['question']['criterion_key']: AnswerStatus(item['judgment']['status']) for item in session['history']}
        question_status = session.get('question_status', {})

        def candidate_status(item):
            # A question is complete only if it was answered or verified-similar to an answered one.
            # A criterion that is still INCOMPLETE keeps prioritising its other questions.
            if item['id'] in question_status:
                return AnswerStatus(question_status[item['id']])
            criterion = last_status.get(item['criterion_key'])
            return None if criterion == AnswerStatus.COMPLETE else criterion

        candidates = [QuestionCandidate(question_id=item['id'], criterion_key=item['criterion_key'],
                      status=candidate_status(item), priority=item.get('priority', 3),
                      failed_attempt_count=session['budget'].count_for(item['criterion_key']),
                      has_grounded_evidence=bool(item.get('evidence_refs')), asked=item['id'] in asked_ids)
                      for item in session['questions']]
        selection = select_next_question(candidates)
        next_index = next((i for i, item in enumerate(session['questions']) if item['id'] == selection.selected_question_id), None)
        session['index'] = next_index
        if next_index is None:
            session['ended'] = True
        _persist_session(body.session_id, session)
        question = session['questions'][next_index] if next_index is not None else None
        return {'judgment': judgment, 'question': public_question(question), 'failed_attempt_count': failure.failed_attempt_count,
                'model_run': model_run, 'propagations': propagations, 'notices': notices + [selection.why_selected]}


def _session_snapshot(session_id: str, *, end: bool = False) -> dict:
    session = _get_session(session_id)
    if session is None:
        raise KeyError('세션을 찾지 못했습니다. 자료를 다시 준비해 주세요.')
    with session['lock']:
        if end:
            session['ended'] = True
            session['index'] = None
            _persist_session(session_id, session)
        history = list(session.get('history', []))
        index = session['index']
        return {'session_id': session_id, 'question': public_question(session['questions'][index]) if index is not None else None,
                'question_count': len(session['questions']), 'answered_count': len(history), 'history': history,
                'ended': bool(session.get('ended', False)), 'project_id': session.get('project_id'),
                'report_available': lab_store.get_report(session_id) is not None,
                'notice': '대화 기록은 로컬 SQLite에 저장됩니다.'}


@router.get('/session/{session_id}')
async def get_session(session_id: str):
    try:
        return await asyncio.to_thread(_session_snapshot, session_id)
    except KeyError as exc:
        return JSONResponse({'error': str(exc)}, status_code=404)


@router.post('/session/{session_id}/end')
async def end_session(session_id: str):
    try:
        return await asyncio.to_thread(_session_snapshot, session_id, end=True)
    except KeyError as exc:
        return JSONResponse({'error': str(exc)}, status_code=404)


@router.post('/answer')
async def answer(body: AnswerBody):
    try:
        return await asyncio.to_thread(_answer, body)
    except KeyError as exc:
        return JSONResponse({'error': str(exc)}, status_code=404)
    except GatewayConfigurationError as exc:
        return JSONResponse({'error': str(exc)}, status_code=503)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
    except Exception:
        return JSONResponse({'error': 'AI 답변 판정에 실패했습니다. 잠시 후 다시 시도해 주세요.'}, status_code=502)
