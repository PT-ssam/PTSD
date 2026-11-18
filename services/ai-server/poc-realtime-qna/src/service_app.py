"""운영용 AI 워커 앱: BE 가 부르는 내부 API(/internal/*)와 헬스체크만 연다.

web_demo.py(PoC 화면 · 회원가입 · 로그인 · 관리자 · 일정 · /api/lab/* · STT 벤치마크 · /api/proposals 직접 업로드 ·
실시간 회차)는 여기에 넣지 않는다. 로컬 PoC 는 지금처럼 ``python -m src.run_local`` 로 따로 띄운다.

실시간 회차(round) 라우트는 BE↔AI 프로토콜이 정해지면 /internal/rounds/* 로 새로 만든다. 그 전까지 운영 앱에는
없다(잠정 노출도 하지 않음). 판정 · 평가 로직은 rounds.py 안에 그대로 있어 그때 재사용한다.

실행: ``python -m src.run_service`` (Dockerfile 기본 CMD). 라우트 목록은 ../docs/API.md 참고.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .ai_eval import document_jobs
from .ai_eval.object_storage import configured_bucket


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 재시작으로 끊긴 작업 정리 + QUEUED 재투입 + 못 보낸 콜백 재전송
    document_jobs.runner.start()
    try:
        yield
    finally:
        document_jobs.runner.stop()


app = FastAPI(title='PT쌤 AI 워커 (내부 API)', version='1.0.0', lifespan=lifespan)
app.add_exception_handler(document_jobs.InternalAuthError, document_jobs.internal_auth_error_handler)
app.include_router(document_jobs.router)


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


@app.get('/health/ready')
def ready():
    """BE 연동에 필요한 설정이 들어왔는지 본다(값은 노출하지 않고 있음/없음만)."""
    checks = {
        'internalToken': bool(os.environ.get('PTSSAM_INTERNAL_TOKEN')),
        's3Bucket': bool(configured_bucket()),
        'beBaseUrl': bool(os.environ.get('PTSSAM_BE_BASE_URL', '').strip()),
    }
    try:
        with document_jobs._db() as db:
            db.execute('SELECT 1')
        checks['jobStore'] = True
    except Exception:
        checks['jobStore'] = False
    ok = checks['internalToken'] and checks['s3Bucket'] and checks['jobStore']
    return JSONResponse(status_code=200 if ok else 503, content={'status': 'ready' if ok else 'not_ready',
                                                                 'checks': checks})
