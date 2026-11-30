"""운영용 AI 워커 앱: BE 가 부르는 내부 API(/internal/*)와 헬스체크만 연다.

web_demo.py(PoC 화면 · 회원가입 · 로그인 · 관리자 · 일정 · /api/lab/* · STT 벤치마크 · /api/proposals 직접 업로드 ·
실시간 회차)는 여기에 넣지 않는다. 로컬 PoC 는 지금처럼 ``python -m src.run_local`` 로 따로 띄운다.

실시간 회차(round) 라우트는 BE↔AI 프로토콜이 정해지면 /internal/rounds/* 로 새로 만든다. 그 전까지 운영 앱에는
없다(잠정 노출도 하지 않음). 판정 · 평가 로직은 rounds.py 안에 그대로 있어 그때 재사용한다.

실행: ``python -m src.run_service`` (Dockerfile 기본 CMD). 라우트 목록은 ../docs/API.md 참고.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .ai_eval import document_jobs
from .ai_eval.object_storage import configured_bucket
from .service_profile import profile

logger = logging.getLogger('ptssam.service_app')

legacy = profile() == 'legacy'
if legacy:
    runner = document_jobs.runner
    router = document_jobs.router
else:
    from .file_jobs import api, store
    router = api.router


def _recover_jobs_with_retry(attempts: int = 12) -> bool:
    """미완료 초안·위원 작업 복구. 작업 기록이 BE(PTSSAM_STATE_BACKEND=be)에 있으면 BE 가 아직 안 떴을 수 있으니
    서버 시작을 막지 않고 뒤에서 다시 시도한다(5초부터 두 배씩, 최대 60초 간격)."""
    import time
    delay = 5.0
    for attempt in range(1, attempts + 1):
        try:
            recover_draft_jobs()
            recover_persona_jobs()
            return True
        except Exception as exc:  # noqa: BLE001 - 저장소에 닿지 못함 등
            logger.warning('job recovery attempt %d/%d failed: %s: %s', attempt, attempts, type(exc).__name__, exc)
            if attempt < attempts:
                time.sleep(delay)
                delay = min(60.0, delay * 2)
    logger.error('job recovery gave up after %d attempts', attempts)
    return False


def _start_job_recovery() -> None:
    import threading
    threading.Thread(target=_recover_jobs_with_retry, name='job-recovery', daemon=True).start()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not legacy:
        validate_file_config()
    if ai_jobs_enabled and not _recover_jobs_with_retry(attempts=1):   # 바로 한 번, 안 되면 뒤에서 다시 시도
        _start_job_recovery()

    # 기존 문서 분석 작업의 미전송 콜백과 큐를 복구한다.
    if legacy:
        runner.start()
        try:
            yield
        finally:
            runner.stop()
    else:
        yield


app = FastAPI(title='PT쌤 AI 워커 (내부 API)', version='1.0.0', lifespan=lifespan)
app.add_exception_handler(document_jobs.InternalAuthError, document_jobs.internal_auth_error_handler)
app.include_router(router)

# AI 작업(P-04): 최초 위원 초안 · 페르소나(질문 생성) · 평가. 위 라우터 뒤에 붙여서 겹치는 경로
# (/internal/document-jobs)는 프로필 쪽 구현이 그대로 우선한다. PTSSAM_AI_JOBS=off 로 끌 수 있다.
# Dockerfile.file-jobs(최소 패키지 임베딩 워커)처럼 에이전트 의존성이 없는 이미지에서는 건너뛴다.
ai_jobs_enabled = False
if os.environ.get('PTSSAM_AI_JOBS', 'on').strip().lower() not in {'off', '0', 'false'}:
    try:
        from .ai_eval.be_initial_drafts import recover_draft_jobs, router as be_initial_drafts_router
        from .ai_eval.be_jobs import recover_persona_jobs, router as be_jobs_router
        from .ai_eval.evaluation_jobs import router as evaluation_jobs_router
    except ImportError as exc:
        print(f'AI job routes disabled (missing dependency: {exc.name})', flush=True)
    else:
        app.include_router(be_initial_drafts_router)
        app.include_router(be_jobs_router)
        app.include_router(evaluation_jobs_router)
        # 실시간 회차 WS(J-03, #58 텍스트 모드 대체): BE SessionWebSocketHandler가 중계하는 /internal/ws/sessions.
        # 음성 모델은 WS가 연결될 때 올린다. 개발용 answer.text로 음성 없이도 시험할 수 있다.
        from .ai_eval.session_audio import router as session_audio_router
        app.include_router(session_audio_router)
        ai_jobs_enabled = True


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI 기본 422 형식 대신 다른 오류와 같은 {"error": {...}} 모양으로 돌려준다.
    details = [{'loc': list(err.get('loc', ())), 'msg': err.get('msg', '')} for err in exc.errors()]
    return JSONResponse(status_code=422, content={'error': {
        'code': 'INVALID_REQUEST', 'message': '요청 형식이 올바르지 않습니다.', 'details': details}})


@app.get('/health')
def health():
    """살아 있는지만 본다(인증 없음, 쿠버네티스 liveness · Docker HEALTHCHECK 용)."""
    return {'status': 'ok'}


def file_config_checks():
    from urllib.parse import urlsplit

    def url_ok(name):
        try:
            value = urlsplit(os.getenv(name, ''))
            return bool(value.scheme in {'http', 'https'} and value.hostname)
        except ValueError:
            return False

    from .file_jobs.embedding import embedding_provider
    # Constructor validates credentials/URL/model configuration. Inference and
    # local weight loading happen only when the worker calls embed().
    try:
        embedding_provider()
        embedding_ok = True
    except (ValueError, RuntimeError):
        embedding_ok = False
    return {
        'internalToken': bool(api.dispatch_token().strip()),
        's3Bucket': bool(configured_bucket()),
        'beBaseUrl': url_ok('PTSSAM_BE_BASE_URL'),
        'callbackToken': bool((os.getenv('DOCUMENT_JOB_CALLBACK_TOKEN') or
                               os.getenv('PTSSAM_BE_CALLBACK_TOKEN', '')).strip()),
        'embeddingConfig': embedding_ok,
        'fileJobsRedis': bool(os.getenv('FILE_JOBS_REDIS_URL', '').strip()),
    }


def validate_file_config():
    missing = [name for name, ok in file_config_checks().items() if not ok]
    if missing:
        raise ValueError('Invalid file-job configuration: ' + ', '.join(missing))


@app.get('/health/ready')
def ready():
    """BE 연동에 필요한 설정이 들어왔는지 본다(값은 노출하지 않고 있음/없음만)."""
    checks = {
        'internalToken': bool(os.environ.get('PTSSAM_INTERNAL_TOKEN')),
        's3Bucket': bool(configured_bucket()),
        'beBaseUrl': bool(os.environ.get('PTSSAM_BE_BASE_URL', '').strip()),
    } if legacy else file_config_checks()
    try:
        if legacy:
            with document_jobs._db() as db:
                db.execute('SELECT 1')
        else:
            store.client().ping()
        checks['jobStore'] = True
    except Exception:
        checks['jobStore'] = False
    ok = (checks['internalToken'] and checks['s3Bucket'] and checks['jobStore']) if legacy else all(checks.values())
    return JSONResponse(status_code=200 if ok else 503, content={'status': 'ready' if ok else 'not_ready',
                                                                 'checks': checks})
