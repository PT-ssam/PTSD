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

### 파일 파싱·임베딩 워커

`PTSSAM_PROFILE` 기본값은 `legacy`다. `local`, `dev`, `prod`에서는 파일별 작업 API를 사용한다. 파싱 성공 후 BE가 별도 임베딩 작업을 요청한다.

| 요청 | 결과 |
| --- | --- |
| `POST /internal/file-parsing-jobs` | BE의 storageKey에서 원본을 읽고 `file-jobs/v1/parsed/assets/`와 `file-jobs/v1/parsed/doc.json` 저장 |
| `POST /internal/file-embedding-jobs` | `jobId`, `projectId`, `fileId`를 받아 신규 doc.json을 읽고 `file-jobs/v1/embeddings/{jobId}.json` 저장 |
| 각 요청 경로 뒤에 `/{jobId}`를 붙여 GET | 해당 단계의 상태와 결과 키 조회 |

위 경로는 `projects/{projectId}/files/{fileId}/` 기준이다. 임베딩 요청에 `docJsonKey`를 명시하면 신규 doc.json의 전체 키를 사용한다. 기존 결과는 자동 이전하지 않는다.

로컬에서 API·워커가 호스트에서 실행되면 `PTSSAM_S3_ENDPOINT_URL=http://127.0.0.1:8333`, `PTSSAM_S3_BUCKET=ptssam-local-mock`, `PTSSAM_S3_REGION=us-east-1`과 SeaweedFS용 AWS 접근 키를 설정한다. 같은 Compose 네트워크에서는 엔드포인트를 `http://s3:8333`으로 바꾼다.

XLSX는 행을 셀 경계에서 최대 2,000자씩 나눈다. 긴 셀은 각 조각에 좌표를 반복한다. 예산 시트 4행의 B~F열이 한 조각이면 근거는 `{"sheet":"예산","row":4,"cellRange":"B4:F4"}`다. 일반 수식은 식을, 가상 분석 데이터 표는 범위와 입력 셀 참조를 저장한다. 차트와 삽입 이미지는 추출하지 않는다.

통합문서당 ZIP 항목의 압축 해제 크기 합계는 64 MiB, 추출 셀은 10만 개, 텍스트 예산은 8 MiB다. 8 MiB는 최종 제목·문단의 UTF-8 바이트 합계다. 반복된 셀 주소와 구분자를 포함하며 정확히 8 MiB까지 허용한다. 한도를 넘으면 파싱 실패로 처리한다.

**추론 위치**는 `FILE_EMBEDDING_PROVIDER`로 선택한다.

- `local`은 워커에 설치된 BGE-M3를 사용한다. 모델을 미리 받은 환경에서 `PTSSAM_BGE_MODEL_PATH`로 경로를 지정할 수 있다.
- `remote`는 `FILE_EMBEDDING_URL`의 `/v1/embed`를 호출한다. PC 쪽 `PTSSAM_INFERENCE_TOKEN`과 워커 쪽 `FILE_EMBEDDING_TOKEN`에 같은 32자 이상 비밀값을 설정한다. PC에서는 BGE 의존성과 모델을 준비한 뒤 `poc-realtime-qna`에서 `python -m uvicorn src.ai_eval.inference_service:app --host 127.0.0.1 --port 8011`로 실행한다. EKS에서는 PC까지 연결되는 사설망과 HTTPS 프록시 주소가 필요하다.

이 디렉터리에서 `docker build -f Dockerfile.file-jobs -t ptssam-file-worker .`로 원격 임베딩 워커를 만든다. 기본 이미지에는 Docling·LibreOffice가 들어간다. Office 파일 처리가 필요 없는 환경은 `--target remote-core`로 빌드한다. PDF 스캔본 OCR은 별도 검증이 필요하다.

API·Celery 워커·Beat는 같은 `FILE_JOBS_REDIS_URL`을 사용한다. 예: `redis://127.0.0.1:6379/3`. 환경별로 전용 Redis DB를 사용하고 영속 볼륨, AOF, noeviction을 설정한다. 작업 상태와 콜백 결과는 BE의 결과 조회를 위해 유지한다. 기존 파일 프로필의 SQLite 작업은 자동 이전되지 않으므로 전환 전 대기 작업·미전송 콜백을 마무리한다. 기본 legacy 프로필은 기존 SQLite 실행 방식을 유지한다.

`poc-realtime-qna`에서 `uv sync --extra file-jobs`로 설치한 뒤 같은 환경변수로 세 프로세스를 실행한다. 배포 시 같은 파일 워커 이미지를 쓰고 실행 명령만 구분한다.

```sh
python -m src.run_service
celery -A src.file_jobs.worker:app worker -Q ptssam-file-jobs --concurrency=1
celery -A src.file_jobs.worker:app beat --schedule=/tmp/ptssam-file-beat
```

Beat는 환경당 1개, 워커는 필요한 만큼 띄운다. 접수된 작업은 Redis에 남으므로 워커가 내려가도 같은 jobId로 조회할 수 있다. Beat가 전송을 재개하고, 워커가 죽으면 소유권 만료(90초) 후 다른 워커가 이어받는다. 종료 결과와 콜백은 같은 상태 레코드에 저장한다. 네트워크 단절 때 같은 작업이 다시 실행될 수 있어 S3 결과는 조건부 저장한다.

API와 워커에는 `PTSSAM_S3_BUCKET`, `AWS_REGION`, `PTSSAM_BE_BASE_URL`, `DOCUMENT_JOB_DISPATCH_TOKEN`, `DOCUMENT_JOB_CALLBACK_TOKEN`을 설정한다. 임베딩 결과의 파일·페이지·이미지 근거는 벡터와 같은 S3 객체에 저장한다. 임베딩 콜백은 BE 수신 경로를 구현한 뒤 `PTSSAM_EMBEDDING_CALLBACK_ENABLED=true`로 켠다. 프로젝트 단위 `/complete`가 발행하는 요청은 파일 워커 전환 전에 별도 라우팅을 구성한다.

파일별 워커의 파서 실행 제한은 `FILE_PARSING_TIMEOUT_SECONDS`(기본 3600초, 설정 범위 1~86400초)다. Linux 컨테이너 또는 macOS에서 파서를 별도 프로세스 그룹으로 실행한다. Celery 워커 종료 시 감시 프로세스가 남은 파서 그룹을 정리한다. 파서 전체 또는 Office 변환기의 자체 제한이 만료되면 그룹을 종료하고 BE에 `FAILED / DOCUMENT_PARSE_TIMEOUT`을 통지한다. 제한은 파서 실행부터 계산하며 S3 전송·임베딩 시간은 별도다.
