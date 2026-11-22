"""v11 제안서 API (/api/proposals): upload → background analysis → READY question pool.

Analysis (one background thread per run, progress written to ``lab_projects``):
  문서 읽기(0→15) · 근거 색인(→30) · 평가 항목 추출(→40) · 심사위원 구성(→50) · 질문 생성(→95) · 완료(100)

Each run is identified by ``analysis_started_at``; every progress write is conditional on it, so a run
whose proposal was deleted or re-analysed stops at its next write instead of overwriting newer state.
A process restart cannot resume a thread, so ANALYZING rows left from a previous process are turned
into FAILED once per process (``recover_interrupted_analyses``) and retried via ``/reanalyze``.

Vector namespaces: document evidence ``doc:<project_id>:<files digest>``; the generated question pool
``pq:<project_id>`` (metadata: question_id, criterion_key, question_text, item_key, asker, ...), which the
rounds module uses for similar-question propagation.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
import operator
from typing import Annotated, Any, BinaryIO, TypedDict

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import lab_store
from .ai_log import log_context, set_log_fields
from .tracing import graph_context
from .bedrock_gateway import GatewayConfigurationError, StructuredOutputError, configured_gateway
from .documents import (MAX_UPLOAD_BYTES, UnsupportedDocumentError, _chunks, check_supported_extension,
                        extract_units, parse_document)
from .embeddings import EmbeddingConfigurationError, configured_embedding_provider
from .lab_auth import current_user
from .lab_backend import parse_qas
from .mariadb_vector_store import VectorStoreConfigurationError, open_vector_store
from .question_generation import (BASE_ROLES, JUDGE_KEYS, EvidenceExcerpt, QuestionGenerator, QuestionQualityError,
                                  _validate_grounding_and_uniqueness)
from . import alignment as alignment_rules

logger = logging.getLogger('ptssam.proposals')

INTERRUPTED_MESSAGE = '서버가 재시작되어 분석이 중단되었습니다. 다시 분석해 주세요.'
# (form field, file kind, Korean label); RFP and proposal are required on create. Expected Q&A is optional:
# without it the analysis drafts expected Q&A from the RFP and proposal (expected_qa_generation node).
UPLOAD_FIELDS = (('rfp', 'RFP', 'RFP'), ('proposal', 'PROPOSAL', '제안서'),
                 ('expected_qa', 'EXPECTED_QA', '예상 Q&A'), ('presentation', 'PRESENTATION', '발표 자료'))
REQUIRED_KINDS = ('RFP', 'PROPOSAL')
KIND_LABEL = {kind: label for _, kind, label in UPLOAD_FIELDS}
EMBED_BATCH = 64
MAX_RFP_EVALUATION_EVIDENCE = 40
EVIDENCE_PER_EXPECTED_QA = 12
EVIDENCE_TEXT_LIMIT = 20000
INDICATOR_LABEL = {'accuracy': ('정확성', '이'), 'logic': ('논리성', '이'), 'persuasion': ('설득력', '이'),
                   'attitude': ('대응 태도', '가')}
_PERSONAS_PATH = Path(__file__).resolve().parents[3] / 'docs' / 'judge-personas-v1.json'


def _ensure_recovered() -> None:
    if not _recovered:
        recover_interrupted_analyses()


router = APIRouter(prefix='/api/proposals', dependencies=[Depends(_ensure_recovered)])
_recovered = False
_recover_lock = threading.Lock()
_jobs: dict[str, threading.Thread] = {}


class AnalysisError(RuntimeError):
    """Failure whose message is already user-readable Korean."""


class _Superseded(Exception):
    """The proposal was deleted or a newer analysis run started; stop quietly."""


class _UploadRejected(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def recover_interrupted_analyses() -> int:
    """Mark ANALYZING rows from a previous process FAILED. Runs once per process (lead may call at startup)."""
    global _recovered
    with _recover_lock:
        if _recovered:
            return 0
        count = lab_store.mark_interrupted_analyses(INTERRUPTED_MESSAGE)
        _recovered = True
    if count:
        logger.warning('marked %d interrupted proposal analyses as FAILED', count)
    return count


def _owner() -> str | None:
    return current_user.get()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace(' ', 'T'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _d_day(presentation_date: str | None) -> int | None:
    try:
        return (date.fromisoformat(presentation_date) - date.today()).days if presentation_date else None
    except ValueError:
        return None


def _eta_sec(row: dict) -> int | None:
    if row['status'] == 'READY':
        return 0
    if row['status'] != 'ANALYZING':
        return None
    progress = row.get('progress') or 0
    started = _parse_time(row.get('analysis_started_at'))
    if progress < 5 or started is None:
        return None
    elapsed = max(0.0, (datetime.now(timezone.utc) - started).total_seconds())
    return max(1, round(elapsed * (100 - progress) / progress))


def _analysis(row: dict) -> dict:
    try:
        return json.loads(row.get('analysis_json') or '{}')
    except ValueError:
        return {}


def _files(project_id: str) -> list[dict]:
    return [{key: item[key] for key in ('id', 'kind', 'filename', 'size', 'pages')}
            for item in lab_store.list_project_files(project_id)]


def _not_found():
    return JSONResponse({'error': '제안서를 찾을 수 없습니다.'}, status_code=404)


# ---------------------------------------------------------------------------
# Practice-round summary for the list/detail (rounds are written by the rounds module)

def _report_ready(entry: dict) -> bool:
    report = entry.get('report')
    return isinstance(report, dict) and isinstance(report.get('indicators'), dict) and \
        entry['state'].get('status', 'REPORTED') == 'REPORTED'


def _indicator_avg(report: dict, key: str):
    value = (report.get('indicators') or {}).get(key)
    return value.get('avg') if isinstance(value, dict) else None


def _lowest_cell(report: dict) -> tuple[str | None, str, str | None] | None:
    """(item_key, indicator, item_name) with the lowest score in item_table, else the report's lowest indicator."""
    best = None
    for row in report.get('item_table') or []:
        for indicator in INDICATOR_LABEL:
            value = row.get(indicator)
            if isinstance(value, (int, float)) and (best is None or value < best[0]):
                best = (value, row.get('item_key'), indicator, row.get('name'))
    if best:
        return best[1], best[2], best[3]
    lowest = report.get('lowest_indicator')
    return (None, lowest, None) if lowest in INDICATOR_LABEL else None


def _warning(reports: list[dict]) -> str | None:
    """'보안 항목 질문의 정확성이 4회 내내 가장 낮습니다' when the same weakest cell repeats ≥3 rounds in a row."""
    cells = [_lowest_cell(report) for report in reports]
    if not cells or cells[-1] is None:
        return None
    last = cells[-1]
    streak = 0
    for cell in reversed(cells):
        if cell is None or cell[:2] != last[:2]:
            break
        streak += 1
    if streak < 3:
        return None
    label, josa = INDICATOR_LABEL[last[1]]
    prefix = f'{last[2]} 항목 질문의 ' if last[0] and last[2] else ''
    when = f'{streak}회 내내' if streak == len(cells) else f'최근 {streak}회 연속'
    return f'{prefix}{label}{josa} {when} 가장 낮습니다'


def _round_summary(project_id: str) -> dict:
    rounds = [entry for entry in lab_store.list_project_session_states(project_id)
              if entry['state'].get('kind') == 'round']
    rounds.sort(key=lambda entry: (entry['state'].get('round_no') or 0, entry['created_at']))
    practiced = [entry['state'].get('started_at') or entry['created_at'] for entry in rounds]
    reported = [entry for entry in rounds if _report_ready(entry)]
    latest = None
    if reported:
        entry = reported[-1]
        # Scores/lowest come from round_reports so the card matches report and dashboard
        # (10-point integers, fixed tie order accuracy>logic>persuasion>attitude).
        from . import round_reports
        report = round_reports.normalize_report(entry['report'])
        indicators = {key: _indicator_avg(report, key) for key in INDICATOR_LABEL}
        lowest_key = round_reports.lowest_indicator(report.get('indicators'))
        lowest = None
        if lowest_key:
            raw = (report.get('indicators') or {}).get(lowest_key) or {}
            lowest = {'key': lowest_key, 'value': indicators[lowest_key], 'delta': raw.get('delta')}
        latest = {'round_id': entry['id'], 'round_no': entry['state'].get('round_no') or report.get('round_no'),
                  'indicators': indicators, 'lowest': lowest, 'rfp_score': report.get('rfp_score'),
                  'warning': _warning([round_reports.normalize_report(item['report']) for item in reported])}
    return {'round_count': len(rounds), 'last_practiced_at': max(practiced) if practiced else None, 'latest': latest}


