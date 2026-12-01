"""Flow trace: what every step of every flow received and returned, for the admin page.

Three sources feed the `lab_flow_steps` table (AI calls stay in `lab_ai_logs`; the admin timeline merges both):

* LangGraph nodes (분석 / 판정 / 보고서 그래프): a LangChain callback handler is registered as a global
  configure hook. `tracing.graph_context()` activates it for the duration of one graph run, so every graph
  invocation is recorded without touching the call sites.
* Browser <-> server requests: a pure ASGI middleware records method, path, status, latency and the
  request/response payloads of the proposal / round / voice endpoints (file bytes are never stored, only names
  and sizes).
* Voice endpoints (TTS / partial STT / turn decision) are kept with flow 'voice' and attached to a round by
  user and time window, because the browser does not send a round id there.

Everything is admin-only data. Secrets are redacted, vectors and raw bytes are replaced by placeholders, and any
single field is clipped. Recording never raises into the caller. PTSSAM_FLOW_TRACE=off disables it.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from . import ai_log, lab_store

logger = logging.getLogger('ptssam.flow_trace')

MAX_STRING = 12_000          # per string field inside a payload
MAX_ITEMS = 400              # per list inside a payload
CAPTURE_REQUEST = 64 * 1024  # request bytes inspected per call
CAPTURE_RESPONSE = 256 * 1024
SECRET_KEYS = re.compile(r'(password|passwd|secret|api[_-]?key|token|authorization|cookie|credential)', re.I)

GRAPH_FLOWS = {'proposal_analysis': 'analysis', 'round_judge': 'round', 'round_report': 'report'}


def enabled() -> bool:
    return os.environ.get('PTSSAM_FLOW_TRACE', 'on').strip().lower() not in ('off', '0', 'false', 'no')


# ---------------------------------------------------------------------------- sanitizing

def sanitize(value: Any, depth: int = 0) -> Any:
    """JSON-safe copy with secrets redacted, bytes/vectors replaced and sizes bounded."""
    if depth > 8:
        return '…'
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float('inf'), float('-inf')) else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f'<{len(value)} bytes>'
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING else value[:MAX_STRING] + f'…[+{len(value) - MAX_STRING}자]'
    if isinstance(value, dict):
        out = {}
        for key, item in list(value.items())[:MAX_ITEMS]:
            name = str(key)
            out[name] = '<redacted>' if SECRET_KEYS.search(name) and item not in (None, '') else sanitize(item, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if len(items) > 32 and all(isinstance(x, (int, float)) for x in items[:32]):
            return f'<숫자 {len(items)}개 (벡터)>'
        out = [sanitize(x, depth + 1) for x in items[:MAX_ITEMS]]
        if len(items) > MAX_ITEMS:
            out.append(f'…[+{len(items) - MAX_ITEMS}개]')
        return out
    for attr in ('model_dump', 'dict'):
        fn = getattr(value, attr, None)
        if callable(fn):
            try:
                return sanitize(fn(), depth + 1)
            except Exception:
                break
    return sanitize(repr(value), depth + 1)


# ---------------------------------------------------------------------------- recording

def record_step(*, flow: str, kind: str, step: str, status: str = 'OK', latency_ms: int | None = None,
                input: Any = None, output: Any = None, error: str | None = None,
                started_at: str | None = None, **context: Any) -> None:
    """Insert one lab_flow_steps row. Context tags come from ai_log.log_context() unless passed explicitly."""
    mode = ai_log.sink()
    if not enabled() or mode == 'off':
        return
    if mode == 'stdout':
        try:
            tags = {**ai_log.current_log_context(), **{k: v for k, v in context.items() if v is not None}}
            ai_log.emit_json('ptssam.flow', {
                'flow': flow, 'kind': kind, 'step': step, 'status': 'OK' if status == 'OK' else 'ERROR',
                'latency_ms': latency_ms, 'error': (error or '')[:500] or None,
                **{n: tags.get(n) for n in ('user_id', 'project_id', 'round_id', 'turn_id')}})
        except Exception:
            ai_log._report_failure('flow step')
        return
    if getattr(ai_log._guard, 'busy', False) or not ai_log._writes_allowed():
        return
    ai_log._guard.busy = True
    try:
        tags = {**ai_log.current_log_context(), **{k: v for k, v in context.items() if v is not None}}
        with closing(ai_log.connect()) as db, db:
            db.execute('''INSERT INTO lab_flow_steps(created_at,flow,kind,step,status,latency_ms,input_json,output_json,
                error,user_id,project_id,round_id,turn_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (started_at or ai_log._now(), flow, kind, step, 'OK' if status == 'OK' else 'ERROR', latency_ms,
                 ai_log._clip(sanitize(input)), ai_log._clip(sanitize(output)), ai_log._clip(error),
                 *(str(tags[n]) if tags.get(n) is not None else None
                   for n in ('user_id', 'project_id', 'round_id', 'turn_id'))))
            ai_log._maybe_prune(db)
    except Exception:
        ai_log._report_failure('flow step')
    finally:
        ai_log._guard.busy = False


# ---------------------------------------------------------------------------- LangGraph step hook

try:  # langchain-core ships with langgraph; stay importable without it
    from langchain_core.callbacks import BaseCallbackHandler
    from langchain_core.tracers.context import register_configure_hook
except Exception:  # pragma: no cover
    BaseCallbackHandler = object  # type: ignore[assignment,misc]
    register_configure_hook = None  # type: ignore[assignment]


class FlowStepHandler(BaseCallbackHandler):  # type: ignore[misc]
    """Records one row per LangGraph node run (and one for the whole graph) with its state in and out."""

    raise_error = False
    run_inline = True

    def __init__(self, flow: str, base: dict) -> None:
        self.flow = flow
        self.base = dict(base)
        self._open: dict[Any, dict] = {}
        self._node_of: dict[Any, str] = {}

    @staticmethod
    def _step_name(node: str | None, metadata: dict, fallback: str) -> str:
        if not node:
            return fallback
        ns = str(metadata.get('langgraph_checkpoint_ns') or '')
        parts = [seg.split(':')[0] for seg in ns.split('|') if seg]
        if len(parts) > 1 and parts[-1] == node:
            return ':'.join(parts)
        return node

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, tags=None, metadata=None,
                       name=None, **kwargs):
        try:
            metadata = metadata or {}
            node = metadata.get('langgraph_node')
            root = parent_run_id is None
            if not node and not root:
                return
            if not root and self._node_of.get(parent_run_id) == node:
                self._node_of[run_id] = node  # inner runnable of the same node: not a step of its own
                return
            self._node_of[run_id] = node or ''
            fallback = name or (serialized or {}).get('name') or self.flow
            self._open[run_id] = {
                'step': '__graph__' if root else self._step_name(node, metadata, str(fallback)),
                'kind': 'graph' if root else 'graph_node',
                'started_at': ai_log._now(), 't0': time.perf_counter(), 'input': sanitize(inputs),
                'tags': ai_log.current_log_context()}
        except Exception:
            pass

    def _finish(self, run_id, *, output=None, error=None):
        entry = self._open.pop(run_id, None)
        if entry is None:
            return
        try:
            record_step(flow=self.flow, kind=entry['kind'], step=entry['step'],
                        status='ERROR' if error else 'OK', latency_ms=round((time.perf_counter() - entry['t0']) * 1000),
                        input=entry['input'], output=output, error=error, started_at=entry['started_at'],
                        **{**entry['tags'], **self.base})
        except Exception:
            pass

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        self._finish(run_id, output=outputs)

    def on_chain_error(self, error, *, run_id, **kwargs):
        self._finish(run_id, error=f'{type(error).__name__}: {error}')


_handler_var: contextvars.ContextVar = contextvars.ContextVar('ptssam_flow_handler', default=None)
if register_configure_hook is not None:
    try:
        register_configure_hook(_handler_var, True)
    except Exception:  # pragma: no cover
        logger.warning('could not register the flow trace hook')


@contextmanager
def activate(*, tags: list[str] | None = None, metadata: dict | None = None) -> Iterator[None]:
    """Make every graph/runnable invoked inside this block report its nodes (see tracing.graph_context)."""
    flow = next((GRAPH_FLOWS[t] for t in (tags or []) if t in GRAPH_FLOWS), None)
    if flow is None or not enabled() or register_configure_hook is None:
        yield
        return
    base = {k: v for k, v in (metadata or {}).items() if k in ai_log.CONTEXT_FIELDS and v is not None}
    token = _handler_var.set(FlowStepHandler(flow, base))
    try:
        yield
    finally:
        _handler_var.reset(token)


# ---------------------------------------------------------------------------- HTTP middleware

_PROJECT_RE = re.compile(r'^/api/proposals/([^/]+)(?:/(.*))?$')
_ROUND_RE = re.compile(r'^/api/rounds/([^/]+)(?:/(.*))?$')
VOICE_PATHS = {'/api/stt-benchmark/question-audio': '질문 음성 합성(TTS)',
               '/api/stt-benchmark/partial': '실시간 부분 전사',
               '/api/stt-benchmark/turn-decision': '발화 종료 판단 + 전사'}
_DISPOSITION = re.compile(rb'Content-Disposition:\s*form-data;\s*name="([^"]*)"(?:;\s*filename="([^"]*)")?[^\r\n]*\r\n'
                          rb'(?:[^\r\n]+\r\n)*\r\n([^\r\n]{0,300})', re.I)


def classify(method: str, path: str) -> tuple[str, str, dict] | None:
    """(flow, label, ids) for requests worth recording, else None. Polling reads are skipped on purpose."""
    if path in VOICE_PATHS and method == 'POST':
        return 'voice', VOICE_PATHS[path], {}
    match = _PROJECT_RE.match(path)
    if path == '/api/proposals' and method == 'POST':
        return 'analysis', '제안서 등록 (업로드 + 분석 시작)', {}
    if match:
        pid, rest = match.group(1), match.group(2) or ''
        if rest == 'rounds' and method == 'POST':
            return 'round', '회차 시작', {'project_id': pid}
        if rest == '' and method in ('PATCH', 'DELETE'):
            return 'analysis', '제안서 수정(재분석)' if method == 'PATCH' else '제안서 삭제', {'project_id': pid}
        if rest == 'reanalyze' and method == 'POST':
            return 'analysis', '재분석 요청', {'project_id': pid}
        if rest == 'evidence' and method == 'GET':
            return 'analysis', '근거 원문 조회', {'project_id': pid}
        return None
    match = _ROUND_RE.match(path)
    if match:
        rid, rest = match.group(1), match.group(2) or ''
        labels = {'answer': '답변 제출 (다음 질문 즉시 반환)', 'interrupt-check': '끼어들기 판단',
                  'return': '끼어들기 뒤 복귀 선택', 'end': '회차 종료 (보고서 시작)'}
        if method == 'POST' and rest in labels:
            return 'round', labels[rest], {'round_id': rid}
        if method == 'DELETE' and rest == '':
            return 'round', '회차 삭제', {'round_id': rid}
        if method == 'GET' and rest == 'report':
            return 'report', '보고서 조회', {'round_id': rid}
    return None


def _summarize_request(content_type: str, body: bytes, length: int) -> Any:
    ctype = (content_type or '').split(';')[0].strip().lower()
    if ctype == 'application/json':
        try:
            return json.loads(body.decode('utf-8', 'replace')) if length <= CAPTURE_REQUEST else {'_note': f'{length} bytes'}
        except ValueError:
            return {'_raw': body[:500].decode('utf-8', 'replace')}
    if ctype == 'multipart/form-data':
        fields, files, seen = {}, [], set()
        for name, filename, value in _DISPOSITION.findall(body):
            key = (name, filename)
            if key in seen:
                continue
            seen.add(key)
            if filename:
                files.append({'field': name.decode('utf-8', 'replace'), 'filename': filename.decode('utf-8', 'replace')})
            else:
                fields[name.decode('utf-8', 'replace')] = value.decode('utf-8', 'replace')
        return {'content_type': ctype, 'bytes': length, 'fields': fields, 'files': files}
    if ctype == 'application/x-www-form-urlencoded':
        return {'form': body[:500].decode('utf-8', 'replace')}
    return {'content_type': ctype or None, 'bytes': length}


def _summarize_response(content_type: str, body: bytes, length: int) -> Any:
    ctype = (content_type or '').split(';')[0].strip().lower()
    if ctype == 'application/json':
        if length > CAPTURE_RESPONSE:
            return {'_note': f'응답이 커서 생략 ({length} bytes)'}
        try:
            return json.loads(body.decode('utf-8', 'replace'))
        except ValueError:
            return body[:500].decode('utf-8', 'replace')
    if ctype.startswith('text/'):
        return body[:500].decode('utf-8', 'replace')
    return {'content_type': ctype or None, 'bytes': length}


class FlowTraceMiddleware:
    """Pure ASGI middleware (no body re-reads): records selected API calls into lab_flow_steps."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not enabled():
            return await self.app(scope, receive, send)
        found = classify(scope['method'], scope['path'])
        if found is None:
            return await self.app(scope, receive, send)
        flow, label, ids = found
        headers = {k.decode('latin-1').lower(): v.decode('latin-1') for k, v in scope.get('headers', [])}
        req = {'buf': bytearray(), 'len': 0}
        resp = {'status': None, 'ctype': '', 'buf': bytearray(), 'len': 0}
        started_at, t0 = ai_log._now(), time.perf_counter()

        async def recv():
            message = await receive()
            if message['type'] == 'http.request':
                body = message.get('body', b'')
                req['len'] += len(body)
                if len(req['buf']) < CAPTURE_REQUEST:
                    req['buf'].extend(body[:CAPTURE_REQUEST - len(req['buf'])])
                elif headers.get('content-type', '').startswith('multipart/form-data'):
                    # later parts of large uploads: still list their field/file names, never their bytes
                    req.setdefault('extra', bytearray()).extend(body[:4096])
            return message

        async def snd(message):
            if message['type'] == 'http.response.start':
                resp['status'] = message['status']
                for key, value in message.get('headers', []):
                    if key.lower() == b'content-type':
                        resp['ctype'] = value.decode('latin-1')
            elif message['type'] == 'http.response.body':
                body = message.get('body', b'')
                resp['len'] += len(body)
                if len(resp['buf']) < CAPTURE_RESPONSE:
                    resp['buf'].extend(body[:CAPTURE_RESPONSE - len(resp['buf'])])
            await send(message)

        error = None
        try:
            await self.app(scope, recv, snd)
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            try:
                await asyncio.to_thread(self._record, scope, headers, flow, label, ids, req, resp, started_at, t0, error)
            except Exception:
                pass

    @staticmethod
    def _record(scope, headers, flow, label, ids, req, resp, started_at, t0, error) -> None:
        status = resp['status']
        if flow == 'report' and status == 202:
            return  # report polling while it is still being built
        body = _summarize_response(resp['ctype'], bytes(resp['buf']), resp['len'])
        ids = dict(ids)
        if isinstance(body, dict):
            for key in ('round_id', 'project_id'):
                if isinstance(body.get(key), str):
                    ids.setdefault(key, body[key])
            proposal = body.get('proposal')
            if flow == 'analysis' and 'project_id' not in ids and isinstance(proposal, dict) and proposal.get('id'):
                ids['project_id'] = proposal['id']
        user_id = None
        try:
            from . import lab_auth
            cookie = headers.get('cookie', '')
            token = next((p.split('=', 1)[1] for p in (c.strip() for c in cookie.split(';')) if p.startswith(lab_auth.COOKIE + '=')), None)
            user = lab_auth._user(token) if token else None
            user_id = user['id'] if user else None
        except Exception:
            pass
        raw_req = bytes(req['buf']) + bytes(req.get('extra', b''))
        record_step(
            flow=flow, kind='voice' if flow == 'voice' else 'http', step=label,
            status='ERROR' if error or (status or 0) >= 400 else 'OK',
            latency_ms=round((time.perf_counter() - t0) * 1000), started_at=started_at,
            input={'method': scope['method'], 'path': scope['path'], 'query': scope.get('query_string', b'').decode('latin-1') or None,
                   'body': _summarize_request(headers.get('content-type', ''), raw_req, req['len'])},
            output={'status': status, 'body': body}, error=error, user_id=user_id, **ids)


