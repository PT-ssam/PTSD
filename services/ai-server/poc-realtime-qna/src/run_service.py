"""운영용 AI 워커(service_app) 실행. 임베딩 모델을 먼저 올려 첫 분석 작업이 느려지지 않게 한다.

설정은 환경변수로만 받는다(컨테이너 · 쿠버네티스 Secret). PoC 화면 서버는 ``python -m src.run_local`` 로 따로 띄운다.
"""
import os
import time

from .service_profile import profile


def main():
    import uvicorn
    from .log_setup import configure_logging
    configure_logging()
    from .ai_eval.dbconn import prepare_schema_on_start
    message = prepare_schema_on_start()  # PTSSAM_PG_PREPARE_ON_START=1 일 때만. 실패해도 계속 뜬다
    if message:
        print(message, flush=True)
    if profile() == 'legacy' and os.environ.get('PTSSAM_WARM_EMBEDDING', '1') != '0':
        from .ai_eval.embeddings import configured_embedding_provider
        started = time.perf_counter()
        vectors = configured_embedding_provider().embed(['발표 연습을 준비합니다.'])
        print(f'Embedding ready: {len(vectors[0].vector)} dimensions, {time.perf_counter()-started:.2f}s', flush=True)
    uvicorn.run('src.service_app:app', host=os.environ.get('PTSSAM_HOST', '127.0.0.1'),
                port=int(os.environ.get('PTSSAM_PORT', '8000')), proxy_headers=True,
                forwarded_allow_ips=os.environ.get('PTSSAM_FORWARDED_ALLOW_IPS', '127.0.0.1'))


if __name__ == '__main__':
    main()
