# ai-server (PT쌤 AI 워커) — BE 연동 내부 API + PoC 서버

박준형 개인 저장소(`ai-presentation-qna-coach`의 `poc-realtime-qna`)에 있는 AI 서버를 AWS 환경에서 따로 시험해 보려고 옮겨 둔 브랜치입니다.
`services/backend-api` 등 다른 서비스와 배포 설정(`deploy/`, `.github/`)은 건드리지 않았습니다.

- 원본: `ai-presentation-qna-coach` 브랜치 `feat/v11-ui-async-judging` 388dcd2 (11.18 시안 반영)
- 구성: FastAPI + LangGraph, BGE-M3 임베딩, faster-whisper 최종 STT, MariaDB/SQLite, Redis
- 폴더 구조는 원본과 같게 유지합니다(코드가 `../docs/*.json` 을 상대경로로 찾음).
  - `poc-realtime-qna/` 서버 코드 · 테스트 · `pyproject.toml` · `uv.lock`
  - `docs/` 서버가 읽는 계약 · 심사위원 페르소나 JSON
  - `Dockerfile` 이 폴더를 빌드 컨텍스트로 쓰는 이미지(`_build-image.yaml` 규칙과 같음)

## 두 가지 앱

| 앱 | 진입점 | 용도 | 라우트 |
|---|---|---|---|
| **운영 앱** (이미지 기본 CMD) | `src/service_app.py` · `python -m src.run_service` | BE 가 부르는 내부 AI 워커 | `/health`, `/health/ready`, `/internal/*` |
| PoC 앱 | `src/web_demo.py` · `python -m src.run_local` | 로컬 시연 · 실험(화면, 로그인, `/api/lab/*`, STT 벤치마크, `/api/proposals` 직접 업로드, 실시간 회차) | `/`, `/ai-lab`, `/api/*` |

운영 앱의 API · S3 구조 · doc.json 스키마 · 환경변수 · IAM 권한 · 열린 질문은 **[`docs/API.md`](docs/API.md)** 에 정리했습니다.
첫 연동 기능은 문서 분석 작업(`POST /internal/document-jobs`)입니다. 코드: `src/ai_eval/document_jobs.py`(작업 · 콜백 · 라우터),
`src/ai_eval/doc_elements.py`(doc.json 요소 · elementId · 이미지 추출), `src/ai_eval/object_storage.py`(S3).
실시간 회차 라우트는 BE↔AI 프로토콜 합의 전이라 운영 앱에 넣지 않았습니다(로직은 `rounds.py` 에 그대로 있음).

## 빌드 · 실행

```bash
docker build --platform linux/amd64 -t ai-server services/ai-server

# 운영 앱(기본): 설정은 환경변수(쿠버네티스 Secret/ConfigMap)로 넣는다. AWS 자격증명은 IAM 역할(IRSA 등)을 쓴다.
docker run -p 8000:8000 -v ai-data:/data -v hf-cache:/models/huggingface \
  -e PTSSAM_INTERNAL_TOKEN -e PTSSAM_S3_BUCKET -e PTSSAM_S3_REGION -e PTSSAM_BE_BASE_URL ai-server
# 확인: curl http://localhost:8000/health , curl http://localhost:8000/health/ready

# PoC 앱: 같은 이미지에서 CMD 만 바꾼다
docker run --env-file poc-realtime-qna/.env -p 8000:8000 -v ai-data:/data -v hf-cache:/models/huggingface \
  ai-server /app/poc-realtime-qna/.venv/bin/python -m src.run_local
# 확인: http://localhost:8000/ai-lab , API 는 /api/* (또는 /ptssam-api/*)
```

## 테스트

```bash
cd services/ai-server/poc-realtime-qna
uv sync                      # dev 그룹(moto, pytest) 포함
uv run --no-sync python -m pytest -q
uv run --no-sync python -m pytest -q tests/test_document_jobs.py   # 문서 분석 작업만(moto S3 · 가짜 콜백 · 가짜 임베딩)
```

- `boto3` 는 일반 의존성, `moto[s3]` · `pytest` 는 dev 그룹이라 이미지(`--no-dev`)에는 들어가지 않습니다.

- 운영 앱 환경변수는 `docs/API.md` 7장, PoC 앱 환경변수는 `poc-realtime-qna/.env.example` 을 참고하세요. `.env` 는 커밋하지 않습니다.
- 모델 가중치(BGE-M3 약 5.7GB, whisper 약 1.6GB)는 이미지에 없습니다. 처음 실행 때 `HF_HOME` 볼륨으로 내려받습니다.
- 음성 회차용 모델(sensevoice, zipformer, smart-turn)은 `poc-realtime-qna/models/voice` 에 둡니다. `VOICE_MODELS.md` 참고.
- 메모리: CPU 추론 기준 약 3~7Gi.
- 이 브랜치에 push 해도 CI는 돌지 않습니다(`build-backend-api.yaml` 은 master 의 backend-api 변경에만 반응).