# ---------------------------------------------------------------------------- spec catalog

def _step(key, label, kind, description, inputs, outputs, model=None, sync=None, note=None):
    return {'key': key, 'label': label, 'kind': kind, 'description': description, 'inputs': inputs,
            'outputs': outputs, 'model': model, 'sync': sync, 'note': note}


FLOW_SPEC = [
    {'key': 'analysis', 'title': '제안서 분석', 'description': '파일을 올리면 한 번 돌아가는 백그라운드 분석 그래프(LangGraph `proposal_analysis`). 결과는 제안서의 analysis_json에 저장됩니다.',
     'steps': [
        _step('POST /api/proposals', '제안서 등록', 'http', '파일을 디스크에 저장하고 분석을 시작한다. 확장자·크기(파일당 400MB)를 먼저 검사한다.',
              ['title', 'presentation_date', 'rfp / proposal / expected_qa (필수), presentation (선택) 파일'], ['proposal {id, status: ANALYZING}', '형식 오류면 422 + 파일별 메시지'], sync=True),
        _step('ingest', '파일 수집 (하위 단계 묶음)', 'graph_node', '1단계: 파일마다 읽기와 근거 색인을 한다. 파일 내용(파일 id + 해시)이 같으면 지난 결과를 그대로 쓰고, 바뀐 파일만 다시 처리한다.',
              ['제안서의 현재 파일들'], ['파일별 문단 목록', '파일별 벡터 namespace'], sync=False),
        _step('ingest:document_parse', '문서 읽기', 'graph_node', 'PDF·DOCX·TXT·MD·XLSX·PPTX·HWPX를 문단 단위로 쪼개고 위치(쪽·슬라이드·문단)와 섹션 제목을 보존한다. 파일 해시·파서 버전이 같으면 저장해 둔 결과(<file_id>.ingest.json)를 쓴다.',
              ['저장된 파일 4종', '파일 종류(RFP/PROPOSAL/EXPECTED_QA/PRESENTATION)'], ['문단 목록 {file_id, locator, section, quote}', '예상 Q&A 문항 목록(Q1.. / A:)'], sync=False),
        _step('ingest:evidence_index', '근거 색인', 'graph_node', '문단을 BGE-M3로 임베딩해 MariaDB 벡터 DB에 파일별 namespace로 저장한다. 바뀌지 않은 파일은 기존 임베딩을 재사용한다.',
              ['파일별 문단 목록'], ['namespace doc:<제안서>:<파일>:<해시> (파일마다)', '저장된 근거 개수', '파일별 재사용 여부'], 'BAAI/bge-m3 (로컬)', False),
        _step('evaluation_items', '평가 항목 추출', 'graph_node', 'RFP에서 평가 항목과 배점을 뽑는다(배점이 없으면 null). 평가 키워드가 많은 RFP 문단 최대 40개만 받는다.',
              ['RFP 문단(키워드 + 유사도로 고른 최대 40개)'], ['evaluation_items [{key I1.., name, points|null, evidence_refs}]'], 'gpt-6.1-terra', False),
        _step('expected_qa_generation', '예상 Q&A 자동 생성', 'graph_node', '예상 Q&A 파일이 없을 때만 RFP 평가 근거와 제안서 문단으로 예상 질문·답변을 만든다(파일이 있으면 아무것도 하지 않음).',
              ['RFP 평가 근거', '평가 항목별 제안서 문단(최대 40개)'], ['generated_expected_qa [{index, question, answer, item_key, evidence_refs}]'], 'gpt-6.1-terra', False),
        _step('judge_composition', '심사위원 구성', 'graph_node', '평가 항목에 맞춰 위원 5명(J1~J5)을 만든다. 기본 페르소나 5종(BIZ·TEC·OPS·QSS·PRF) 중 항목에 가까운 것을 연결한다.',
              ['evaluation_items', '기본 페르소나 5종'], ['judges [{key, name, focus, base_role, item_keys, persona_prompt}]'], 'gpt-6.1-terra', False),
        _step('rfp_requirements', 'RFP 요구사항 추출', 'graph_node', 'RFP에서 검증할 수 있는 요구사항(수량·장소·기한·자격 등)을 최대 30개 뽑는다.',
              ['RFP 문단', '평가 항목'], ['requirements [{id, text, rfp_ref, item_key, mandatory}]'], 'gpt-6.1-terra', False,
              '이 기능이 들어간 뒤에 분석한 제안서에만 기록이 있다.'),
        _step('rfp_alignment', 'RFP 대 제안서 정합성 점검', 'graph_node', '요구사항마다 제안서에서 가장 가까운 문단을 찾아 충족·부분·불일치·누락·확인 불가로 분류한다. 숫자가 다르면 코드가 불일치로 낮춘다.',
              ['요구사항', '요구사항별로 검색한 제안서 문단(최대 4개)'], ['alignment [{id, requirement, status, proposal_refs, reason, severity}]', 'alignment_summary'], 'gpt-6.1-terra', False),
        _step('gap_questions', '지적 질문 생성', 'graph_node', '불일치·누락·부분 충족 항목으로 지적 질문(최대 12개)을 만든다. 질문 세트의 별도 그룹(GAP)이 된다.',
              ['alignment 중 문제 항목', 'RFP·제안서 근거'], ['questions (origin GAP, gap 필드)'], 'gpt-6.1-terra', False),
        _step('initial_questions', '질문 생성 (예상 Q&A별 병렬)', 'graph_node', '예상 Q&A 문항마다 질문 후보를 정확히 25개 만든다. 근거는 40자 발췌만 받고 코드가 원문 문단으로 복원한다.',
              ['예상 질문·답변', '질문과 가까운 문단 12개(RFP·제안서·예상 Q&A 혼합)', '위원 J1~J5', '평가 항목'],
              ['questions [{question_text, criterion_key 상위/세부, asker, expert_roles, item_key, priority, evidence_refs}] × 25'], 'gpt-6.1-terra', False,
              '품질 검증 실패 시 1회 재생성. 한 문항이 실패하면 그 문항만 제외하고 경고.'),
        _step('question_index', '질문 색인', 'graph_node', '질문 문장을 임베딩해 벡터 DB에 저장한다(유사 질문 정리에 쓰임).',
              ['questions'], ['namespace pq:<제안서>', '저장된 질문 개수'], 'BAAI/bge-m3 (로컬)', False),
        _step('finalize', '마무리', 'graph_node', '결과를 제안서 행에 저장하고 상태를 READY(또는 FAILED)로 바꾼다.',
              ['위 단계의 결과 전체', '단계별 소요 시간'], ['analysis_json', 'status READY', 'progress 100'], sync=False)]},
    {'key': 'round', 'title': '연습 회차 (질의응답)', 'description': '화면 ↔ 서버 요청과 그 뒤에서 도는 판정 그래프(LangGraph `round_judge`). 답변을 낸 뒤 다음 질문은 판정을 기다리지 않고 Redis 질문 세트에서 즉시 꺼낸다.',
     'steps': [
        _step('POST /api/proposals/{id}/rounds', '회차 시작', 'http', '분석된 질문 풀을 Redis 질문 세트로 올리고 첫 질문을 정한다. 첫 질문 음성은 응답 전에 합성한다.',
              ['제안서 id'], ['round_id, round_no, time_limit_sec, judges', '첫 turn {turn_id, judge_key, text}'], sync=True),
        _step('question-audio', '질문 음성 합성(TTS)', 'voice', '질문 문장을 위원별 음성으로 합성한다. 미리 합성해 둔 캐시가 있으면 즉시 반환한다.',
              ['text', 'language=ko', 'judge_key (J1~J5)'], ['audio/mpeg (바이트 수만 기록)'], 'gpt-4o-mini-tts-2025-12-15', True),
        _step('partial', '실시간 부분 전사', 'voice', '말하는 동안 3초마다 지금까지의 녹음을 전사해 화면에 보여준다.',
              ['audio (지금까지의 녹음)', 'language', 'model=sensevoice'], ['text (부분 전사)', 'seconds'], 'sensevoice (로컬)', True),
        _step('turn-decision', '발화 종료 판단 + 전사', 'voice', '무음이 1초 이어지면 호출한다. 녹음을 전사하고 Smart Turn이 소리로 말이 끝났는지 판단한다.',
              ['audio', 'language', 'selected_jev_models=smart-turn'], ['text', 'turn_decision {choice complete/continuing, reason}'], 'sensevoice + Smart Turn (로컬)', True),
        _step('interrupt-check', '끼어들기 판단', 'http', '답변 도중 4초마다 호출. 8초 이후·전사 40자 이상·질문당 1회일 때만 Luna를 부른다.',
              ['turn_id', 'partial_transcript', 'elapsed_sec'], ['interrupt: false', '또는 interrupt true + turn {judge_key, text, reason}'], 'gpt-6-luna', True),
        _step('answer', '답변 제출 (다음 질문 즉시 반환)', 'http', '답변과 녹음을 저장하고, Redis에서 다음 질문을 꺼내 바로 돌려준다. 판정은 뒤에서 돈다.',
              ['turn_id', 'transcript (화면 실시간 전사)', 'duration_sec', 'audio'], ['turn (다음 질문)', 'judgment: null, judgment_pending: true', 'ended, counts, timing'], sync=True,
              note='다음 질문은 Luna가 미리 골라 둔 질문(next)이 유효하면 그것을, 없거나 무효면 규칙(큐 점수 최저 + 반복·완료·2회 실패 제외, 같은 위원 연속 회피)을 즉시 쓴다. Luna를 기다리지 않는다.'),
        _step('return', '끼어들기 뒤 복귀 선택', 'http', '끼어든 질문에 답한 뒤 "이어서 답변" 또는 "다음 질문으로"를 반영한다.',
              ['choice: continue | next'], ['turn (원래 질문 또는 다음 질문)'], sync=True),
        _step('final_stt', '최종 전사', 'voice', '판정 그래프 직전 단계: 제출된 녹음을 정확한 모델로 다시 전사한다. 판정 그래프는 이 전사를 입력으로 받고, 점수와 보고서도 이 전사를 쓴다.',
              ['녹음 파일'], ['정정된 전사문(live_transcript는 별도 보존)'], 'faster-whisper large-v3-turbo (로컬)', False),
        _step('answer_judgment', '답변 판정', 'graph_node', '질문의 확인 기준으로 답변을 판정한다. complete가 아니면 누락 항목을 적는다.',
              ['질문, 평가 기준, 답변 전사, 근거 문단'], ['judgment {status complete/incomplete/unclassified, missing_points, evidence}'], 'gpt-6-luna (추론 low)', False),
        _step('similarity_candidates', '유사 질문 후보 찾기', 'graph_node', '답변 판정과 병렬로, 답한 질문과 임베딩 코사인 0.85 이상인 미답변 질문 후보(최대 5개)를 미리 찾는다. 판정이 complete일 때만 쓰인다.',
              ['답한 질문', '질문 풀 · 회차 꼬리질문 벡터'], ['similar_candidates [{id, score}]'], 'BGE-M3', False),
        _step('similarity_propagation', '유사 질문 정리', 'graph_node', 'complete일 때, 임베딩 코사인 0.85 이상 후보 질문을 Luna가 같은 평가 기준인지 확인해 통과한 것만 완료로 표시한다.',
              ['판정된 질문', '유사 후보(최대 5개)'], ['완료로 표시된 질문 id들', 'propagation_candidates'], 'gpt-6-luna + BGE-M3', False),
        _step('followup_generation', '꼬리질문 생성', 'graph_node', 'incomplete이고 같은 기준에서 2회 실패하지 않았다면 관련 질문 2~3개를 만들어 큐에 우선순위를 높여 넣는다.',
              ['질문, 답변, 빠진 항목', '다시 검색한 근거'], ['followups_added', '큐에 삽입된 질문'], 'gpt-6-luna', False),
        _step('followup_generation:agent', '꼬리질문 근거 조사 (에이전트, 선택)', 'graph_node', 'PTSSAM_AGENT_FOLLOWUP=on일 때만: 꼬리질문을 만들기 전에 Luna가 읽기 전용 도구(제안서·RFP 검색, RFP 요구사항 조회, 이미 물은·대기 질문 확인)를 최대 4번 골라 부른다. 실패·한도·시간 초과면 기존 꼬리질문 생성으로 폴백하고 이유를 남긴다.',
              ['질문, 답변, 빠진 항목', '도구 결과(잘라서 전달)'], ['mode agent | fallback', 'tool_calls, steps [{tool, args, latency_ms}]', 'fallback_reason'], 'gpt-6-luna', False),
        _step('next_question_select', '다음 질문 미리 선택', 'graph_node', '답변 제출·회차 시작 직후(그리고 판정으로 꼬리질문이 들어오거나 완료가 전파되면 다시) 규칙 순서 상위 후보 중 다음 질문 1개를 Luna가 고른다. 직전 판정, 위원 분포(같은 위원 연속·독점 방지), 미해결 기준, GAP 여부를 본다. 후보 밖 id·시간 초과·실패면 버리고 규칙 순서를 쓴다.',
              ['후보 상위 6개(규칙 순서)', '직전 답변·판정', '지금까지 물은 질문·위원 분포', '미해결 기준'], ['Redis next {question_id, reason}', '이유는 관리자 추적에만 표시'], 'gpt-6-luna (추론 low)', False,
              '그래프 `round_next_question`(collect_candidates → luna_select → store_next). 꼬리질문이 큐에 들어오면 next는 무효화된다.'),
        _step('tts_prefetch', '음성 미리 합성', 'graph_node', '큐의 새 맨 앞 질문 음성을 미리 만들어 둔다.',
              ['다음 후보 질문'], ['합성 캐시 적재'], 'gpt-4o-mini-tts-2025-12-15', False),
        _step('end', '회차 종료', 'http', '회차를 닫고 보고서 작업을 시작한다. 답한 질문이 0개면 409.',
              ['duration_sec', 'reason: user | timeout | completed'], ['summary {questions, followups, interruptions, duration_sec}'], sync=True)]},
    {'key': 'report', 'title': '보고서 생성', 'description': '회차가 끝나면 도는 보고서 그래프(LangGraph `round_report`). 질문마다 위원 5명이 4개 지표를 채점한다.',
     'steps': [
        _step('prepare', '준비', 'graph_node', '남은 판정·최종 전사를 최대 30초 기다리고, 답한 질문만 모아 대화 스레드와 근거를 만든다.',
              ['회차 상태', '질문별 대화(질문·답변·끼어들기)'], ['질문별 스레드', '질문별 근거 문단(질문 근거 + 답변으로 다시 검색)'], sync=False),
        _step('question', '질문 하나의 처리 (하위 단계 묶음)', 'graph_node', '질문마다 아래 단계(주장 확인 → 채점 → 코칭 → 검수)를 한 묶음으로 병렬 처리한다. 질문 수만큼 나타난다.',
              ['질문 스레드와 근거'], ['질문 결과'], sync=False),
        _step('question:claim_check', '답변 주장 RAG 확인', 'graph_node', '답변 문장별로 제안서·RFP 문단을 검색하고 주장이 일치하는지 판정한다.',
              ['답변 문장', '문장별 제안서 3·RFP 2개 문단'], ['claim_checks [{claim, verdict SUPPORTED/CONTRADICTED/NOT_FOUND/UNCLEAR, evidence, reason}]'], 'gpt-6.1-terra', False,
              '이 기능이 들어간 뒤에 만든 보고서에만 기록이 있다.'),
        _step('question:claim_check:agent', '주장 근거 보강 (에이전트, 선택)', 'graph_node', 'PTSSAM_AGENT_CLAIM_CHECK=on일 때만: 판정 전에 문서 검색·인용 근거 다시 열기를 최대 4번 해서 문장별 근거를 보강한 뒤, 같은 사실 확인 호출·코드 가드로 판정한다. 실패·한도·시간 초과면 기존 주장 확인으로 폴백하고 이유를 남긴다.',
              ['답변 문장과 문장별 근거(앞부분만)', '도구 결과'], ['mode agent | fallback', 'tool_calls, steps', 'fallback_reason'], 'gpt-6.1-terra', False),
        _step('question:judge_scoring', '위원 5명 채점', 'graph_node', '위원 5명이 각자 분야·페르소나 관점으로 정확성·논리성·설득력·대응 태도를 1~10점 정수로 채점한다(병렬).',
              ['대화', '근거', '위원 분야·페르소나·담당 항목', '주장 확인 결과'], ['위원별 지표 점수와 이유'], 'gpt-6.1-terra', False),
        _step('question:coaching', '전문가 피드백', 'graph_node', '질문의 전문가 위원이 피드백과 모범 답변을 쓴다.',
              ['채점 결과', '근거'], ['feedback, model_answer, evidence_refs'], 'gpt-6.1-terra', False),
        _step('question:audit', '검수관', 'graph_node', '피드백의 사실·근거를 원문과 대조한다. 오류면 재작성을 요청한다.',
              ['feedback', '근거'], ['audit {PASS | REWRITE, reason}'], 'gpt-6.1-terra', False),
        _step('question:rewrite', '재작성', 'graph_node', '검수에서 반려되면 작성 위원이 다시 쓴다(최대 2회).', ['반려 사유'], ['수정된 feedback'], 'gpt-6.1-terra', False),
        _step('question:human_review', '사람 검토 전환', 'graph_node', '2회 재작성 뒤에도 통과하지 못하면 자동 통과시키지 않고 사람 검토로 표시한다.', ['검수 이력'], ['audit HUMAN_REVIEW'], sync=False),
        _step('question:finalize', '질문별 마무리', 'graph_node', '지표별 절사 평균(전문가 점수 보호)을 계산해 질문 결과를 만든다.', ['위원별 점수'], ['질문 결과 {scores, avg, feedback, evidence}'], sync=False),
        _step('aggregate', '집계', 'graph_node', '4개 지표 평균, 직전 회차 대비 변화, RFP 항목별 약점, 질문을 낮은 점수 순으로 정렬한다.', ['질문 결과들', '직전 회차 보고서'], ['indicators, item_table, weakest_note, questions'], sync=False),
        _step('save', '저장', 'graph_node', '보고서를 저장하고 회차 상태를 REPORTED로 바꾼다.', ['보고서'], ['lab_reports 행'], sync=False)]},
]


