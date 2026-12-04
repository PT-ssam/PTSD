# ai-server — PT쌤 AI 서버

PTSD(Presentation Training Simulation & Debriefing)의 AI 부분입니다. 백엔드(`services/backend-api`)가 내부 API로 부르고, 결과는 콜백으로 돌려줍니다. 사용자 화면과 사용자 API는 frontend·backend-api가 맡습니다.

| 하는 일 | 내용 |
|---|---|
| 자료 분석 | RFP·제안서를 파싱·임베딩하고 요구사항·평가항목과 제안 내용의 대응 관계를 분석 |
| 심사위원·질문 준비 | 분야·직책·성향별 심사위원 초안 생성, 위원별 문서 근거 질문 생성(현장 Q&A 참고 포함) |
| 음성 질의응답 | 질문 음성 합성, 답변 실시간 전사, 턴 종료 판단, 꼬리·끼어들기 질문, 다음 질문 선택 |
| 평가·보고서 | 정확성·논리성·설득력·대응 태도 4지표 × 위원 5명 채점, 평가 이유·개선 피드백·개선 답변 |

## 1. 폴더 구조

```
services/ai-server/
├── Dockerfile                 # 운영 이미지(AI 서버 + 파일 워커 공용, CMD 만 다름)
├── Dockerfile.file-jobs       # 원격 임베딩 전용 최소 파일 워커 이미지
├── docs/                      # API.md(내부 API 명세), 심사위원 페르소나·계약 JSON, LangGraph 흐름도(langgraph/*.mmd)
└── poc-realtime-qna/          # 파이썬 프로젝트(이름은 초기 PoC 저장소에서 옮겨 올 때 그대로 둠)
    ├── src/                   # 서버 코드 (아래 2장)
    ├── tests/                 # pytest 단위·통합 테스트
    ├── contracts/             # BE↔AI 계약 v1.1 스키마·예시, 평가 루브릭 v6
    ├── migrations/postgres/   # AI 저장소를 PostgreSQL 로 쓸 때의 DDL
    ├── tools/                 # SQLite→PostgreSQL 이전, 스키마 생성, 품질 검증 스크립트(tools/verify)
    ├── Dockerfile.inference   # BGE-M3 임베딩 서버 이미지
    ├── VOICE_MODELS.md        # 음성 회차 모델(VAD·턴 판정) 받는 법
    ├── .env.example           # 로컬 단독 실행용 환경변수 예시
    └── pyproject.toml, uv.lock
```

`poc-realtime-qna` 폴더 이름은 그대로 두었습니다. Dockerfile, k8s 매니페스트(`deploy/base/ai-server`), 로컬 풀스택(`tools/mock-server`)이 이 경로를 씁니다. 초기 PoC 코드(실험용 화면 서버·벤치마크·파이프라인 비교 등)는 12/04에 정리해서 지금 `src/`에는 운영에서 쓰는 코드만 남아 있습니다.

## 2. 코드 지도 (`poc-realtime-qna/src`)

### 프로세스(진입점)

| 프로세스 | 실행 | 하는 일 |
|---|---|---|
| AI 서버 | `python -m src.run_service` → `service_app.py` | BE 내부 API(`/internal/*`), 음성 회차 WebSocket, `/health`·`/health/ready` |
| 파일 워커 | `celery -A src.file_jobs.worker:app worker` | 파일 파싱(doc.json)·임베딩을 S3 에 저장하고 BE 에 콜백 |
| 임베딩 서버 | `uvicorn src.ai_eval.inference_service:app` | BGE-M3 1024차원 임베딩(`/v1/embed`). GPU·메모리가 있는 곳에 따로 띄움 |
| (선택) 작업 워커 | `python -m src.run_worker` | 분석 작업을 AI 서버와 다른 프로세스에서 돌릴 때 |

`PTSSAM_PROFILE`이 `local`·`dev`·`prod`면 AI 서버가 아래 라우트를 엽니다. `legacy`(기본값)면 예전 문서 분석 작업만 엽니다.