def _list_item(row: dict) -> dict:
    summary = _round_summary(row['id'])
    return {'id': row['id'], 'title': row['title'], 'presentation_date': row['presentation_date'],
            'd_day': _d_day(row['presentation_date']), 'status': row['status'], 'progress': row['progress'] or 0,
            'stage': row['stage'], 'error': row['error'], 'eta_sec': _eta_sec(row),
            'round_count': summary['round_count'], 'last_practiced_at': summary['last_practiced_at'],
            'created_at': row['created_at'], 'latest': summary['latest'],
            # The UI counts the analysis estimate (3→2→1 min) from this; 'has_presentation' adds the 4th file label.
            'analysis_started_at': row.get('analysis_started_at'),
            'has_presentation': any(f['kind'] == 'PRESENTATION' for f in lab_store.list_project_files(row['id'])),
            # False → the analysis drafts expected Q&A itself; the UI labels it "예상 Q&A 자동 생성".
            'has_expected_qa': any(f['kind'] == 'EXPECTED_QA' for f in lab_store.list_project_files(row['id'])),
            'alignment_summary': (_analysis(row).get('alignment_summary') if row['status'] == 'READY' else None)}


def _detail(row: dict) -> dict:
    # Items/judges/questions are only meaningful for a finished analysis of the current files.
    analysis = _analysis(row) if row['status'] == 'READY' else {}
    files = _files(row['id'])
    file_names = {f['id']: f['filename'] for f in files}
    return {'id': row['id'], 'title': row['title'], 'presentation_date': row['presentation_date'],
            'd_day': _d_day(row['presentation_date']), 'status': row['status'], 'progress': row['progress'] or 0,
            'stage': row['stage'], 'error': row['error'], 'eta_sec': _eta_sec(row), 'created_at': row['created_at'],
            'files': files, 'evaluation_items': analysis.get('evaluation_items', []),
            'judges': analysis.get('judges', []), 'question_count': len(analysis.get('questions', [])),
            'round_count': _round_summary(row['id'])['round_count'],
            # None = analysed before the alignment step existed (re-analyse to get it).
            'alignment_summary': analysis.get('alignment_summary'),
            'alignment_status': analysis.get('alignment_status'),
            'alignment': [_public_finding(finding, file_names) for finding in analysis.get('alignment', [])],
            'gap_question_count': analysis.get('gap_question_count', 0),
            # 'UPLOAD' | 'GENERATED' (None while analysing or for analyses made before generation existed).
            'expected_qa_source': analysis.get('expected_qa_source')
                                  or (None if not analysis else 'UPLOAD'),
            'has_expected_qa_file': any(f['kind'] == 'EXPECTED_QA' for f in files),
            'expected_qa': [{'index': item['index'], 'question': item['question'], 'answer': item.get('answer'),
                             'item_key': item.get('item_key'),
                             'evidence_refs': [_public_ref(ref, file_names) for ref in item.get('evidence_refs', [])]}
                            for item in analysis.get('generated_expected_qa', [])]}


def _public_ref(ref: dict, files: dict) -> dict:
    base, _ = _split_locator(ref.get('locator', ''))
    return {'file_id': ref['file_id'], 'file_name': files.get(ref['file_id']), 'source_type': ref['source_type'],
            'locator': ref['locator'], 'label': _locator_label(base, ref.get('section')),
            'section': ref.get('section'), 'quote': ref['quote']}


def _public_finding(finding: dict, files: dict) -> dict:
    return {'id': finding['id'], 'requirement': finding['requirement'], 'item_key': finding.get('item_key'),
            'status': finding['status'], 'severity': finding.get('severity'), 'reason': finding['reason'],
            'mandatory': finding.get('mandatory'), 'guard': finding.get('guard'),
            'rfp_ref': _public_ref(finding['rfp_ref'], files),
            'proposal_refs': [_public_ref(ref, files) for ref in finding.get('proposal_refs', [])]}


# ---------------------------------------------------------------------------
# Upload handling

def _upload_present(upload) -> bool:
    return upload is not None and not isinstance(upload, str) and bool(getattr(upload, 'filename', ''))


def _validate_uploads(uploads: dict[str, Any], *, required: bool) -> dict[str, str]:
    errors = {}
    for field, kind, label in UPLOAD_FIELDS:
        upload = uploads.get(field)
        if not _upload_present(upload):
            if required and kind in REQUIRED_KINDS:
                errors[field] = f'{label} 파일을 올려 주세요.'
            continue
        try:
            check_supported_extension(upload.filename)
        except UnsupportedDocumentError as exc:
            errors[field] = str(exc)
            continue
        size = getattr(upload, 'size', None)
        if size is not None and size > MAX_UPLOAD_BYTES:
            errors[field] = '파일당 최대 400MB까지 올릴 수 있습니다.'
        elif size == 0:
            errors[field] = '빈 파일은 올릴 수 없습니다.'
    return errors


def _files_dir(project_id: str) -> Path:
    return lab_store.data_root() / 'files' / project_id