# ---------------------------------------------------------------------------- admin queries

SPECIAL_LABELS = {'__graph__': '그래프 전체 실행'}
KIND_AI_TASKS = {'analysis': ('initial_questions',), 'round': ('session_updates',),
                 'report': ('judge_evaluation', 'feedback_audit')}


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    # SQLite's CURRENT_TIMESTAMP is UTC without a zone marker; astimezone() on a naive value would assume the
    # server's local zone (KST) and shift it by 9 hours.
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z' if value else None


def _count(db, sql: str, params: tuple) -> int:
    return int(db.execute(sql, params).fetchone()[0])


def _loads(value: str | None) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


def _run_counts(db, kind: str, project_id: str | None, round_id: str | None, owner_id: str | None = None,
                window: tuple[str | None, str | None] | None = None) -> dict:
    tasks = KIND_AI_TASKS[kind]
    marks = ','.join('?' * len(tasks))
    if kind == 'analysis':
        steps = _count(db, "SELECT COUNT(*) FROM lab_flow_steps WHERE flow='analysis' AND project_id=?", (project_id,))
        errors = _count(db, "SELECT COUNT(*) FROM lab_flow_steps WHERE flow='analysis' AND project_id=? AND status='ERROR'", (project_id,))
        ai = _count(db, f'SELECT COUNT(*) FROM lab_ai_logs WHERE project_id=? AND round_id IS NULL AND task IN ({marks})', (project_id, *tasks))
        ai_err = _count(db, f"SELECT COUNT(*) FROM lab_ai_logs WHERE project_id=? AND round_id IS NULL AND status='ERROR' AND task IN ({marks})", (project_id, *tasks))
    else:
        flows = "('round','voice')" if kind == 'round' else "('report')"
        steps = _count(db, f'SELECT COUNT(*) FROM lab_flow_steps WHERE round_id=? AND flow IN {flows}', (round_id,))
        errors = _count(db, f"SELECT COUNT(*) FROM lab_flow_steps WHERE round_id=? AND flow IN {flows} AND status='ERROR'", (round_id,))
        ai = _count(db, f'SELECT COUNT(*) FROM lab_ai_logs WHERE round_id=? AND task IN ({marks})', (round_id, *tasks))
        ai_err = _count(db, f"SELECT COUNT(*) FROM lab_ai_logs WHERE round_id=? AND status='ERROR' AND task IN ({marks})", (round_id, *tasks))
        if kind == 'round' and owner_id and window and window[0]:
            # voice calls carry no round id: they belong to the round by owner and time window (same as the timeline)
            args = (owner_id, window[0], window[1])
            steps += _count(db, "SELECT COUNT(*) FROM lab_flow_steps WHERE flow='voice' AND user_id=? AND created_at BETWEEN ? AND ?", args)
            errors += _count(db, "SELECT COUNT(*) FROM lab_flow_steps WHERE flow='voice' AND status='ERROR' AND user_id=? AND created_at BETWEEN ? AND ?", args)
    return {'step_count': steps, 'ai_call_count': ai, 'error_count': errors + ai_err}