| 라우트 | 코드 | 내용 |
|---|---|---|
| `POST/GET /internal/file-parsing-jobs`, `/internal/file-embedding-jobs` | `file_jobs/api.py` | 파일별 파싱·임베딩 작업 접수·조회(실행은 파일 워커) |
| `POST/GET /internal/document-jobs` | `ai_eval/be_jobs.py` | 제출 확정 후 프로젝트 분석(요구사항·평가항목·대응 분석, 질문 풀) |
| `POST/GET /internal/initial-persona-draft-jobs` | `ai_eval/be_initial_drafts.py` | 최초 심사위원 5명 초안 |
| `POST/GET /internal/persona-generation-jobs` | `ai_eval/be_jobs.py` | 위원 설정 확정 후 위원별 질문 생성 |
| `WS /internal/ws/sessions` | `ai_eval/session_audio.py`, `session_turns.py` | 음성 질의응답 회차(BE 가 브라우저 WS 를 중계) |
| `POST/GET /internal/evaluation-jobs` | `ai_eval/evaluation_jobs.py` | 회차 종료 후 평가 보고서 |

요청·응답 형식은 [`docs/API.md`](docs/API.md)와 [`poc-realtime-qna/contracts/be_ai_v1_1.json`](poc-realtime-qna/contracts/be_ai_v1_1.json)을 보세요.

### 모듈 묶음 (`src/ai_eval`, `src/file_jobs`)

| 묶음 | 모듈 | 설명 |
|---|---|---|
| BE 연동 | `be_jobs`, `be_initial_drafts`, `evaluation_jobs`, `be_contract`, `be_registry`, `be_chunk_search`, `be_evidence`, `field_data`, `ai_state`, `ai_records`, `prep_progress`, `interfaces` | 내부 API 작업 접수·콜백, 계약 형식 변환·검증, BE id ↔ AI id 매핑, BE 원문 청크 검색, 현장 Q&A 조회, 작업 상태 저장(BE 내부 API 경유) |
| 파일 처리 | `file_jobs/*`(`worker`, `parser`, `embedding`, `semantic_chunks`, `figures`, `tables`, `scan_ocr`, `vision`, `store`), `ptssam_parser/*` | PDF·HWP·HWPX·DOCX·PPTX·XLSX 파싱, 그림·표·스캔 쪽 비전 분석, 시맨틱 청킹, BGE-M3 임베딩 |
| 분석·질문 생성 | `proposals`, `agents`, `agent_prompts`, `agent_loop`, `agent_nodes`, `alignment`, `question_set`, `question_generation`, `prompts`, `documents`, `doc_elements`, `media`, `expected_qa`, `cushions`, `term_dictionary`, `embeddings`, `inference_client` | 문서 요약·RFP↔제안서 대응 분석, 심사위원 구성 에이전트, 위원별 질문 에이전트(도구 호출 한도·시간 제한·실패 시 대체 경로), 질문 세트·우선순위, 질문 쿠션어, 제안별 용어 사전(STT 힌트) |
| 음성 회차 | `rounds`, `round_graphs`, `session_audio`, `session_turns`, `session_policy`, `question_store`, `modes`, `master_director`, `decision_workflow`, `deepgram_stt`, `namo_turn`, `mic_calibration`, `turn_audio`, `question_audio`, `../voice_casting`, `../elevenlabs_tts`, `../smart_turn_worker` | 회차 상태·답변 기록·비동기 판정·꼬리질문·다음 질문 선택(LangGraph), WS 오디오(VAD·턴 판정·STT·TTS), 우호도별 음성 연출, 위원 목소리 배정 |
| 평가·보고서 | `round_reports`, `round_prompts`, `round_aggregates`, `rfp_score`, `../evaluation` | 4지표 × 5위원 채점(루브릭 v6), 정확성 N/A 규칙·무관 답변 가드, 회차 보고서·누적 집계 |
| 저장소·공통 | `dbconn`, `lab_store`, `lab_auth`, `account`, `doc_store`, `pg_doc_store`, `pg_vector_store`, `local_vector_store`, `mariadb_vector_store`, `jobs`, `object_storage`, `ai_log`, `flow_trace`, `tracing`, `bedrock_gateway`, `contracts`, `../log_setup`, `../service_profile` | SQLite(기본)·PostgreSQL 저장소, 벡터 저장소, 작업 큐, S3, AI 호출 로그·흐름 추적(stdout → Loki), LangSmith 추적, LLM 게이트웨이 |

