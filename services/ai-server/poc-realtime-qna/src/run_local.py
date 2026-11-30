"""Start the local web server after warming the configured embedding provider."""
import time
from pathlib import Path
from dotenv import load_dotenv


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    from .service_profile import profile
    if profile() != 'legacy':   # org file-jobs profile (local/dev/prod): run the internal service app
        from .run_service import main as run_service
        return run_service()
    import os
    from .ai_eval import jobs
    if jobs.role() == 'worker':   # same image, different role: no web server, consume jobs only
        from .run_worker import main as worker_main
        return worker_main()
    jobs.queue_kind()  # fail fast on an invalid PTSSAM_ROLE / PTSSAM_JOB_QUEUE combination
    import uvicorn
    if jobs.role() == 'all':
        # role web skips warm-up: analysis runs on workers; round models load lazily on first use.
        from .ai_eval.embeddings import configured_embedding_provider, remote_embedding_endpoint
        started = time.perf_counter()
        provider = configured_embedding_provider()
        try:
            vectors = provider.embed(['발표 연습을 준비합니다.'])
            print(f'Embedding ready: {len(vectors[0].vector)} dimensions, {time.perf_counter()-started:.2f}s', flush=True)
        except Exception as exc:
            if not remote_embedding_endpoint():
                raise
            # A remote embedding host that is off must not crash-loop the web pod; requests retry it later.
            print(f'Remote embedding not reachable at startup: {type(exc).__name__}: {exc}', flush=True)
        _warm_final_stt()
    # Local default stays 127.0.0.1:8000. In a container, set PTSSAM_HOST=0.0.0.0 and put it behind an HTTPS proxy
    # (the browser only allows the microphone on HTTPS); PTSSAM_FORWARDED_ALLOW_IPS lets the proxy's X-Forwarded-Proto through.
    uvicorn.run('src.web_demo:app', host=os.environ.get('PTSSAM_HOST', '127.0.0.1'),
                port=int(os.environ.get('PTSSAM_PORT', '8000')), proxy_headers=True,
                forwarded_allow_ips=os.environ.get('PTSSAM_FORWARDED_ALLOW_IPS', '127.0.0.1'))


def _warm_final_stt():
    # Answers are re-transcribed with faster-whisper (large-v3-turbo by default); load it now so the first answer is not ~10s slower.
    import io, os, wave
    model = os.environ.get('PTSSAM_FINAL_STT_MODEL', 'faster-whisper-turbo').strip()
    if model in ('', 'off'):
        return
    started = time.perf_counter()
    try:
        from .web_demo import _local_transcribe
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000); out.writeframes(b'\x00\x00' * 16000)
        _local_transcribe(model, buffer.getvalue(), 'ko')
        print(f'Final STT ready: {model}, {time.perf_counter()-started:.2f}s', flush=True)
    except Exception as exc:  # the server still works; answers fall back to the live transcript
        print(f'Final STT warm-up failed ({model}): {exc}', flush=True)


if __name__ == '__main__':
    main()