def _voice_window(run: dict) -> tuple[str | None, str | None]:
    start = _parse_ts(run.get('started_at'))
    end = (_parse_ts(run.get('finished_at')) or datetime.now(timezone.utc)) + timedelta(seconds=5)
    return _iso(start), _iso(end)


def _run_row(row: dict, kind: str) -> dict:
    """Common run header from a lab_projects row (analysis) or lab_sessions row (round/report)."""
    if kind == 'analysis':
        started = _parse_ts(row['analysis_started_at']) or _parse_ts(row['created_at'])
        finished = _parse_ts(row['updated_at']) if row['status'] in ('READY', 'FAILED') else None
        return {'run_id': row['id'], 'kind': kind, 'title': row['title'], 'owner_email': row['email'],
                'status': row['status'], 'started_at': _iso(started), 'finished_at': _iso(finished),
                'duration_ms': round((finished - started).total_seconds() * 1000) if started and finished else None,
                'error': row['error'], 'project_id': row['id'], 'round_id': None}
    state = _loads(row['state_json']) or {}
    started = _parse_ts(state.get('started_at')) or _parse_ts(row['created_at'])
    if kind == 'round':
        finished = _parse_ts(state.get('ended_at'))
        status = state.get('status')
    else:
        finished = _parse_ts(row['updated_at']) if state.get('status') in ('REPORTED', 'REPORT_FAILED') else None
        status = state.get('status')
    title = f"{row['title'] or '제안서'} · {state.get('round_no') or '?'}회차"
    return {'run_id': row['id'], 'kind': kind, 'title': title, 'owner_email': row['email'], 'status': status,
            'started_at': _iso(started), 'finished_at': _iso(finished),
            'duration_ms': round((finished - started).total_seconds() * 1000) if started and finished else None,
            'error': state.get('report_error'), 'project_id': row['project_id'], 'round_id': row['id']}