def _store_upload(project_id: str, field: str, kind: str, filename: str, source: BinaryIO) -> dict:
    """Copy one upload to disk in 1 MiB chunks, enforcing the 400MB limit while streaming."""
    extension = check_supported_extension(filename)
    file_id = str(uuid.uuid4())
    directory = _files_dir(project_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{file_id}{extension}'
    size = 0
    try:
        with path.open('wb') as target:
            while True:
                block = source.read(1024 * 1024)
                if not block:
                    break
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise _UploadRejected(field, '파일당 최대 400MB까지 올릴 수 있습니다.')
                target.write(block)
        if size == 0:
            raise _UploadRejected(field, '빈 파일은 올릴 수 없습니다.')
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    name = Path(filename.replace('\\', '/')).name[:255] or f'{kind.lower()}{extension}'
    return {'file_id': file_id, 'kind': kind, 'filename': name, 'size': size, 'stored_path': str(path)}


def _save_all(project_id: str, sources: dict[str, tuple[str, str, BinaryIO]]) -> list[dict]:
    """sources: kind -> (field, filename, fileobj). All or nothing: on failure, written blobs are removed."""
    saved = []
    try:
        for kind, (field, filename, source) in sources.items():
            saved.append(_store_upload(project_id, field, kind, filename, source))
    except BaseException:
        for item in saved:
            Path(item['stored_path']).unlink(missing_ok=True)
        raise
    for item in saved:
        lab_store.add_project_file(project_id, **item)
    return saved


def _remove_files(rows: list[dict]) -> None:
    for row in rows:
        try:
            Path(row['stored_path']).unlink(missing_ok=True)
        except OSError:
            logger.exception('could not remove stored file %s', row['stored_path'])


def _sources_from_uploads(uploads: dict[str, Any]) -> dict[str, tuple[str, str, BinaryIO]]:
    return {kind: (field, uploads[field].filename, uploads[field].file)
            for field, kind, _ in UPLOAD_FIELDS if _upload_present(uploads.get(field))}


def _validate_title(title: str) -> str:
    title = (title or '').strip()
    if not title or len(title) > 255:
        raise ValueError('제안서 이름은 1~255자여야 합니다.')
    return title


def _validate_date(value: str | None) -> str | None:
    value = (value or '').strip()
    if not value:
        return None
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    raise ValueError('발표일은 YYYY-MM-DD 형식이어야 합니다.')


def create_proposal(owner_id: str | None, title: str, presentation_date: str | None,
                    sources: dict[str, tuple[str, str, BinaryIO]]) -> str:
    """Create a proposal from already-validated sources (kind -> (field, filename, fileobj)) and start analysis."""
    title = _validate_title(title)
    presentation_date = _validate_date(presentation_date)
    missing = [kind for kind in REQUIRED_KINDS if kind not in sources]
    if missing:
        raise ValueError(f'필수 파일이 없습니다: {", ".join(KIND_LABEL[kind] for kind in missing)}')
    token = _now()
    project_id = lab_store.create_proposal(title, presentation_date, owner_id, token)
    try:
        _save_all(project_id, sources)
    except BaseException:
        lab_store.soft_delete_proposal(project_id, None)
        shutil.rmtree(_files_dir(project_id), ignore_errors=True)
        raise
    _start_analysis(project_id, token)
    return project_id


def _restart_analysis(project_id: str) -> str:
    token = _now()
    lab_store.update_proposal(project_id, status='ANALYZING', progress=0, stage='문서 읽기', error=None,
                              analysis_started_at=token)
    _start_analysis(project_id, token)
    return token


def _start_analysis(project_id: str, token: str) -> None:
    thread = threading.Thread(target=run_analysis, args=(project_id, token), daemon=True,
                              name=f'proposal-analysis-{project_id[:8]}')
    _jobs[project_id] = thread
    thread.start()


# ---------------------------------------------------------------------------
# Vector cleanup (the store classes expose no delete; handle both backends here)

def _like_prefix(prefix: str) -> str:
    """LIKE pattern matching `prefix` literally (escape char backslash) followed by anything."""
    return prefix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def _delete_vectors(*, namespaces: list[str] = (), prefixes: list[str] = (), project_id: str | None = None,
                    session_id: str | None = None) -> None:
    backend = os.environ.get('PTSSAM_VECTOR_BACKEND', 'sqlite').strip().lower()
    namespaces, prefixes = list(namespaces), list(prefixes)
    if backend == 'sqlite':
        path = Path(os.environ.get('PTSSAM_VECTOR_DB_PATH', '~/.local/share/ptssam/vectors.sqlite3')).expanduser()
        if not path.exists():
            return
        clauses = ['namespace=?'] * len(namespaces) + ["namespace LIKE ? ESCAPE '\\'"] * len(prefixes)
        if not clauses:
            return
        params = namespaces + [_like_prefix(prefix) for prefix in prefixes]
        where = ' OR '.join(clauses)
        with sqlite3.connect(path, timeout=10) as db:
            try:
                db.execute(f'DELETE FROM local_vectors WHERE {where}', params)
                db.execute(f'DELETE FROM vector_namespaces WHERE {where}', params)
            except sqlite3.OperationalError as exc:
                if 'no such table' not in str(exc):
                    raise
        return
    if backend == 'mariadb':
        import pymysql
        from .mariadb_vector_store import _connection_settings
        clauses = ['namespace=%s'] * len(namespaces) + ['namespace LIKE %s'] * len(prefixes)  # MariaDB escape is \
        params = namespaces + [_like_prefix(prefix) for prefix in prefixes]
        if project_id:
            clauses.append('project_id=%s')
            params.append(project_id)
        if session_id:
            clauses.append('session_id=%s')
            params.append(session_id)
        if not clauses:
            return
        with pymysql.connect(**_connection_settings(), charset='utf8mb4', autocommit=True, connect_timeout=5) as db, \
                db.cursor() as cur:
            cur.execute("SHOW TABLES LIKE 'ai\\_vectors\\_%'")
            for (table,) in cur.fetchall():
                if re.fullmatch(r'ai_vectors_\d+', table):
                    cur.execute(f'DELETE FROM {table} WHERE {" OR ".join(clauses)}', params)


def _question_namespace(project_id: str) -> str:
    return f'pq:{project_id}'


# ---------------------------------------------------------------------------
# Background analysis

STAGE_PURPOSE = {'문서 읽기': 'document_parse', '근거 색인': 'evidence_index', '평가 항목 추출': 'evaluation_items',
                 '예상 질문 생성': 'expected_qa_generation', '심사위원 구성': 'judge_composition',
                 '질문 생성': 'initial_questions'}


class _Progress:
    def __init__(self, project_id: str, token: str):
        self.project_id, self.token = project_id, token
        self.stage, self.value = '문서 읽기', 0
        self.timings: dict[str, float] = {}
        self._stage_started = time.perf_counter()
        self._lock = threading.RLock()

    def set(self, stage: str, value: float) -> None:
        with self._lock:
            self._set(stage, value)

    def _set(self, stage: str, value: float) -> None:
        if stage != self.stage:
            self.timings[self.stage] = round(time.perf_counter() - self._stage_started, 2)
            self._stage_started = time.perf_counter()
        self.stage, self.value = stage, max(self.value, min(100, int(value)))
        set_log_fields(purpose=STAGE_PURPOSE.get(stage, stage))
        if not lab_store.update_proposal(self.project_id, expect_started_at=self.token, stage=stage,
                                         progress=self.value):
            raise _Superseded()


def _korean_parse_error(exc: Exception) -> str:
    message = str(exc)
    if isinstance(exc, UnicodeError):
        return '텍스트 파일은 UTF-8 인코딩이어야 합니다.'
    if re.search(r'[가-힣]', message):
        return message
    if 'no extractable text' in message:
        return '읽을 수 있는 글자가 없습니다. 스캔 이미지라면 글자가 들어 있는 PDF나 문서로 다시 올려 주세요.'
    if 'encrypted' in message:
        return '암호가 걸린 PDF는 읽을 수 없습니다. 암호를 해제해 다시 올려 주세요.'
    if 'exceeds' in message:
        return '파일이 너무 커서 읽을 수 없습니다.'
    return '파일이 손상되었거나 형식이 올바르지 않습니다.'


def _user_error(exc: Exception) -> str:
    if isinstance(exc, AnalysisError):
        return str(exc)
    if isinstance(exc, GatewayConfigurationError):
        return 'AI 모델 설정이 되어 있지 않아 분석하지 못했습니다. 관리자에게 문의해 주세요.'
    if isinstance(exc, VectorStoreConfigurationError):
        return '근거 저장소(벡터 DB)에 연결하지 못했습니다. 잠시 후 다시 분석해 주세요.'
    if isinstance(exc, EmbeddingConfigurationError):
        return '근거 색인 모델을 불러오지 못했습니다. 관리자에게 문의해 주세요.'
    if isinstance(exc, (StructuredOutputError, QuestionQualityError)):
        return 'AI 응답이 품질 검사를 통과하지 못해 분석을 끝내지 못했습니다. 다시 분석해 주세요.'
    if type(exc).__module__.split('.')[0] in {'openai', 'httpx'}:
        return 'AI 모델 호출에 실패했습니다. 잠시 후 다시 분석해 주세요.'
    return '분석 중 예상하지 못한 오류가 발생했습니다. 다시 분석해 주세요.'


def run_analysis(project_id: str, token: str) -> None:
    """Thread entry point. Never leaves the row ANALYZING: any failure becomes FAILED + Korean error."""
    progress = _Progress(project_id, token)
    owner = None
    try:
        owner = (lab_store.get_proposal(project_id, None) or {}).get('owner_id')
    except Exception:
        pass
    try:
        with log_context(project_id=project_id, user_id=owner, purpose='document_parse'):
            _analyze(project_id, token, progress)
    except _Superseded:
        logger.info('analysis %s for proposal %s superseded', token, project_id)
        if lab_store.get_proposal(project_id, None) is None:
            _cleanup_deleted_vectors(project_id, [])
    except Exception as exc:
        logger.exception('proposal analysis failed for %s (stage %s)', project_id, progress.stage)
        try:
            lab_store.update_proposal(project_id, expect_started_at=token, status='FAILED',
                                      error=_user_error(exc), stage=progress.stage)
        except Exception:
            logger.exception('could not record analysis failure for %s', project_id)
    finally:
        _jobs.pop(project_id, None)


def delete_round_vectors(round_id: str) -> None:
    """Remove a practice round's dynamic-question vectors (namespace q:<round_id>, session_id=<round_id>).

    For rounds.delete_round: proposal deletion already covers its rounds, but deleting a single round
    otherwise leaves q:<round_id> rows behind. Never raises.
    """
    try:
        _delete_vectors(namespaces=[f'q:{round_id}'], session_id=round_id)
    except Exception:
        logger.exception('vector cleanup failed for round %s', round_id)


def _cleanup_deleted_vectors(project_id: str, session_ids: list[str]) -> None:
    try:
        _delete_vectors(namespaces=[_question_namespace(project_id), *(f'q:{sid}' for sid in session_ids)],
                        prefixes=[f'doc:{project_id}:'], project_id=project_id)
    except Exception:
        logger.exception('vector cleanup failed for proposal %s', project_id)


def _load_personas() -> dict:
    with _PERSONAS_PATH.open(encoding='utf-8') as handle:
        return json.load(handle)


_RFP_EVAL_PATTERN = re.compile(r'배점|평가\s*항목|평가\s*요소|평가\s*기준|평가\s*지표|세부\s*평가|정성\s*평가|기술\s*평가|'
                               r'가중치|중요도|점수|\d+\s*점|evaluation|criteria|scor|points|weight', re.I)


def _rfp_evaluation_evidence(rfp: list[EvidenceExcerpt], store, provider) -> list[EvidenceExcerpt]:
    if len(rfp) <= MAX_RFP_EVALUATION_EVIDENCE:
        return list(rfp)
    order = {item: index for index, item in enumerate(rfp)}
    keyword = sorted((item for item in rfp if _RFP_EVAL_PATTERN.search(item.quote)),
                     key=lambda item: (-len(_RFP_EVAL_PATTERN.findall(item.quote)), order[item]))
    chosen = list(dict.fromkeys(keyword[:25]))
    query = provider.embed(['제안서 평가 항목과 배점, 평가 기준, 평가 요소별 점수와 중요도'])[0]
    for match in store.query(vector=query.vector, filters={'source_type': 'RFP'}, limit=30):
        item = EvidenceExcerpt(**match['metadata'])
        if len(chosen) >= MAX_RFP_EVALUATION_EVIDENCE:
            break
        if item not in chosen:
            chosen.append(item)
    return sorted(chosen, key=lambda item: order.get(item, len(order)))


_ROLE_HINTS = {
    'TEC': r'기술|설계|시스템|아키텍처|통합|데이터|소프트웨어|인터페이스|성능|신뢰성',
    'OPS': r'일정|운영|제조|생산|인력|수행\s*계획|관리\s*계획|조립|납기|교육',
    'QSS': r'품질|안전|보안|위험|리스크|시험|검사|보증',
    'PRF': r'실적|경험|조직|역량|참여|기업|협력사|수행\s*능력',
    'BIZ': r'사업|비용|예산|가격|효과|성과|전략|소수자|여성',
}


def _default_judges(personas: list[dict], items: list[dict]) -> list[dict]:
    """Deterministic fallback: J1..J5 = BIZ,TEC,OPS,QSS,PRF; items go to the role whose keywords match."""
    by_role = {persona['role_key']: persona for persona in personas}
    judges = []
    for key, role in zip(JUDGE_KEYS, BASE_ROLES):
        persona = by_role.get(role, {})
        judges.append({'key': key, 'name': persona.get('name', role).replace('심사위원', '위원').strip(),
                       'focus': ' · '.join(persona.get('domain_scope', [])[:2]), 'base_role': role, 'item_keys': [],
                       'persona_prompt': persona.get('persona_prompt', '')})
    for item in items:
        text = f"{item['name']} {item.get('description', '')}"
        role = max(BASE_ROLES, key=lambda r: (len(re.findall(_ROLE_HINTS[r], text)), r == 'BIZ'))
        if not re.search(_ROLE_HINTS[role], text):
            role = min(BASE_ROLES, key=lambda r: len(judges[BASE_ROLES.index(r)]['item_keys']))
        judges[BASE_ROLES.index(role)]['item_keys'].append(item['key'])
    return judges


def _embed_in_batches(provider, texts: list[str], on_batch=None):
    vectors = []
    for start in range(0, len(texts), EMBED_BATCH):
        vectors.extend(provider.embed(texts[start:start + EMBED_BATCH]))
        if on_batch:
            on_batch(min(len(texts), start + EMBED_BATCH), len(texts))
    return vectors


# ---------------------------------------------------------------------------
# LangGraph analysis pipeline
#
#   document_parse → evidence_index → (evaluation_items ∥ rfp_requirements) → rfp_alignment
#     → expected_qa_generation (only when no expected-QA file) → judge_composition
#     → initial_questions ×N (Send per expected-QA item, parallel) → question_index → finalize
#
# Heavy runtime objects (parsed documents, vector store, embedding provider, generator) live in an
# in-process _AnalysisRun looked up by (project_id, token); graph state carries only ids and the
# fan-in list of per-QA results. Nodes reuse the helpers above, so progress writes, superseded checks,
# error→FAILED handling (in run_analysis) and stage timings are unchanged.

class AnalysisState(TypedDict, total=False):
    project_id: str
    token: str
    qa_index: int                                   # set only on Send payloads (initial_questions)
    generated: Annotated[list, operator.add]        # fan-in: [{'qa_index', 'result' | 'error'}]
    gap_questions: Annotated[list, operator.add]    # fan-in from the gap_questions branch
    question_count: int


class _AnalysisRun:
    def __init__(self, project_id: str, token: str, progress: _Progress):
        self.project_id, self.token, self.progress = project_id, token, progress
        self.started = time.perf_counter()
        self.lock = threading.Lock()
        self.warnings: list[str] = []
        self.done = 0
        self.previous: dict = {}
        self.files: dict = {}
        self.kinds: list[str] = []
        self.parsed: dict = {}
        self.qas: list = []
        self.qa_source = 'UPLOAD'           # 'UPLOAD' | 'GENERATED'
        self.generated_qas: list = []       # drafted items (with evidence refs) when qa_source == 'GENERATED'
        self.excerpts: list = []
        self.provider = self.store = self.generator = None
        self.doc_namespace = ''
        self.rfp_evidence: list = []
        self.items: list = []
        self.judges: list = []
        self.judge_of: dict = {}
        self.questions: list = []
        self.model_id = ''
        self.alignment: list = []
        self.alignment_status = 'SKIPPED'
        self.alignment_timings: dict[str, float] = {}
        self.requirements: list = []
        self._generator_lock = threading.Lock()

    def generator_for_alignment(self):
        # rfp_requirements runs in parallel with evaluation_items, which normally creates the generator.
        with self._generator_lock:
            if self.generator is None:
                self.generator = QuestionGenerator(configured_gateway())
            return self.generator


_RUNS: dict[tuple[str, str], _AnalysisRun] = {}
_RUNS_LOCK = threading.Lock()


def _run_for(state: AnalysisState) -> _AnalysisRun:
    with _RUNS_LOCK:
        run = _RUNS.get((state.get('project_id', ''), state.get('token', '')))
    if run is None:
        # Graph invoked outside run_analysis (e.g. LangGraph Studio): there is no live run to attach to.
        raise AnalysisError('이 그래프는 run_analysis()가 시작한 분석 실행 안에서만 동작합니다.')
    return run


def _node_document_parse(state: AnalysisState) -> dict:
    run = _run_for(state)
    project_id, progress = run.project_id, run.progress
    row = lab_store.get_proposal(project_id, None)
    if row is None or row['analysis_started_at'] != run.token:
        raise _Superseded()
    run.previous = _analysis(row)
    run.files = {item['kind']: item for item in lab_store.list_project_files(project_id)}  # latest per kind
    missing = [KIND_LABEL[kind] for kind in REQUIRED_KINDS if kind not in run.files]
    if missing:
        raise AnalysisError(f'분석에 필요한 파일이 없습니다: {", ".join(missing)}. 파일을 다시 올려 주세요.')
    run.kinds = [kind for _, kind, _ in UPLOAD_FIELDS if kind in run.files]
    progress.set('문서 읽기', 1)
    for index, kind in enumerate(run.kinds, 1):
        item = run.files[kind]
        try:
            run.parsed[kind] = parse_document(item['stored_path'], file_id=item['id'], source_type=kind,
                                              max_bytes=MAX_UPLOAD_BYTES)
        except FileNotFoundError as exc:
            raise AnalysisError(f'{KIND_LABEL[kind]} 파일을 찾을 수 없습니다. 파일을 다시 올려 주세요.') from exc
        except (ValueError, UnicodeError) as exc:
            raise AnalysisError(f'{KIND_LABEL[kind]} 파일({item["filename"]})을 읽지 못했습니다. '
                                f'{_korean_parse_error(exc)}') from exc
        lab_store.set_project_file_pages(item['id'], run.parsed[kind].page_count)
        progress.set('문서 읽기', 15 * index / len(run.kinds))
    if 'EXPECTED_QA' not in run.parsed:
        run.qa_source = 'GENERATED'      # drafted later by expected_qa_generation (needs the evidence index)
        return {}
    parsed_qas = parse_qas('\n'.join(excerpt.quote for excerpt in run.parsed['EXPECTED_QA'].excerpts))
    if not parsed_qas:
        raise AnalysisError('예상 Q&A에서 "Q1. 질문 / A: 답변" 형식의 문항을 찾지 못했습니다. 형식을 확인해 다시 올려 주세요.')
    run.qas, duplicates, dropped = limit_expected_qas(parsed_qas, max_expected_qa())
    if duplicates or dropped:
        logger.warning('proposal %s: expected QA %d parsed, %d duplicates removed, %d over the cap of %d dropped',
                       run.project_id, len(parsed_qas), duplicates, dropped, max_expected_qa())
        parts = ([f'중복 문항 {duplicates}개'] if duplicates else []) + \
                ([f'상한({max_expected_qa()}개)을 넘은 뒤쪽 문항 {dropped}개'] if dropped else [])
        run.warnings.append(f'예상 Q&A {len(parsed_qas)}개 중 {"와 ".join(parts)}는 질문 생성에서 제외했습니다.')
    return {}


DEFAULT_MAX_EXPECTED_QA = 120


def max_expected_qa() -> int:
    """Cap on expected-QA items per analysis (PTSSAM_MAX_EXPECTED_QA, 1..1000, default 120).
    Each item costs one initial-25 generation call and adds 25 pool questions."""
    raw = os.environ.get('PTSSAM_MAX_EXPECTED_QA', '').strip()
    try:
        value = int(raw) if raw else DEFAULT_MAX_EXPECTED_QA
    except ValueError:
        value = DEFAULT_MAX_EXPECTED_QA
    return value if 1 <= value <= 1000 else DEFAULT_MAX_EXPECTED_QA


def limit_expected_qas(qas: list[tuple[str, str | None]], cap: int) -> tuple[list, int, int]:
    """(kept, duplicates_removed, dropped_over_cap). Expected-QA items carry no explicit priority, so the
    lowest priority is (1) an exact repeat of an earlier question, then (2) items later in the document —
    presenters list their most likely questions first."""
    seen, unique = set(), []
    for question, answer in qas:
        key = re.sub(r'\W+', '', question).casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append((question, answer))
    kept = unique[:cap]
    return kept, len(qas) - len(unique), len(unique) - len(kept)


def _node_evidence_index(state: AnalysisState) -> dict:
    run = _run_for(state)
    project_id, progress = run.project_id, run.progress
    progress.set('근거 색인', 15)
    run.excerpts = [excerpt for kind in run.kinds for excerpt in run.parsed[kind].excerpts]
    provider = run.provider = configured_embedding_provider()
    digest = hashlib.sha256()
    for kind in run.kinds:
        parsed = run.parsed[kind]
        digest.update(f'{kind}:{run.files[kind]["id"]}:{parsed.sha256}:{parsed.parser_version}'.encode())
    run.doc_namespace = f'doc:{project_id}:{digest.hexdigest()[:16]}'

    def doc_store():
        return open_vector_store(namespace=run.doc_namespace, model_id=provider.model_id,
                                 dimensions=provider.dimensions, kind='DOCUMENT', project_id=project_id)

    store = doc_store()
    existing = store.count()
    if existing != len(run.excerpts):
        if existing:
            _delete_vectors(namespaces=[run.doc_namespace])
            store = doc_store()
        vectors = _embed_in_batches(provider, [item.quote for item in run.excerpts],
                                    lambda done, total: progress.set('근거 색인', 15 + 14 * done / total))
        store.upsert_many([(str(index), vector.vector, item.as_dict())
                           for index, (item, vector) in enumerate(zip(run.excerpts, vectors, strict=True))])
    run.store = store
    progress.set('근거 색인', 30)
    return {}


def _node_evaluation_items(state: AnalysisState) -> dict:
    run = _run_for(state)
    run.progress.set('평가 항목 추출', 30)
    run.generator_for_alignment()
    run.rfp_evidence = _rfp_evaluation_evidence(list(run.parsed['RFP'].excerpts), run.store, run.provider)
    try:
        run.items = run.generator.extract_evaluation_items(evidence=run.rfp_evidence).data['evaluation_items']
        if not run.items:
            run.warnings.append('RFP에서 평가 항목을 찾지 못했습니다. 모든 질문이 "항목 외"로 분류됩니다.')
    except (GatewayConfigurationError, _Superseded):
        raise
    except Exception:
        logger.exception('evaluation item extraction failed for %s; continuing without items', run.project_id)
        run.items = []
        run.warnings.append('RFP 평가 항목 추출에 실패해 항목 없이 분석했습니다.')
    run.progress.set('평가 항목 추출', 35)
    return {}


def _ref_with_section(project_id: str, ref: dict) -> dict:
    return {**ref, 'section': evidence_section(project_id, ref['file_id'], ref['locator']) or None}


def _node_rfp_requirements(state: AnalysisState) -> dict:
    """RFP obligations (runs in parallel with evaluation_items; RFP excerpts split over ≤3 concurrent calls)."""
    run = _run_for(state)
    started = time.perf_counter()
    set_log_fields(purpose='rfp_requirements')
    try:
        candidates = alignment_rules.requirement_candidates(list(run.parsed['RFP'].excerpts), run.store, run.provider)
        groups = 1 if len(candidates) <= 12 else min(3, -(-len(candidates) // 12))
        size = -(-len(candidates) // groups) if candidates else 0
        chunks = [candidates[i:i + size] for i in range(0, len(candidates), size)] if size else []
        per_chunk = -(-alignment_rules.MAX_REQUIREMENTS // max(1, len(chunks))) + 2

        def extract(chunk):
            set_log_fields(purpose='rfp_requirements')
            return run.generator_for_alignment().extract_rfp_requirements(
                evidence=chunk, evaluation_items=[], max_requirements=per_chunk).data['requirements']

        from concurrent.futures import ThreadPoolExecutor
        from .ai_log import bind
        with ThreadPoolExecutor(max_workers=max(1, len(chunks)), thread_name_prefix=f'req-{run.project_id[:8]}') as pool:
            extracted = [item for result in pool.map(bind(extract), chunks) for item in result]
        seen, unique = set(), []
        for item in extracted:
            key = re.sub(r'\W+', '', item['text'])
            if key not in seen:
                seen.add(key)
                unique.append(item)
        run.requirements = alignment_rules.rank_requirements(unique)
        run.alignment_status = 'OK'
    except (GatewayConfigurationError, _Superseded):
        raise
    except Exception:
        logger.exception('RFP requirement extraction failed for %s; continuing without alignment', run.project_id)
        run.requirements, run.alignment_status = [], 'FAILED'
        run.warnings.append('RFP 요구사항 대조에 실패해 불일치 점검과 불일치 질문 없이 분석했습니다.')
    run.alignment_timings['rfp_requirements'] = round(time.perf_counter() - started, 2)
    return {}


def _node_rfp_alignment(state: AnalysisState) -> dict:
    """Classify each requirement against its retrieved PROPOSAL passages (+ evaluation-item link). Never fatal."""
    run = _run_for(state)
    started = time.perf_counter()
    run.progress.set('평가 항목 추출', 37)
    set_log_fields(purpose='rfp_alignment')
    requirements = run.requirements
    try:
        if requirements and run.alignment_status == 'OK':
            k, floor = alignment_rules.top_k(), alignment_rules.min_score()
            vectors = run.provider.embed([item['text'] for item in requirements])
            for requirement, vector in zip(requirements, vectors, strict=True):
                matches = run.store.query(vector=vector.vector, filters={'source_type': 'PROPOSAL'}, limit=k)
                requirement['candidates'] = [EvidenceExcerpt(**match['metadata'])
                                             for match in alignment_rules.select_passages(matches, k, floor)]
            size = alignment_rules.batch_size(k)
            batches = [requirements[i:i + size] for i in range(0, len(requirements), size)]
            workers = max(1, min(len(batches), int(os.environ.get('PTSSAM_GENERATION_CONCURRENCY', '5'))))

            def judge(batch):
                set_log_fields(purpose='rfp_alignment')
                return run.generator.judge_alignment(requirements=batch, evaluation_items=run.items).data['judgments']

            from concurrent.futures import ThreadPoolExecutor
            from .ai_log import bind
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f'align-{run.project_id[:8]}') as pool:
                judged = [item for result in pool.map(bind(judge), batches) for item in result]
            by_id = {item['id']: item for item in judged}
            findings = []
            for requirement in requirements:
                finding = alignment_rules.numeric_guard(requirement['text'], by_id[requirement['id']])
                findings.append({
                    'id': requirement['id'], 'requirement': requirement['text'],
                    'rfp_ref': _ref_with_section(run.project_id, requirement['rfp_ref']),
                    'item_key': finding.get('item_key'), 'mandatory': requirement['mandatory'],
                    'status': finding['status'],
                    'proposal_refs': [_ref_with_section(run.project_id, ref) for ref in finding['proposal_refs']],
                    'reason': finding['reason'], 'severity': finding['severity'], 'guard': finding.get('guard')})
            run.alignment = findings
    except (GatewayConfigurationError, _Superseded):
        raise
    except Exception:
        logger.exception('RFP alignment failed for %s; continuing without gap questions', run.project_id)
        run.alignment, run.alignment_status = [], 'FAILED'
        run.warnings.append('RFP 요구사항 대조에 실패해 불일치 점검과 불일치 질문 없이 분석했습니다.')
    run.alignment_timings['rfp_alignment'] = round(time.perf_counter() - started, 2)
    run.progress.set('평가 항목 추출', 40)
    return {}


DEFAULT_GENERATED_EXPECTED_QA = 20
EXPECTED_QA_PROPOSAL_EVIDENCE = 40


def generated_expected_qa_count() -> int:
    """How many expected Q&A items to draft when none were uploaded (PTSSAM_GENERATED_EXPECTED_QA, 3..40)."""
    raw = os.environ.get('PTSSAM_GENERATED_EXPECTED_QA', '').strip()
    try:
        value = int(raw) if raw else DEFAULT_GENERATED_EXPECTED_QA
    except ValueError:
        value = DEFAULT_GENERATED_EXPECTED_QA
    return min(value, max_expected_qa()) if 3 <= value <= 40 else DEFAULT_GENERATED_EXPECTED_QA


def _expected_qa_evidence(run: '_AnalysisRun') -> list[EvidenceExcerpt]:
    """RFP evaluation evidence plus PROPOSAL passages retrieved per evaluation item (or the opening passages)."""
    proposal = list(run.parsed['PROPOSAL'].excerpts)
    chosen: list[EvidenceExcerpt] = []
    if run.items:
        per_item = max(2, EXPECTED_QA_PROPOSAL_EVIDENCE // len(run.items))
        vectors = run.provider.embed([f"{item['name']} {item.get('description', '')}".strip() for item in run.items])
        for vector in vectors:
            for match in run.store.query(vector=vector.vector, filters={'source_type': 'PROPOSAL'}, limit=per_item):
                excerpt = EvidenceExcerpt(**match['metadata'])
                if excerpt not in chosen:
                    chosen.append(excerpt)
    for excerpt in proposal:                       # top up with the proposal's opening passages
        if len(chosen) >= EXPECTED_QA_PROPOSAL_EVIDENCE:
            break
        if excerpt not in chosen:
            chosen.append(excerpt)
    rfp = list(run.rfp_evidence) or list(run.parsed['RFP'].excerpts)[:MAX_RFP_EVALUATION_EVIDENCE]
    return rfp + chosen[:EXPECTED_QA_PROPOSAL_EVIDENCE]


def _node_expected_qa_generation(state: AnalysisState) -> dict:
    """Draft expected Q&A from the RFP and proposal when the presenter uploaded none (no-op otherwise)."""
    run = _run_for(state)
    if run.qa_source != 'GENERATED':
        return {}
    run.progress.set('예상 질문 생성', 40)
    set_log_fields(purpose='expected_qa_generation')
    started = time.perf_counter()
    try:
        items = run.generator_for_alignment().generate_expected_qas(
            evidence=_expected_qa_evidence(run), evaluation_items=run.items,
            max_items=generated_expected_qa_count()).data['items']
    except (GatewayConfigurationError, _Superseded):
        raise
    except Exception as exc:
        logger.exception('expected QA generation failed for %s', run.project_id)
        raise AnalysisError('예상 Q&A 자동 생성에 실패했습니다. 잠시 후 다시 분석하거나 예상 Q&A 파일을 올려 주세요.') from exc
    if not items:
        raise AnalysisError('제안요청서·제안서에서 예상 Q&A를 만들지 못했습니다. 예상 Q&A 파일을 올려 주세요.')
    run.generated_qas = [{**item, 'index': index} for index, item in enumerate(items, 1)]
    run.qas = [(item['question'], item['answer']) for item in items]
    run.warnings.append(f'예상 Q&A 파일이 없어 제안요청서·제안서로 예상 질문 {len(items)}개를 만들었습니다.')
    run.alignment_timings['expected_qa_generation'] = round(time.perf_counter() - started, 2)
    return {}


def _node_judge_composition(state: AnalysisState) -> dict:
    run = _run_for(state)
    run.progress.set('심사위원 구성', 40)
    persona_doc = _load_personas()
    personas = persona_doc['personas']
    if run.items:
        try:
            judges = run.generator.compose_judges(
                personas=personas, shared_rules=persona_doc.get('shared_rules', []),
                evaluation_items=run.items, rfp_context=run.rfp_evidence).data['judges']
        except (GatewayConfigurationError, _Superseded):
            raise
        except Exception:
            logger.exception('judge composition failed for %s; using base personas', run.project_id)
            judges = _default_judges(personas, run.items)
            run.warnings.append('심사위원 맞춤 구성에 실패해 기본 페르소나 5종으로 구성했습니다.')
    else:
        judges = _default_judges(personas, run.items)
    points = {item['key']: item['points'] for item in run.items}
    run.judge_of = {key: judge['key'] for judge in judges for key in judge['item_keys']}
    for judge in judges:
        known = [points[key] for key in judge['item_keys'] if points.get(key) is not None]
        judge['points'] = sum(known) if known else None
    run.judges = judges
    run.progress.set('심사위원 구성', 50)
    run.progress.set('질문 생성', 50)
    return {}


def _fan_out_expected_qa(state: AnalysisState) -> list[Send]:
    """One branch per expected-QA item, plus the gap-question branch when alignment found gaps."""
    run = _run_for(state)
    sends = [Send('initial_questions', {'project_id': run.project_id, 'token': run.token, 'qa_index': index})
             for index in range(1, len(run.qas) + 1)]
    if any(finding['status'] in alignment_rules.GAP_STATUSES for finding in run.alignment):
        sends.append(Send('gap_questions', {'project_id': run.project_id, 'token': run.token}))
    return sends


MAX_GAP_QUESTIONS = 12
_GAP_ORDER = {'CONTRADICTED': 0, 'MISSING': 1, 'PARTIAL': 2}


def _node_gap_questions(state: AnalysisState) -> dict:
    """Review questions on PARTIAL/CONTRADICTED/MISSING findings (contract field `gap` is read by rounds)."""
    run = _run_for(state)
    set_log_fields(purpose='gap_questions')
    findings = sorted((f for f in run.alignment if f['status'] in alignment_rules.GAP_STATUSES),
                      key=lambda f: (-f['severity'], _GAP_ORDER[f['status']], int(f['id'][1:])))[:MAX_GAP_QUESTIONS]
    try:
        raw = run.generator.generate_gap_questions(findings=findings, max_questions=MAX_GAP_QUESTIONS).data['questions']
        by_id = {finding['id']: finding for finding in findings}
        questions = []
        for item in raw:
            finding = by_id[item['finding_id']]
            refs = [{key: ref[key] for key in ('file_id', 'source_type', 'locator', 'quote')}
                    for ref in [finding['rfp_ref'], *finding['proposal_refs']]]
            asker = alignment_rules.choose_asker(finding, run.judges, run.judge_of)
            criterion = item['criterion_key'].strip()
            if '/' not in criterion or not criterion.split('/', 1)[1].strip():
                criterion = f"RFP 요구사항 대조/{finding['requirement'][:30]}"
            priority = 1 if finding['status'] in {'CONTRADICTED', 'MISSING'} and finding['severity'] >= 2 else 2
            questions.append({
                'id': str(uuid.uuid4()), 'expected_qa_index': 0, 'question_text': item['question_text'].strip(),
                'criterion_key': criterion, 'purpose': item['purpose'], 'attitude': item['attitude'],
                'asker': asker, 'expert_roles': [asker], 'item_key': finding['item_key'], 'priority': priority,
                'evidence_refs': refs, 'origin': 'GAP',
                'gap': {key: finding[key] for key in ('id', 'status', 'requirement', 'rfp_ref', 'proposal_refs',
                                                      'reason', 'severity')}})
        # Same grounding gate as every pool question: allowed evidence = that finding's RFP + proposal refs.
        for question in questions:
            allowed = [EvidenceExcerpt(**ref) for ref in question['evidence_refs']]
            _validate_grounding_and_uniqueness({'questions': [question]}, allowed)
        _validate_grounding_and_uniqueness({'questions': [dict(q) for q in questions]},
                                           [EvidenceExcerpt(**r) for q in questions for r in q['evidence_refs']])
    except (GatewayConfigurationError, _Superseded):
        raise
    except Exception:
        logger.exception('gap question generation failed for %s; continuing without them', run.project_id)
        run.warnings.append('불일치 질문 생성에 실패해 기존 질문만 사용합니다.')
        questions = []
    return {'gap_questions': questions}


def _node_initial_questions(state: AnalysisState) -> dict:
    """One expected-QA item: retrieve its evidence, generate 25. Per-item failures don't fail the run."""
    run = _run_for(state)
    qa_index = state['qa_index']
    set_log_fields(purpose='initial_questions', expected_qa_index=qa_index)
    question, answer = run.qas[qa_index - 1]
    outcome: dict = {'qa_index': qa_index}
    try:
        query = run.provider.embed([question])[0]
        matches = run.store.query(vector=query.vector, filters={},
                                  limit=min(EVIDENCE_PER_EXPECTED_QA, len(run.excerpts)))
        evidence = [EvidenceExcerpt(**match['metadata']) for match in matches]
        outcome['result'] = run.generator.generate_initial_25_v2(
            expected_qa_item_id=str(qa_index), expected_question=question, expected_answer=answer,
            evidence=evidence, judges=run.judges, evaluation_items=run.items)
    except (GatewayConfigurationError, _Superseded):
        raise
    except Exception as exc:
        logger.exception('initial question generation failed for proposal %s expected QA %s',
                         run.project_id, qa_index)
        outcome['error'] = f'{type(exc).__name__}: {exc}'
    with run.lock:
        run.done += 1
        run.progress.set('질문 생성', 50 + 45 * run.done / len(run.qas))
    return {'generated': [outcome]}


def _node_question_index(state: AnalysisState) -> dict:
    run = _run_for(state)
    project_id = run.project_id
    outcomes = sorted(state.get('generated', []), key=lambda item: item['qa_index'])
    failures = [item['qa_index'] for item in outcomes if 'result' not in item]
    questions = []
    for outcome in outcomes:
        result = outcome.get('result')
        if result is None:
            continue
        run.model_id = result.model_id
        for item in result.data['questions']:
            questions.append({'id': str(uuid.uuid4()), 'expected_qa_index': outcome['qa_index'],
                              'question_text': item['question_text'], 'criterion_key': item['criterion_key'],
                              'purpose': item['purpose'], 'attitude': item['attitude'], 'asker': item['asker'],
                              'expert_roles': item['expert_roles'], 'item_key': item['item_key'],
                              'priority': item['priority'], 'evidence_refs': item['evidence_refs']})
    if not questions:
        raise AnalysisError('예상 Q&A 모든 문항에서 질문 생성에 실패했습니다. 잠시 후 다시 분석해 주세요.')
    if failures:
        run.warnings.append(f'예상 Q&A {len(failures)}개 문항(Q{", Q".join(map(str, failures))})은 '
                            '질문 생성에 실패해 제외했습니다.')
    questions.extend(state.get('gap_questions', []))   # GAP questions: expected_qa_index 0, origin 'GAP'
    # Question pool index for similar-question propagation inside rounds.
    if lab_store.get_proposal(project_id, None) is None:
        raise _Superseded()
    question_namespace = _question_namespace(project_id)
    set_log_fields(purpose='question_index')
    _delete_vectors(namespaces=[question_namespace])
    question_vectors = _embed_in_batches(run.provider, [item['question_text'] for item in questions])
    open_vector_store(namespace=question_namespace, model_id=run.provider.model_id,
                      dimensions=run.provider.dimensions, kind='QUESTION', project_id=project_id).upsert_many([
        (item['id'], vector.vector, {'question_id': item['id'], 'criterion_key': item['criterion_key'],
                                     'question_text': item['question_text'], 'item_key': item['item_key'],
                                     'asker': item['asker'], 'expected_qa_index': item['expected_qa_index'],
                                     'origin': item.get('origin', 'INITIAL')})
        for item, vector in zip(questions, question_vectors, strict=True)])
    run.questions = questions
    run.progress.set('질문 생성', 95)
    return {'question_count': len(questions)}


def _node_finalize(state: AnalysisState) -> dict:
    run = _run_for(state)
    project_id, progress = run.project_id, run.progress
    progress.timings[progress.stage] = round(time.perf_counter() - progress._stage_started, 2)
    analysis = {
        'doc_namespace': run.doc_namespace,
        'file_ids': {kind: run.files[kind]['id'] if kind in run.files else None for _, kind, _ in UPLOAD_FIELDS},
        'evaluation_items': [{'key': item['key'], 'name': item['name'], 'points': item['points'],
                              'judge_key': run.judge_of.get(item['key']), 'evidence_refs': item['evidence_refs']}
                             for item in run.items],
        'judges': [{'key': judge['key'], 'name': judge['name'], 'focus': judge['focus'],
                    'base_role': judge['base_role'], 'item_keys': judge['item_keys'], 'points': judge['points'],
                    'persona_prompt': judge['persona_prompt']} for judge in run.judges],
        'questions': run.questions,
        'expected_qa_count': len(run.qas),
        'expected_qa_source': run.qa_source,
        'generated_expected_qa': run.generated_qas,
        'evidence_count': len(run.excerpts),
        'models': {'initial_questions': run.model_id},
        # Additive fields (not in the v11 spec example):
        'question_namespace': _question_namespace(project_id),
        'warnings': run.warnings,
        'alignment': run.alignment,
        'alignment_summary': alignment_rules.summarize(run.alignment),
        'alignment_status': run.alignment_status,
        'gap_question_count': sum(1 for q in run.questions if q.get('origin') == 'GAP'),
        'stage_timings_sec': {**progress.timings, **run.alignment_timings,
                              'total': round(time.perf_counter() - run.started, 2)},
        'analyzed_at': _now(),
    }
    if not lab_store.update_proposal(project_id, expect_started_at=run.token, status='READY', progress=100,
                                     stage='완료', error=None,
                                     analysis_json=json.dumps(analysis, ensure_ascii=False, allow_nan=False)):
        raise _Superseded()
    old_namespace = run.previous.get('doc_namespace')
    if old_namespace and old_namespace != run.doc_namespace and old_namespace.startswith(f'doc:{project_id}:'):
        try:
            _delete_vectors(namespaces=[old_namespace])
        except Exception:
            logger.exception('could not remove previous evidence vectors %s', old_namespace)
    logger.info('proposal %s analysed: %d items, %d questions, %.1fs', project_id, len(run.items),
                len(run.questions), time.perf_counter() - run.started)
    return {}


ANALYSIS_NODES = ('document_parse', 'evidence_index', 'evaluation_items', 'rfp_requirements', 'rfp_alignment',
                  'expected_qa_generation', 'judge_composition',
                  'initial_questions', 'gap_questions', 'question_index', 'finalize')


def build_analysis_graph():
    """Compiled StateGraph of the proposal analysis (also exposed to LangGraph Studio via langgraph.json)."""
    builder = StateGraph(AnalysisState)
    builder.add_node('document_parse', _node_document_parse)
    builder.add_node('evidence_index', _node_evidence_index)
    builder.add_node('evaluation_items', _node_evaluation_items)
    builder.add_node('rfp_requirements', _node_rfp_requirements)
    builder.add_node('rfp_alignment', _node_rfp_alignment)
    builder.add_node('expected_qa_generation', _node_expected_qa_generation)
    builder.add_node('judge_composition', _node_judge_composition)
    builder.add_node('initial_questions', _node_initial_questions)
    builder.add_node('gap_questions', _node_gap_questions)
    builder.add_node('question_index', _node_question_index)
    builder.add_node('finalize', _node_finalize)
    builder.add_edge(START, 'document_parse')
    builder.add_edge('document_parse', 'evidence_index')
    builder.add_edge('evidence_index', 'evaluation_items')
    builder.add_edge('evidence_index', 'rfp_requirements')          # parallel branches...
    builder.add_edge(['evaluation_items', 'rfp_requirements'], 'rfp_alignment')   # ...joined here
    builder.add_edge('rfp_alignment', 'expected_qa_generation')   # no-op when an expected-QA file was uploaded
    builder.add_edge('expected_qa_generation', 'judge_composition')
    builder.add_conditional_edges('judge_composition', _fan_out_expected_qa, ['initial_questions', 'gap_questions'])
    builder.add_edge('initial_questions', 'question_index')
    builder.add_edge('gap_questions', 'question_index')
    builder.add_edge('question_index', 'finalize')
    builder.add_edge('finalize', END)
    return builder.compile(name='proposal_analysis')


_graph = None


def analysis_graph():
    global _graph
    if _graph is None:
        _graph = build_analysis_graph()
    return _graph


def analysis_graph_mermaid() -> str:
    return analysis_graph().get_graph().draw_mermaid()


def _analyze(project_id: str, token: str, progress: _Progress) -> None:
    run = _AnalysisRun(project_id, token, progress)
    key = (project_id, token)
    with _RUNS_LOCK:
        _RUNS[key] = run
    try:
        workers = max(1, int(os.environ.get('PTSSAM_GENERATION_CONCURRENCY', '5')))
        with graph_context(metadata={'project_id': project_id}, tags=['proposal_analysis']):
            analysis_graph().invoke(
                {'project_id': project_id, 'token': token, 'generated': [], 'gap_questions': []},
                config={'max_concurrency': workers, 'run_name': 'proposal_analysis',
                        'metadata': {'project_id': project_id}, 'tags': ['proposal_analysis']})
    finally:
        with _RUNS_LOCK:
            _RUNS.pop(key, None)


# ---------------------------------------------------------------------------
# Evidence source viewer (F02)

@lru_cache(maxsize=4)
def _units_cached(path: str, mtime_ns: int, size: int):
    return extract_units(path)


def _split_locator(locator: str) -> tuple[str, int | None]:
    match = re.fullmatch(r'(.+?):part:(\d+)', locator)
    return (match.group(1), int(match.group(2))) if match else (locator, None)


def _locator_label(base: str, section: str | None) -> str:
    patterns = ((r'page:(\d+)', 'p.{0}'), (r'slide:(\d+)', '슬라이드 {0}'), (r'paragraph:(\d+)', '문단 {0}'),
                (r'section:(\d+):paragraph:(\d+)', '구역 {0} · 문단 {1}'))
    sheet = re.fullmatch(r'sheet:(\d+)', base)
    if sheet:
        return f'{section} 시트' if section else f'시트 {sheet.group(1)}'
    for pattern, label in patterns:
        match = re.fullmatch(pattern, base)
        if match:
            return label.format(*match.groups())
    return base


def evidence_section(project_id: str, file_id: str, locator: str) -> str:
    """Section heading for an evidence ref (used by reports); '' when unknown. Never raises."""
    try:
        item = next((row for row in lab_store.list_project_files(project_id) if row['id'] == file_id), None)
        if item is None:
            return ''
        path = Path(item['stored_path'])
        stat = path.stat()
        units, _ = _units_cached(str(path), stat.st_mtime_ns, stat.st_size)
        base, _ = _split_locator(locator or '')
        unit = next((candidate for candidate in units if candidate.locator == base), None)
        return (unit.section or '') if unit else ''
    except Exception:
        return ''


def _highlight(text: str, quote: str) -> dict | None:
    quote = (quote or '').strip()
    if not quote:
        return None
    start = text.find(quote)
    if start >= 0:
        return {'start': start, 'end': start + len(quote)}
    # Whitespace-insensitive match (short model quotes, PDF line breaks), mapped back to text offsets.
    positions = [index for index, char in enumerate(text) if not char.isspace()]
    compact_text = ''.join(text[index] for index in positions)
    compact_quote = re.sub(r'\s+', '', quote)
    found = compact_text.find(compact_quote) if compact_quote else -1
    if found < 0:
        return None
    return {'start': positions[found], 'end': positions[found + len(compact_quote) - 1] + 1}


# ---------------------------------------------------------------------------
# Routes (sync handlers run in the threadpool with the request's current_user context)

def _owned(project_id: str) -> dict | None:
    return lab_store.get_proposal(project_id, _owner())


@router.get('')
def list_proposals():
    # Projects made by the legacy /api/lab flow have no uploaded files or analysis; they cannot start a
    # round, so they are not proposals in the v11 sense.
    return {'proposals': [_list_item(row) for row in lab_store.list_proposals(_owner())
                          if row['status'] != 'READY' or row.get('analysis_json')]}


@router.post('', status_code=202)
def create(title: str = Form(...), presentation_date: str | None = Form(default=None),
           rfp: UploadFile | str | None = File(default=None), proposal: UploadFile | str | None = File(default=None),
           expected_qa: UploadFile | str | None = File(default=None),
           presentation: UploadFile | str | None = File(default=None)):
    uploads = {'rfp': rfp, 'proposal': proposal, 'expected_qa': expected_qa, 'presentation': presentation}
    errors = _validate_uploads(uploads, required=True)
    try:
        title = _validate_title(title)
        presentation_date = _validate_date(presentation_date)
    except ValueError as exc:
        return JSONResponse({'error': str(exc), 'files': errors}, status_code=422)
    if errors:
        return JSONResponse({'error': '올린 파일을 확인해 주세요.', 'files': errors}, status_code=422)
    try:
        project_id = create_proposal(_owner(), title, presentation_date, _sources_from_uploads(uploads))
    except _UploadRejected as exc:
        return JSONResponse({'error': '올린 파일을 확인해 주세요.', 'files': {exc.field: str(exc)}}, status_code=422)
    except ValueError as exc:
        return JSONResponse({'error': str(exc), 'files': {}}, status_code=422)
    return {'proposal': _detail(lab_store.get_proposal(project_id, _owner()))}


@router.get('/{project_id}')
def detail(project_id: str):
    row = _owned(project_id)
    return _detail(row) if row else _not_found()


@router.patch('/{project_id}')
async def patch(project_id: str, request: Request):
    # Read the raw form: FastAPI maps an empty field to "not sent", but presentation_date='' must clear the date.
    form = await request.form()
    try:
        return await asyncio.to_thread(_patch, project_id, form)
    finally:
        await form.close()


def _patch(project_id: str, form) -> Any:
    row = _owned(project_id)
    if row is None:
        return _not_found()
    uploads = {field: form.get(field) for field, _, _ in UPLOAD_FIELDS}
    errors = _validate_uploads(uploads, required=False)
    if errors:
        return JSONResponse({'error': '올린 파일을 확인해 주세요.', 'files': errors}, status_code=422)
    fields = {}
    try:
        if isinstance(form.get('title'), str):
            fields['title'] = _validate_title(form['title'])
        if isinstance(form.get('presentation_date'), str):
            fields['presentation_date'] = _validate_date(form['presentation_date'])
    except ValueError as exc:
        return JSONResponse({'error': str(exc), 'files': {}}, status_code=422)
    sources = _sources_from_uploads(uploads)
    if sources and row['status'] == 'ANALYZING':
        return JSONResponse({'error': '분석 중에는 파일을 바꿀 수 없습니다. 분석이 끝난 뒤 다시 시도해 주세요.'},
                            status_code=409)
    if fields:
        lab_store.update_proposal(project_id, **fields)
    if sources:
        old = [item for item in lab_store.list_project_files(project_id) if item['kind'] in sources]
        try:
            _save_all(project_id, sources)
        except _UploadRejected as exc:
            return JSONResponse({'error': '올린 파일을 확인해 주세요.', 'files': {exc.field: str(exc)}},
                                status_code=422)
        _remove_files(lab_store.delete_project_files(project_id, [item['id'] for item in old]))
        _restart_analysis(project_id)
    return _detail(_owned(project_id))


@router.delete('/{project_id}')
def delete(project_id: str):
    # 11.18 시안: 사용자 삭제는 표시만(soft delete). 파일 · 녹음 · 벡터 · 회차 질문은 그대로 두어 관리자가 되돌릴 수 있게
    # 하고, 실제 삭제는 관리자 '완전 삭제'(purge_proposal)에서 한다.
    row = _owned(project_id)
    if row is None:
        return _not_found()
    if not lab_store.soft_delete_proposal(project_id, _owner()):
        return _not_found()
    return {'deleted': True}


def purge_proposal(project_id: str) -> bool:
    """삭제된 제안을 완전히 지운다: 올린 파일 · 녹음 · 벡터 · 회차 질문 세트 · DB 행. 되돌릴 수 없다."""
    if lab_store.get_deleted_proposal(project_id) is None:
        return False
    session_ids = [entry['id'] for entry in lab_store.list_project_session_states(project_id)]
    _purge_round_question_sets(project_id)
    lab_store.delete_project_files(project_id)
    shutil.rmtree(_files_dir(project_id), ignore_errors=True)
    for session_id in session_ids:
        if re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session_id):
            shutil.rmtree(lab_store.data_root() / 'audio' / session_id, ignore_errors=True)
    _cleanup_deleted_vectors(project_id, session_ids)
    return lab_store.purge_proposal_rows(project_id)


# 관리자 '삭제된 제안'(계정 정보 화면). /api/admin/ 은 auth_middleware가 ADMIN만 통과시킨다.
admin_router = APIRouter(prefix='/api/admin/proposals')
RESTORED_ANALYSIS_ERROR = '삭제되어 분석이 멈췄습니다. 다시 분석해 주세요.'


def _owner_names() -> dict[str, dict]:
    from .lab_auth import _db as auth_db
    with auth_db() as db:
        rows = db.execute('SELECT * FROM lab_users').fetchall()
    return {row['id']: {'email': row['email'], 'name': row['name'] if 'name' in row.keys() else None} for row in rows}


@admin_router.get('/trash')
def trash():
    owners = _owner_names()
    return {'proposals': [{'id': row['id'], 'title': row['title'], 'presentation_date': row['presentation_date'],
                           'deleted_at': row['deleted_at'], 'owner_id': row['owner_id'],
                           'owner_email': (owners.get(row['owner_id']) or {}).get('email'),
                           'owner_name': (owners.get(row['owner_id']) or {}).get('name') or None,
                           'round_count': lab_store.count_project_rounds(row['id'])}
                          for row in lab_store.list_deleted_proposals()]}


@admin_router.post('/{project_id}/restore')
def restore(project_id: str):
    row = lab_store.get_deleted_proposal(project_id)
    if row is None or not lab_store.restore_proposal(project_id, RESTORED_ANALYSIS_ERROR):
        return JSONResponse({'error': '삭제된 제안을 찾을 수 없습니다.'}, status_code=404)
    return {'proposal': {'id': row['id'], 'title': row['title']}}


@admin_router.delete('/{project_id}')
def purge(project_id: str):
    if not purge_proposal(project_id):
        return JSONResponse({'error': '삭제된 제안을 찾을 수 없습니다.'}, status_code=404)
    return {'purged': True}


def _purge_round_question_sets(project_id: str) -> None:
    """Drop every round's live (Redis) question set now instead of waiting for the 7-day TTL."""
    try:
        from .rounds import purge_project_question_sets
        purge_project_question_sets(project_id)
    except Exception:
        logger.exception('could not purge round question sets for proposal %s (they expire by TTL)', project_id)


@router.post('/{project_id}/reanalyze', status_code=202)
def reanalyze(project_id: str):
    row = _owned(project_id)
    if row is None:
        return _not_found()
    if row['status'] == 'ANALYZING':
        return JSONResponse({'error': '이미 분석 중입니다.'}, status_code=409)
    kinds = {item['kind'] for item in lab_store.list_project_files(project_id)}
    missing = [KIND_LABEL[kind] for kind in REQUIRED_KINDS if kind not in kinds]
    if missing:
        return JSONResponse({'error': f'분석에 필요한 파일이 없습니다: {", ".join(missing)}. 파일을 다시 올려 주세요.'},
                            status_code=422)
    _restart_analysis(project_id)
    return {'proposal': _detail(_owned(project_id))}


@router.get('/{project_id}/evidence')
def evidence(project_id: str, file_id: str, locator: str, quote: str = ''):
    if _owned(project_id) is None:
        return _not_found()
    item = next((row for row in lab_store.list_project_files(project_id) if row['id'] == file_id), None)
    if item is None:
        return JSONResponse({'error': '근거 파일을 찾을 수 없습니다. 제안서 파일이 바뀌었을 수 있습니다.'}, status_code=404)
    path = Path(item['stored_path'])
    try:
        stat = path.stat()
        units, page_count = _units_cached(str(path), stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        return JSONResponse({'error': '근거 파일을 찾을 수 없습니다.'}, status_code=404)
    except (ValueError, UnicodeError):
        logger.exception('evidence source could not be parsed: %s', path)
        return JSONResponse({'error': '근거 파일을 읽지 못했습니다.'}, status_code=422)
    base, part = _split_locator(locator)
    unit = next((candidate for candidate in units if candidate.locator == base), None)
    if unit is None:
        return JSONResponse({'error': '근거 위치를 찾지 못했습니다.'}, status_code=404)
    text = unit.text
    if len(text) > EVIDENCE_TEXT_LIMIT:
        # Huge units (a whole spreadsheet, a page with dense tables): show the chunk the ref was cut from.
        chunks = _chunks(text, 2000)
        text = chunks[min(len(chunks), part or 1) - 1] if chunks else ''
    return {'file_id': item['id'], 'file_name': item['filename'], 'kind': item['kind'],
            'locator': _locator_label(base, unit.section), 'raw_locator': locator, 'section': unit.section,
            'text': text, 'highlight': _highlight(text, quote), 'page_no': unit.page_no, 'page_count': page_count}
