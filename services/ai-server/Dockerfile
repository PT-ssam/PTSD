# PT쌤 AI 워커 이미지. 기본 CMD = 운영 앱(service_app: BE 내부 API /internal/* + /health)
# PoC 화면 서버(web_demo: 화면 + /api/* + 음성 회차)는 같은 이미지에서 CMD 만 바꿔 띄운다:
#   docker run ... ai-server /app/poc-realtime-qna/.venv/bin/python -m src.run_local
# 빌드(이 폴더 = 빌드 컨텍스트, 노드는 x86): docker build --platform linux/amd64 -t ai-server services/ai-server
# 모델 가중치는 이미지에 넣지 않는다(음성 모델은 EFS). 임베딩은 원격 BGE-M3(FILE_EMBEDDING_URL), 음성 회차 STT 는 Deepgram 이라
# 로컬 BGE-M3(sentence-transformers)와 faster-whisper 는 설치하지 않는다(실험할 때만 --extra bge / --extra stt-lab).
FROM python:3.12-slim

# libreoffice-* = DOC·PPT → DOCX·PPTX 변환(파일 worker), libgl1·libglib2.0-0 = docling(opencv) 런타임
RUN apt-get update && apt-get install -y --no-install-recommends libsndfile1 ffmpeg curl \
        libreoffice-writer libreoffice-impress libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.12.19 \
    && useradd --create-home --uid 10001 app

WORKDIR /app/poc-realtime-qna
COPY poc-realtime-qna/pyproject.toml poc-realtime-qna/uv.lock ./
# voice-lab = sherpa-onnx(SenseVoice·VAD)·onnxruntime(Smart Turn),
# file-jobs = celery(파일 worker), parser = pymupdf·hwp·docling 파서(파일 worker). API 와 worker 가 같은 이미지를 쓴다
# torch 는 docling(파서)이 쓴다. 클러스터 일반 노드는 GPU가 없고 Harbor 프로젝트 한도가 10GiB라, CUDA torch(이미지 10.8GB) 대신 CPU torch를 깐다.
# torchvision(docling)도 torch 와 짝이 맞는 CPU 빌드를 같은 인덱스에서 받는다(아래 grep 이 req.txt 에서 둘 다 뺀다).
RUN uv venv .venv --python 3.12 \
    && uv export --frozen --no-dev --extra voice-lab --extra file-jobs --extra parser --no-hashes --no-emit-project \
       | grep -vE '^(torch|triton|nvidia-)' > /tmp/req.txt \
    && TORCH=$(uv export --frozen --no-dev --extra parser --no-hashes --no-emit-project | grep -E '^(torch|torchvision)==' | cut -d' ' -f1) \
    && uv pip install --python .venv/bin/python --index-url https://download.pytorch.org/whl/cpu $TORCH \
    && uv pip install --python .venv/bin/python -r /tmp/req.txt \
    && rm -rf /root/.cache /tmp/req.txt

COPY poc-realtime-qna/src ./src
COPY poc-realtime-qna/contracts ./contracts
COPY poc-realtime-qna/migrations ./migrations
COPY poc-realtime-qna/tools/migrate_sqlite_to_pg.py ./tools/migrate_sqlite_to_pg.py
COPY docs/ai-contracts-v1.json docs/judge-personas-v1.json /app/docs/

ENV PYTHONUNBUFFERED=1 \
    HF_HOME=/models/huggingface \
    PTSSAM_HOST=0.0.0.0 \
    PTSSAM_PORT=8000 \
    PTSSAM_LAB_DB_PATH=/data/ai-lab.sqlite3 \
    PTSSAM_DATA_DIR=/data/files \
    PTSSAM_JOB_DB_PATH=/data/document-jobs.sqlite3

RUN mkdir -p /data /models && chown -R app:app /data /models
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=180s --retries=5 \
    CMD curl -fsS http://127.0.0.1:8000/health >/dev/null || exit 1
CMD ["/app/poc-realtime-qna/.venv/bin/python", "-m", "src.run_service"]