def list_runs(kind: str, limit: int = 30, before: str | None = None) -> dict:
    if kind not in KIND_AI_TASKS:
        raise ValueError('kind must be analysis, round or report')
    limit = max(1, min(int(limit), 100))
    with closing(ai_log.connect()) as db:
        lab_store.attach_core_snapshot(db)   # 제안·회차는 ai_records 에 있다(PTSD-254)
        if kind == 'analysis':
            sql = ('SELECT p.id, p.title, p.status, p.error, p.created_at, p.analysis_started_at, p.updated_at, u.email '
                   'FROM lab_projects p LEFT JOIN lab_users u ON u.id=p.owner_id '
                   "WHERE p.deleted_at IS NULL AND (p.analysis_json IS NOT NULL OR p.status IN ('ANALYZING','FAILED'))")
            params: list = []
            if before:
                sql += ' AND p.created_at < ?'
                params.append(before)
            sql += ' ORDER BY p.created_at DESC LIMIT ?'
            params.append(limit + 1)
        else:
            sql = ('SELECT s.id, s.project_id, s.owner_id, s.state_json, s.created_at, s.updated_at, p.title, u.email '
                   'FROM lab_sessions s LEFT JOIN lab_projects p ON p.id=s.project_id LEFT JOIN lab_users u ON u.id=s.owner_id '
                   "WHERE json_extract(s.state_json,'$.kind')='round'")
            params = []
            if kind == 'report':
                sql += " AND json_extract(s.state_json,'$.status') IN ('REPORTING','REPORTED','REPORT_FAILED')"
            if before:
                sql += ' AND s.created_at < ?'
                params.append(before)
            sql += ' ORDER BY s.created_at DESC LIMIT ?'
            params.append(limit + 1)
        db.row_factory = __import__('sqlite3').Row
        rows = [dict(r) for r in db.execute(sql, params).fetchall()]
        more = len(rows) > limit
        rows = rows[:limit]
        runs = []
        for row in rows:
            run = _run_row(row, kind)
            run.update(_run_counts(db, kind, run['project_id'], run['round_id'], row.get('owner_id'), _voice_window(run)))
            runs.append(run)
        return {'runs': runs, 'next_before': rows[-1]['created_at'] if more and rows else None}


