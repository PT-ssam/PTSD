"""AI worker process: consume queued jobs (proposal analysis) from lab_jobs / Redis.

Run with the same image and .env as the web, e.g. ``PTSSAM_ROLE=worker python -m src.run_worker``.
Health: ``GET http://$PTSSAM_HOST:$PTSSAM_WORKER_HEALTH_PORT/healthz`` (default 127.0.0.1:8001; 0 disables)
returns 200 while the claim loop is ticking, else 503 — usable as a k8s liveness/readiness probe.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv


def _health_server(worker, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            if self.path.split('?')[0] not in ('/healthz', '/health'):
                self.send_response(404)
                self.end_headers()
                return
            body = worker.health()
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(200 if body['ok'] else 503)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):  # keep probe noise out of the logs
            return None

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True, name='worker-health').start()
    return server


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    os.environ.setdefault('PTSSAM_ROLE', 'worker')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    from .ai_eval import jobs
    if jobs.role() != 'worker':
        raise SystemExit(f'run_worker 는 PTSSAM_ROLE=worker 로 실행해야 합니다 (현재 {jobs.role()}).')
    jobs.queue_kind()  # validate before loading models
    from .ai_eval import proposals  # registers the proposal_analysis job type
    from .ai_eval.ai_log import install_log_handler
    install_log_handler()
    # Analysis embeds evidence with the configured provider (BGE-M3): load it once before taking jobs.
    from .ai_eval.embeddings import configured_embedding_provider
    started = time.perf_counter()
    vectors = configured_embedding_provider().embed(['발표 연습을 준비합니다.'])
    print(f'Embedding ready: {len(vectors[0].vector)} dimensions, {time.perf_counter()-started:.2f}s', flush=True)
    proposals.recover_interrupted_analyses()   # queue mode: only rows with no live job become FAILED
    worker = jobs.Worker()
    worker.start(jobs.concurrency())
    port = int(os.environ.get('PTSSAM_WORKER_HEALTH_PORT', '8001'))
    server = _health_server(worker, os.environ.get('PTSSAM_HOST', '127.0.0.1'), port) if port else None
    print(f'Worker {worker.worker_id} started: queue={jobs.queue_kind()}, concurrency={jobs.concurrency()}, '
          f'health={"off" if not port else port}', flush=True)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    # Stop claiming, give running jobs a short drain; one still running after that is abandoned and its
    # lease expires, so another worker re-runs it.
    worker.stop()
    deadline = time.monotonic() + float(os.environ.get('PTSSAM_WORKER_DRAIN_SEC', '20'))
    while worker.health()['running_jobs'] and time.monotonic() < deadline:
        time.sleep(0.5)
    if server is not None:
        server.shutdown()


if __name__ == '__main__':
    main()