`rounds.py`·`proposals.py` 안에는 예전 PoC 화면용 REST 라우터(`/api/rounds`, `/api/proposals`)가 남아 있습니다. 운영 앱은 이 라우터를 열지 않고, 같은 파일의 회차·분석 함수만 BE 연동 경로(`session_turns`, `be_jobs`)에서 씁니다. 테스트가 이 라우터로 회차 엔진을 시험하므로 남겨 두었습니다.

## 3. 실행

필요한 것: Python 3.12, [uv](https://docs.astral.sh/uv/), Docker(Redis·전체 스택용), ffmpeg(음성 디코딩). 아래 명령은 모두 `services/ai-server/poc-realtime-qna`에서 실행합니다.

### 3-1. 테스트 (API 키·외부 서비스 필요 없음)

```bash
cd services/ai-server/poc-realtime-qna
uv sync --extra file-jobs --extra voice-lab --extra parser   # 운영 이미지와 같은 의존성 + dev(pytest, moto)
uv run --no-sync python -m pytest -q
```

- LLM·S3·BE·Redis 는 테스트 안에서 가짜 객체(moto S3, 가짜 게이트웨이·콜백)로 바꿉니다. 비용이 들지 않습니다.
- `--extra parser`(docling·torch, 수 GB)를 빼면 PDF 파서가 필요한 테스트 1건(`test_file_vision.py::TaggedPdfTests`)이 실패하고 나머지는 통과합니다.
- PostgreSQL 테스트는 `PTSSAM_TEST_PG_DSN`이 없으면 건너뜁니다. faster-whisper 테스트는 `--extra stt-lab`이 없으면 건너뜁니다.
- 12/04 기준 결과: `1050 passed, 139 skipped` (macOS arm64, Python 3.12, 위 extra 전부 설치).
- 품질 검증 스크립트 테스트: `uv run --no-sync python -m pytest -q tools/verify/tests` (25 passed).

### 3-2. AI 서버 단독 실행

BE 없이 AI 서버와 파일 워커만 띄워 기동·헬스체크를 확인합니다. 실제 분석·질문 생성·음성 회차는 BE 가 작업을 보내야 하므로 3-3의 전체 스택에서 확인하세요.

```bash
cd services/ai-server/poc-realtime-qna
docker run -d --name ptssam-redis -p 6379:6379 redis:7-alpine      # 파일 작업 큐
cp .env.example .env                                                 # 값 채우기(키는 비워도 기동은 됨)
set -a; source .env; set +a
mkdir -p /tmp/ptssam/file-job-scratch

uv run --no-sync python -m src.run_service                           # 터미널 1: AI 서버 (http://127.0.0.1:8000)
uv run --no-sync celery -A src.file_jobs.worker:app worker -B -Q ptssam-file-jobs --concurrency=1 \
    --schedule=/tmp/ptssam/file-beat --loglevel=INFO                 # 터미널 2: 파일 워커(+Beat)

curl http://127.0.0.1:8000/health          # {"status":"ok"}
curl http://127.0.0.1:8000/health/ready    # 설정이 다 들어오면 {"status":"ready", ...}, 빠진 항목은 checks 에 false
```

- `/health/ready`는 내부 토큰, S3 버킷, BE 주소, 콜백 토큰, 임베딩 설정(`FILE_EMBEDDING_URL`·`FILE_EMBEDDING_TOKEN`), Redis 연결을 봅니다. 값은 보여 주지 않고 있음/없음만 보여 줍니다.
- 음성 회차를 쓰려면 [`VOICE_MODELS.md`](poc-realtime-qna/VOICE_MODELS.md)의 VAD·턴 판정 모델이 있어야 합니다.

### 3-3. 전체 스택 (FE + BE + AI + PostgreSQL + Redis + S3)

로컬에서 서비스 전체를 띄우는 방법은 [`tools/mock-server/README.md`](../../tools/mock-server/README.md)에 있습니다.

```bash
cd tools/mock-server
./up.sh        # 처음 실행 때 OPENAI_API_KEY(필수)·DEEPGRAM_API_KEY·ELEVENLABS_API_KEY 를 묻고 .env 를 만든다
./down.sh      # 종료
```

`up.sh`는 이 폴더의 `Dockerfile`로 AI 이미지를 만들고 `src/`를 컨테이너에 마운트합니다. AI 서버(`ai-api`, 기본 포트 5001)와 파일 워커(`file-worker`)가 따로 뜹니다. 화면은 http://localhost:5173 입니다.

### 3-4. Docker 이미지

```bash
docker build --platform linux/amd64 -t ptssam-ai-server services/ai-server                     # AI 서버 + 파일 워커
docker build -f services/ai-server/poc-realtime-qna/Dockerfile.inference -t ptssam-embed services/ai-server/poc-realtime-qna   # 임베딩 서버
```

```bash
# 이미지 실행 예시(.env 는 3-2에서 만든 것). local·dev·prod 프로필은 필수 설정이 빠지면 기동하지 않고 빠진 항목을 로그에 남긴다
docker run --rm -p 8000:8000 --env-file services/ai-server/poc-realtime-qna/.env \
  -e PTSSAM_HOST=0.0.0.0 -e PTSSAM_VOICE_MODELS_DIR=/models/voice -v ai-data:/data ptssam-ai-server
curl http://127.0.0.1:8000/health
```

모델 가중치는 이미지에 넣지 않습니다. 음성 모델은 볼륨(클러스터는 EFS)으로 붙이고, 임베딩은 원격 임베딩 서버를 부릅니다.

## 4. 배포

`main`에 `services/ai-server/**` 변경이 병합되면 `.github/workflows/deploy-ai-server.yaml`이 이미지를 빌드해 ECR 에 올리고 EKS 에 적용합니다. 매니페스트는 `deploy/base/ai-server`(AI 서버·파일 워커), 환경별 설정은 `deploy/overlays/dev/ai-server/ai-server.env`입니다. 비밀값(API 키·토큰)은 쿠버네티스 Secret 으로 넣고 저장소에는 두지 않습니다.

## 5. 주요 환경변수

전체 목록과 예시 값은 [`poc-realtime-qna/.env.example`](poc-realtime-qna/.env.example)에 있습니다.

| 변수 | 의미 |
|---|---|
| `PTSSAM_PROFILE` | `legacy`(기본) · `local` · `dev` · `prod` |
| `OPENAI_API_KEY`, `PTSSAM_AI_PROVIDER` | 질문 생성·판정·평가 LLM |
| `DEEPGRAM_API_KEY`, `PTSSAM_SESSION_STT` | 음성 답변 실시간 전사(Deepgram Nova-3, 대체 SenseVoice) |
| `ELEVENLABS_API_KEY`, `PTSSAM_TTS_PROVIDER`, `ELEVENLABS_MODEL` | 위원 질문 음성(없거나 실패하면 OpenAI TTS) |
| `PTSSAM_BE_BASE_URL`, `DOCUMENT_JOB_DISPATCH_TOKEN`, `DOCUMENT_JOB_CALLBACK_TOKEN` | BE 주소, BE→AI·AI→BE 인증 토큰 |
| `FILE_JOBS_REDIS_URL`, `PTSSAM_S3_BUCKET`, `PTSSAM_S3_ENDPOINT_URL` | 파일 작업 큐, 원본·산출물 저장소 |
| `FILE_EMBEDDING_PROVIDER`, `FILE_EMBEDDING_URL`, `FILE_EMBEDDING_TOKEN` | 임베딩 위치(`remote`/`local`) |
| `PTSSAM_VOICE_MODELS_DIR` | VAD·턴 판정 모델 폴더 |
| `PTSSAM_FIELD_DATA`, `PTSSAM_FIELD_MIN_SIMILARITY` | 현장 Q&A 반영 끄기·유사도 하한(기본 0.6) |
| `PTSSAM_LOG_SINK` | AI 호출 로그·흐름 추적을 `stdout`(Loki) · `sqlite` · `off` |

## 6. 파일 파싱·임베딩 워커 상세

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