def _ai_item(row: dict) -> dict:
    preview = row.get('error') if row['status'] == 'ERROR' else (row.get('response_json') or '')
    return {'id': row['id'], 'task': row['task'], 'model': row['model'], 'status': row['status'],
            'latency_ms': row['latency_ms'], 'purpose': row['purpose'], 'turn_id': row['turn_id'],
            'input_tokens': row['input_tokens'], 'output_tokens': row['output_tokens'], 'created_at': row['created_at'],
            'preview': (preview or '')[:160]}


def run_timeline(kind: str, run_id: str) -> dict | None:
    if kind not in KIND_AI_TASKS:
        raise ValueError('kind must be analysis, round or report')
    import sqlite3
    with closing(ai_log.connect()) as db:
        lab_store.attach_core_snapshot(db)   # 제안·회차는 ai_records 에 있다(PTSD-254)
        db.row_factory = sqlite3.Row
        if kind == 'analysis':
            row = db.execute('SELECT p.id, p.title, p.status, p.error, p.created_at, p.analysis_started_at, p.updated_at, u.email '
                             'FROM lab_projects p LEFT JOIN lab_users u ON u.id=p.owner_id WHERE p.id=?', (run_id,)).fetchone()
        else:
            row = db.execute('SELECT s.id, s.project_id, s.owner_id, s.state_json, s.created_at, s.updated_at, p.title, u.email '
                             'FROM lab_sessions s LEFT JOIN lab_projects p ON p.id=s.project_id LEFT JOIN lab_users u ON u.id=s.owner_id '
                             'WHERE s.id=?', (run_id,)).fetchone()
        if row is None:
            return None
        row = dict(row)
        run = _run_row(row, kind)
        run.update(_run_counts(db, kind, run['project_id'], run['round_id'], row.get('owner_id'), _voice_window(run)))
        tasks = KIND_AI_TASKS[kind]
        marks = ','.join('?' * len(tasks))
        if kind == 'analysis':
            step_rows = db.execute("SELECT * FROM lab_flow_steps WHERE flow='analysis' AND project_id=? ORDER BY created_at,id", (run_id,)).fetchall()
            ai_rows = db.execute(f'SELECT * FROM lab_ai_logs WHERE project_id=? AND round_id IS NULL AND task IN ({marks}) ORDER BY created_at,id', (run_id, *tasks)).fetchall()
        else:
            flows = ('round',) if kind == 'round' else ('report',)
            step_rows = list(db.execute(f"SELECT * FROM lab_flow_steps WHERE round_id=? AND flow IN ({','.join('?' * len(flows))}) ORDER BY created_at,id", (run_id, *flows)).fetchall())
            if kind == 'round':
                lo, hi = _voice_window(run)
                if lo and row.get('owner_id'):
                    step_rows += db.execute("SELECT * FROM lab_flow_steps WHERE flow='voice' AND user_id=? AND created_at BETWEEN ? AND ? ORDER BY created_at,id",
                                            (row['owner_id'], lo, hi)).fetchall()
                    step_rows.sort(key=lambda r: (r['created_at'], r['id']))
            ai_rows = db.execute(f'SELECT * FROM lab_ai_logs WHERE round_id=? AND task IN ({marks}) ORDER BY created_at,id', (run_id, *tasks)).fetchall()
    steps = []
    for r in step_rows:
        r = dict(r)
        label = SPECIAL_LABELS.get(r['step']) or next((s['label'] for f in FLOW_SPEC for s in f['steps'] if s['key'] == r['step']), None) or r['step']
        steps.append({'id': r['id'], 'started_at': r['created_at'], 'latency_ms': r['latency_ms'], 'flow': r['flow'],
                      'kind': r['kind'], 'step': r['step'], 'label': label, 'status': r['status'],
                      'input': _loads(r['input_json']), 'output': _loads(r['output_json']), 'error': r['error'],
                      'turn_id': r['turn_id'], 'ai_calls': [], '_start': _parse_ts(r['created_at'])})
    unassigned = []
    nodes = [s for s in steps if s['kind'] == 'graph_node' and s['_start'] and s['latency_ms'] is not None]
    tol = timedelta(milliseconds=300)
    for ai in (_ai_item(dict(r)) for r in ai_rows):
        end = _parse_ts(ai['created_at'])        # inserted when the call finished
        best, best_gap = None, None
        if end:
            start = end - timedelta(milliseconds=ai['latency_ms'] or 0)
            for node in nodes:
                node_end = node['_start'] + timedelta(milliseconds=node['latency_ms'])
                # the whole call must fit inside the node's window (parallel branches share names and overlap)
                if start < node['_start'] - tol or end > node_end + tol:
                    continue
                if ai['turn_id'] and node['turn_id'] and ai['turn_id'] != node['turn_id']:
                    continue
                gap = abs((start - node['_start']).total_seconds()) + abs((node_end - end).total_seconds())
                if best is None or gap < best_gap:
                    best, best_gap = node, gap
        (best['ai_calls'] if best else unassigned).append(ai)
    for step in steps:
        step.pop('_start', None)
    return {'run': run, 'steps': steps, 'unassigned_ai': unassigned}


def queue_state(round_id: str) -> dict:
    from .question_store import QuestionStoreUnavailable, open_question_store
    try:
        store = open_question_store()
        if not store.exists(round_id):
            return {'available': False, 'reason': '이 회차의 질문 세트가 없습니다(시작 전이거나 7일이 지나 만료되었거나 삭제됨).',
                    'counts': {}, 'failures': {}, 'next': [], 'pending_jobs': 0}
        statuses = store.statuses(round_id)
        counts = {k: 0 for k in ('pending', 'asked', 'complete', 'incomplete', 'unclassified', 'blocked')}
        for value in statuses.values():
            key = str(value).lower()
            counts[key] = counts.get(key, 0) + 1
        counts['total'] = len(statuses)
        return {'available': True, 'reason': None, 'counts': counts, 'failures': store.failures(round_id),
                'next': [{'id': q.get('id'), 'question_text': q.get('question_text'), 'asker': q.get('asker'),
                          'criterion_key': q.get('criterion_key'), 'score': q.get('queue_score'),
                          'priority': q.get('priority'), 'origin': q.get('origin')} for q in store.peek(round_id, 15)],
                'pending_jobs': store.pending_jobs(round_id)}
    except QuestionStoreUnavailable as exc:
        return {'available': False, 'reason': f'질문 세트 저장소(Redis)에 연결하지 못했습니다: {exc}', 'counts': {}, 'failures': {}, 'next': [], 'pending_jobs': 0}
    except Exception as exc:  # the admin page must render even when the store misbehaves
        logger.exception('queue state failed')
        return {'available': False, 'reason': f'{type(exc).__name__}: {exc}', 'counts': {}, 'failures': {}, 'next': [], 'pending_jobs': 0}
