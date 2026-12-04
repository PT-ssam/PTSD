# PT쌤 AI 워커 내부 API (BE 연동용) v1

BE 가 호출하는 AI 서버의 내부 API 문서입니다. 운영 앱은 `src/service_app.py` 이고, 이미지 기본 CMD(`python -m src.run_service`)로 뜹니다.
FE 는 AI 서버를 직접 부르지 않습니다. 모든 호출은 BE → AI(`/internal/*`), 결과 알림은 AI → BE(콜백)입니다.

- 1차 연동 범위: **문서 분석 작업**(파싱 · 이미지 추출 · doc.json 업로드 · 임베딩)
- 문서 분석 성공 ≠ 프로젝트 READY. READY 는 초기 페르소나 5명과 질문 풀이 BE 에 저장된 뒤의 상태입니다(2차 작업, [다음 단계 라우트](#다음-단계-라우트-설계안-미구현) 참고).

### 운영 프로필의 제출 및 재실행 정책

새 프로젝트 예약 시 BE는 RFP 1~5개, 제안서 1~5개, 추가 자료 0~5개, 예상 Q&A 0~1개를 받습니다. `local`, `dev`, `prod`의 AI 내부 문서 작업은 과거 예약의 재실행을 위해 RFP와 추가 자료에 개수 상한을 적용하지 않습니다. 제안서는 1~5개이며 예상 Q&A는 선택 사항으로 최대 1개입니다. 초기 위원 초안 분석은 제출 파일별로 색인을 생성하고 원본 BE fileId를 근거에 연결합니다.

아래 문서 작업 표는 `legacy` 프로필의 `document_jobs.py` 계약입니다.

## 1. 엔드포인트 요약

| 메서드 | 경로 | 인증 | 설명 |
|---|---|---|---|
| GET | `/health` | 없음 | 살아 있는지(liveness). 항상 `{"status":"ok"}` |
| GET | `/health/ready` | 없음 | 토큰 · 버킷 · 작업 DB 설정 확인(readiness). 준비 안 되면 503 |
| POST | `/internal/document-jobs` | 토큰 | 문서 분석 작업 접수. 새 작업 202, 같은 요청 재전송 200, jobId 충돌 409 |
| GET | `/internal/document-jobs/{jobId}` | 토큰 | 작업 상태 조회(BE 폴링용). 콜백 본문 + `callback` 필드 |
| GET | `/internal/document-jobs/{jobId}/chunks` | 토큰 | 이 작업이 만든 검색 청크 메타데이터(fileId · elementId · 글자 위치). 벡터 값은 없음 |
| GET | `/internal/projects/{projectId}/files/{fileId}/elements/{elementId}` | 토큰 | 인용 원문 다시 열기: doc.json 에서 요소 하나 |

예전 PoC 화면 서버(화면 · 로그인 · `/api/lab/*` · STT 벤치마크)는 12/04 코드 정리 때 삭제했습니다. 화면과 사용자 API 는 frontend · backend-api 가 맡고,
AI 서버는 `/internal/*`(BE 전용)과 헬스체크만 엽니다. 전체 라우트와 실행 방법은 [`../README.md`](../README.md)를 보세요.

## 2. 인증

- 모든 `/internal/*` 요청에 헤더 `X-Internal-Token: <PTSSAM_INTERNAL_TOKEN 값>` 을 넣습니다.
- 없거나 다르면 `401 UNAUTHORIZED`. AI 서버에 토큰이 설정되지 않았으면 `503 INTERNAL_TOKEN_NOT_CONFIGURED`(열린 채로 동작하지 않음).
- AI → BE 콜백에도 같은 헤더를 붙입니다. 값은 `PTSSAM_BE_CALLBACK_TOKEN`, 없으면 `PTSSAM_INTERNAL_TOKEN`.
- 토큰은 쿠버네티스 Secret 등으로 넣고, 저장소 · 이미지 · 로그에 남기지 않습니다. 32자 이상 무작위 값을 권장합니다.

## 3. 문서 분석 작업

### 3.1 파일 종류(fileType)

| fileType | 의미 | 개수 |
|---|---|---|
| `RFP` | 제안요청서 | 1개 이상 |
| `PROPOSAL` | 제안서 | 정확히 1개 |
| `EXPECTED_QA` | 예상 Q&A | 0~1개 |
| `ADDITIONAL` | 추가 자료(회사 소개서, 발표 자료 등) | 0개 이상 |

- 같은 종류 여러 개는 `fileId` 로 구분합니다. 한 작업 안에서 `fileId` 는 중복되면 안 됩니다. 한 작업 최대 50개.
- 지원 확장자(`storageKey` 끝부분으로 판단): `.pdf .docx .txt .md .xlsx .pptx .hwpx`
- **`.hwp`(구 한글 바이너리)는 아직 못 읽습니다.** 접수 단계에서 422 로 거절합니다. HWPX · PDF 로 변환해서 올려야 합니다.
- 스캔 PDF(글자 없는 이미지)는 OCR 이 없어서 `PARSE_FAILED` 가 됩니다.
- `jobId` · `projectId` · `fileId` 형식: `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` (S3 경로와 벡터 namespace 에 그대로 들어가서 좁게 제한). UUID · 숫자 모두 가능.

### 3.2 `POST /internal/document-jobs`

BE 는 S3 업로드 `/complete` 이후에 호출합니다.

```json
{
  "jobId": "job-20261118-0001",
  "projectId": "42",
  "files": [
    {"fileId": "101", "fileType": "RFP",        "storageKey": "projects/42/files/101/source.pdf"},
    {"fileId": "102", "fileType": "RFP",        "storageKey": "projects/42/files/102/source.hwpx"},
    {"fileId": "103", "fileType": "PROPOSAL",   "storageKey": "projects/42/files/103/source.docx", "originalName": "제안서_최종.docx"},
    {"fileId": "104", "fileType": "ADDITIONAL", "storageKey": "projects/42/files/104/source.pptx"}
  ]
}
```

- `originalName` 은 선택이며 오류 메시지에만 씁니다. 그 밖의 필드를 넣으면 422 입니다(`extra=forbid`).
- `storageKey` 는 받은 그대로 읽습니다. 결과는 키와 상관없이 항상 `projects/{projectId}/files/{fileId}/parsed/` 아래에 씁니다.

**응답**

| 상황 | 코드 | 본문 |
|---|---|---|
| 새 작업 접수 | `202` | `{"jobId": "...", "projectId": "42", "status": "QUEUED", "duplicate": false, "statusUrl": "/internal/document-jobs/job-..."}` |
| 같은 jobId · 같은 내용 재전송 | `200` | 현재 작업 상태(3.3 과 같은 모양) + `"duplicate": true`. **다시 실행하지 않음** |
| 같은 jobId · 다른 내용 | `409` | `{"error": {"code": "JOB_ID_CONFLICT", ...}}` |
| 개수 · 중복 · 확장자 규칙 위반 | `422` | `{"error": {"code": "INVALID_FILE_SET", "message": "...", "details": ["제안서(PROPOSAL) 파일은 최대 1개입니다(받은 개수 2).", ...]}}` |
| JSON 형식 오류(없는 fileType 등) | `422` | `{"error": {"code": "INVALID_REQUEST", "message": "...", "details": [{"loc": [...], "msg": "..."}]}}` |
| 토큰 없음/틀림 | `401` | `{"error": {"code": "UNAUTHORIZED", ...}}` |

같은 내용인지는 요청 JSON 전체(정렬된 키)의 SHA-256 으로 판단합니다. **실패한 작업을 다시 돌리려면 새 jobId 로 요청**합니다(같은 jobId 는 영구히 한 번만 실행).

### 3.3 `GET /internal/document-jobs/{jobId}`

```json
{
  "jobId": "job-20261118-0001",
  "projectId": "42",
  "status": "SUCCEEDED",
  "error": null,
  "files": [
    {
      "fileId": "103",
      "fileType": "PROPOSAL",
      "status": "SUCCEEDED",
      "docJsonKey": "projects/42/files/103/parsed/doc.json",
      "assetPrefix": "projects/42/files/103/parsed/assets/",
      "assetCount": 3,
      "elementCount": 214,
      "chunkCount": 230,
      "pageCount": null,
      "warnings": [],
      "error": null,
      "elapsedSec": 4.12
    }
  ],
  "embedding": {"model": "BAAI/bge-m3", "dimensions": 1024, "chunkCount": 512, "vectorBackend": "mariadb"},
  "createdAt": "2026-11-18T05:00:00.000Z",
  "startedAt": "2026-11-18T05:00:00.120Z",
  "finishedAt": "2026-11-18T05:00:41.900Z",
  "callback": {"status": "SENT", "attempts": 1, "lastError": null}
}
```

없는 jobId 는 `404 JOB_NOT_FOUND`. 처리 전 파일은 `{"fileId", "fileType", "status": "PENDING"}` 만 나옵니다.

### 3.4 상태 값

**작업 `status`**

| 값 | 의미 |
|---|---|
| `QUEUED` | 접수됨, 워커 대기 |
| `RUNNING` | 처리 중 |
| `SUCCEEDED` | 모든 파일의 doc.json · 이미지 · 벡터 저장 완료 |
| `FAILED` | 실패. `error.code` · `error.retryable` 확인 |

**파일 `status`**: `PENDING`(아직) · `SUCCEEDED` · `FAILED`(이 파일 때문에 실패) · `SKIPPED`(앞 파일이 실패해서 처리 안 함).
파일은 요청 순서대로 처리하고, 하나라도 실패하면 거기서 멈추고 작업 전체가 `FAILED` 입니다. 앞서 성공한 파일의 doc.json 은 S3 에 남아 있습니다.

**`error.code`**

| 코드 | retryable | 의미 |
|---|---|---|
| `SOURCE_NOT_FOUND` | false | storageKey 의 S3 객체가 없음 |
| `SOURCE_ACCESS_DENIED` | true | S3 읽기 권한 없음(IAM 확인 후 재요청) |
| `SOURCE_TOO_LARGE` | false | 파일 400MiB 초과 |
| `UNSUPPORTED_FILE_TYPE` | false | 읽을 수 없는 형식 |
| `PARSE_FAILED` | false | 손상 · 암호 · 글자 없음(스캔본) 등 |
| `STORAGE_WRITE_FAILED` | true | parsed/ 쓰기 실패 |
| `STORAGE_NOT_CONFIGURED` | true | `PTSSAM_S3_BUCKET` 미설정 |
| `EMBEDDING_FAILED` | true | 임베딩 모델 · 추론 서버 오류 |
| `VECTOR_STORE_FAILED` | true | 벡터 DB 저장 실패 |
| `INTERRUPTED` | true | AI 서버 재시작으로 중단 |
| `INTERNAL_ERROR` | true | 그 밖의 예외 |

retryable=true 는 "같은 파일로 새 jobId 를 보내면 성공할 수 있음"이라는 뜻입니다. 자동 재시도는 BE 정책으로 정해 주세요.

**`callback.status`**: `PENDING`(보내는 중) · `SENT` · `FAILED`(재시도 끝, 폴링으로 확인 필요) · `SKIPPED`(`PTSSAM_BE_BASE_URL` 미설정, 로컬 개발용).

### 3.5 완료 콜백 (AI → BE)

작업이 끝나면(성공 · 실패 모두) 한 번 보냅니다.

```
POST {PTSSAM_BE_BASE_URL}/api/internal/document-jobs/{jobId}/result
X-Internal-Token: <토큰>
Content-Type: application/json
```

본문은 3.3 의 GET 응답에서 `callback` 필드만 뺀 것입니다. 파일 본문 · doc.json 내용 · 벡터는 넣지 않고 S3 키와 개수만 넣습니다. 실패 예:

```json
{
  "jobId": "job-20261118-0002",
  "projectId": "42",
  "status": "FAILED",
  "error": {"code": "SOURCE_NOT_FOUND", "message": "제안서_최종.docx: S3 원본(projects/42/files/103/source.docx)을 찾을 수 없습니다.", "retryable": false},
  "files": [
    {"fileId": "101", "fileType": "RFP", "status": "SUCCEEDED", "docJsonKey": "projects/42/files/101/parsed/doc.json", "...": "..."},
    {"fileId": "103", "fileType": "PROPOSAL", "status": "FAILED", "error": {"code": "SOURCE_NOT_FOUND", "message": "..."}},
    {"fileId": "104", "fileType": "ADDITIONAL", "status": "SKIPPED", "error": null}
  ],
  "embedding": {"model": "BAAI/bge-m3", "dimensions": 1024, "chunkCount": 18, "vectorBackend": "mariadb"},
  "createdAt": "...", "startedAt": "...", "finishedAt": "..."
}
```

- BE 응답 2xx → 성공. **BE 는 같은 jobId 콜백을 두 번 받아도 되게 멱등 처리**해 주세요(재시작 직후 재전송 가능).
- 5xx · 408 · 409 · 429 · 네트워크 오류 → 지수 백오프(기본 2s, 4s, 8s … 최대 60s, ±20% 지터)로 재시도, 기본 최대 6회.
- 그 밖의 4xx → 재시도하지 않고 `FAILED`.
- 콜백은 분석 워커와 다른 스레드에서 보내므로, BE 가 죽어 있어도 다음 분석 작업은 계속 돕니다. 콜백을 끝내 못 보내도 `GET` 폴링으로 결과를 알 수 있습니다.

### 3.6 재시작 처리

작업은 프로세스 안 백그라운드 스레드(`PTSSAM_DOCUMENT_JOB_WORKERS`, 기본 1개)에서 돌고 상태는 SQLite(`PTSSAM_JOB_DB_PATH`)에 남습니다. 기동 시:

- `RUNNING` 이던 작업 → `FAILED` + `INTERRUPTED`(retryable) + 실패 콜백 전송
- `QUEUED` 이던 작업(한 번도 시작 안 함) → 다시 큐에 넣어 실행
- 끝났지만 콜백을 못 보낸 작업(`callback.status = PENDING`) → 콜백 재전송

작업 DB 는 `/data` 볼륨에 둬야 재시작 후에도 멱등성이 유지됩니다. 파드를 여러 개 띄우면 jobId 중복 방지가 파드 단위가 되므로, 지금은 **레플리카 1개**를 전제로 합니다.

## 4. S3 구조

```
s3://{PTSSAM_S3_BUCKET}/projects/{projectId}/files/{fileId}/
├── source.{ext}              BE 가 올림. AI 는 요청의 storageKey 로 읽기만 함
└── parsed/
    ├── assets/<이름>.<ext>   AI 가 올림. 추출 이미지(없으면 폴더도 없음)
    └── doc.json              AI 가 올림. 파일별로 맨 마지막에 업로드
```

- runId 없이 고정 경로입니다. 같은 fileId 를 다시 분석하면 같은 키를 덮어씁니다(이전 assets 중 새 결과에 없는 것은 지우지 않음).
- 파일 하나 처리 순서: 원본 읽기 → 파싱 → **이미지 업로드 → 임베딩 · 벡터 저장 → doc.json 업로드**. 따라서 **doc.json 이 있으면 그 파일의 이미지와 벡터가 모두 준비된 것**입니다.
- BE 는 parsed/ 아래를 다시 올리지 않습니다. 화면에 보여 줄 때는 BE 가 presigned URL 을 만들어 주면 됩니다.
- 같은 fileId 를 쓰는 작업 두 개가 동시에 돌면 결과가 섞일 수 있습니다. 워커 1개(기본)에서는 순서대로 처리됩니다.

## 5. doc.json 스키마 (`doc-json/v1`)

```json
{
  "schemaVersion": "doc-json/v1",
  "parserVersion": "doc-elements-v1",
  "projectId": "42",
  "fileId": "103",
  "fileType": "PROPOSAL",
  "source": {"storageKey": "projects/42/files/103/source.docx", "extension": "docx", "sha256": "…", "sizeBytes": 183422},
  "pageCount": null,
  "elementCount": 5,
  "elements": [
    {"elementId": "paragraph:1", "type": "heading",   "order": 1, "text": "1. 사업 개요", "section": "1. 사업 개요", "page": null},
    {"elementId": "paragraph:2", "type": "paragraph", "order": 2, "text": "본 제안은 …", "section": "1. 사업 개요", "page": null},
    {"elementId": "table:1",     "type": "table",     "order": 3, "text": "항목 | 배점\n기술성 | 40",
     "rows": [["항목", "배점"], ["기술성", "40"]], "section": "1. 사업 개요", "page": null},
    {"elementId": "image:1",     "type": "image",     "order": 4, "text": "", "asset": "assets/image1.png", "section": "1. 사업 개요", "page": null},
    {"elementId": "paragraph:9", "type": "paragraph", "order": 5, "text": "그림 1. 시스템 구성도", "section": "1. 사업 개요", "page": null}
  ],
  "assets": [
    {"path": "assets/image1.png", "contentType": "image/png", "bytes": 1024, "sha256": "…"}
  ],
  "warnings": []
}
```

**요소 `type`**: `heading` · `paragraph` · `table` · `image` · `page`(PDF 한 쪽 전체 글자) · `slide`(PPTX 슬라이드 글자) · `sheet`(XLSX 시트, 행을 ` | ` 로 이은 글자).

**자산 경로**: `asset` · `assets[].path` 는 항상 doc.json 기준 **상대경로**(`assets/…`)입니다. S3 절대 키 = `projects/{projectId}/files/{fileId}/parsed/` + 상대경로.

**elementId 규칙** — 같은 원본 + 같은 `parserVersion` 이면 항상 같은 값입니다. 원본 구조 안의 순번이라 빈 문단이 빠져도 번호가 바뀌지 않습니다(그래서 `paragraph:3` 처럼 중간 번호가 비어 있을 수 있음).

| 형식 | 텍스트 요소 | 표 | 이미지 |
|---|---|---|---|
| DOCX | `paragraph:N` (표 안 문단 포함 문서 전체 N번째 `w:p`) | `table:T` | `image:K` (문서 순서) |
| PDF | `page:N` | — | `page:N:image:K` |
| PPTX | `slide:N` | — | `slide:N:image:K` |
| XLSX | `sheet:N` | (시트 자체) | — |
| TXT · MD | `paragraph:N` (빈 줄로 나눈 N번째 블록, MD `#` 로 시작하면 heading) | — | — |
| HWPX | `section:S:paragraph:N` | — | `image:K` (BinData 그림을 문서 끝에 붙임, 본문 위치 미해석) |

- elementId 는 **파일 안에서만** 유일합니다. 전역 식별은 `(fileId, elementId)` 쌍으로 합니다.
- 텍스트 요소 elementId 는 기존 근거 인용의 locator 와 같은 값이라, 이미 만든 질문 · 보고서의 근거와 그대로 이어집니다.
- `parserVersion` 이 바뀌면 elementId 가 달라질 수 있습니다. 그때는 재분석이 필요합니다.
- 알려진 한계: DOCX 머리글/바닥글 · 각주, PDF 표 구조, HWPX 표 구조, OCR 은 아직 없습니다.

## 6. 검색 청크 · 임베딩

- 분석 작업 안에서 바로 임베딩합니다(BE 가 나중에 `/v1/embed` 를 부르는 단계 없음). 모델은 BGE-M3(1024차원, L2 정규화). `PTSSAM_INFERENCE_URL` 이 있으면 내부 추론 서버를 씁니다.
- 청크 = 요소 글자를 2000자 단위로 자른 것. 짧은 요소는 요소 하나 = 청크 하나. 이미지 요소는 글자가 없어 청크가 없습니다.
- 청크 식별자: `chunkId = "{fileId}:{elementId}#{chunkIndex}"`. `charStart`/`charEnd` 는 요소 `text` 안의 위치(하이라이트용).
- 저장 위치(임시, [열린 질문](#9-열린-질문-be-와-합의-필요) 참고): AI 쪽 기존 벡터 저장소(`PTSSAM_VECTOR_BACKEND` = `mariadb` | `sqlite`).
  namespace `doc:{projectId}:file:{fileId}`, vector_id `{elementId}#{chunkIndex}`, 메타데이터
  `{file_id, source_type, locator, quote, project_id, element_id, chunk_index, char_start, char_end, job_id}`.
- `GET /internal/document-jobs/{jobId}/chunks`:

```json
{
  "jobId": "job-20261118-0001", "projectId": "42", "status": "SUCCEEDED",
  "embedding": {"model": "BAAI/bge-m3", "dimensions": 1024, "chunkCount": 2, "vectorBackend": "mariadb"},
  "chunks": [
    {"chunkId": "103:table:1#0", "fileId": "103", "fileType": "PROPOSAL", "elementId": "table:1", "chunkIndex": 0,
     "charStart": 0, "charEnd": 17, "namespace": "doc:42:file:103", "vectorId": "table:1#0", "textPreview": "항목 | 배점\n기술성 | 40"}
  ]
}
```

- `GET /internal/projects/{projectId}/files/{fileId}/elements/{elementId}` → `{"projectId", "fileId", "fileType", "parserVersion", "element": {...}, "assetKey": "projects/…/parsed/assets/image1.png" | null}`.
  근거로 인용된 표 · 문장을 화면에서 다시 열 때 씁니다(BE 가 doc.json 을 직접 읽어도 됩니다). 없으면 `404 DOC_NOT_FOUND` / `ELEMENT_NOT_FOUND`.

## 7. 환경변수

| 이름 | 필수 | 기본값 | 설명 |
|---|---|---|---|
| `PTSSAM_INTERNAL_TOKEN` | 예 | — | `/internal/*` 공유 토큰(`X-Internal-Token`). 없으면 503 |
| `PTSSAM_S3_BUCKET` | 예 | — | 원본 · 결과 버킷 |
| `PTSSAM_S3_REGION` | 아니요 | `AWS_REGION` → `AWS_DEFAULT_REGION` | 버킷 리전(예: `ap-northeast-2`) |
| `PTSSAM_S3_ENDPOINT_URL` | 아니요 | — | MinIO · LocalStack 등 S3 호환 서버(로컬 개발용) |
| `PTSSAM_BE_BASE_URL` | 예(운영) | — | 콜백 대상. 예: `http://backend-api.ptsd.svc.cluster.local:8080`. 없으면 콜백 `SKIPPED` |
| `PTSSAM_BE_CALLBACK_TOKEN` | 아니요 | `PTSSAM_INTERNAL_TOKEN` | 콜백 `X-Internal-Token` 값을 따로 쓸 때 |
| `PTSSAM_CALLBACK_MAX_ATTEMPTS` | 아니요 | `6` | 콜백 최대 시도 횟수 |
| `PTSSAM_CALLBACK_BACKOFF_SEC` | 아니요 | `2` | 첫 재시도 대기(이후 2배, 최대 60초) |
| `PTSSAM_CALLBACK_TIMEOUT_SEC` | 아니요 | `10` | 콜백 요청 하나의 타임아웃 |
| `PTSSAM_JOB_DB_PATH` | 아니요 | 이미지: `/data/document-jobs.sqlite3` | 작업 상태 SQLite(볼륨에 둘 것) |
| `PTSSAM_DOCUMENT_JOB_WORKERS` | 아니요 | `1` | 동시에 도는 분석 작업 수 |
| `PTSSAM_VECTOR_BACKEND` | 아니요 | `sqlite` | `mariadb` 면 `PTSSAM_MARIADB_*` 도 필요 |
| `PTSSAM_INFERENCE_URL` · `PTSSAM_INFERENCE_TOKEN` | 아니요 | — | 임베딩을 내부 추론 서버로 보낼 때 |
| `PTSSAM_BGE_MODEL_PATH` · `HF_HOME` | 아니요 | — | 로컬 BGE-M3 가중치 위치 |
| `PTSSAM_WARM_EMBEDDING` | 아니요 | `1` | `0` 이면 기동 시 임베딩 모델 미리 올리기 생략 |

AWS 자격증명은 환경변수로 넣지 않고 boto3 기본 체인(EKS IRSA / Pod Identity, EC2 인스턴스 역할)을 씁니다.

## 8. 필요한 IAM 권한 (AI 워커 역할)

source 는 읽기만, parsed/ 는 읽기 · 쓰기입니다. (`ListBucket` 은 필요 없지만, 없으면 없는 키를 읽을 때 S3 가 404 대신 403 을 돌려줘서 `SOURCE_ACCESS_DENIED` 로 보입니다. 정확한 `SOURCE_NOT_FOUND` 를 원하면 `projects/` 접두어로 제한해 넣으세요.)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "ReadSources", "Effect": "Allow", "Action": "s3:GetObject",
     "Resource": "arn:aws:s3:::<버킷>/projects/*/files/*/source.*"},
    {"Sid": "ReadWriteParsed", "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"],
     "Resource": "arn:aws:s3:::<버킷>/projects/*/files/*/parsed/*"},
    {"Sid": "ListForAccurate404", "Effect": "Allow", "Action": "s3:ListBucket",
     "Resource": "arn:aws:s3:::<버킷>", "Condition": {"StringLike": {"s3:prefix": "projects/*"}}}
  ]
}
```

버킷이 SSE-KMS 라면 해당 키의 `kms:Decrypt` · `kms:GenerateDataKey` 도 필요합니다. BE 가 `storageKey` 를 `source.*` 가 아닌 곳에 두면 첫 번째 Resource 를 맞춰 바꿔야 합니다.

## 9. 열린 질문 (BE 와 합의 필요)

1. **pgvector 소유권**: 지금은 AI 쪽 기존 저장소(MariaDB VECTOR / SQLite)에 `projectId/fileId/elementId` 키로 둡니다. BE 의 pgvector 로 옮긴다면 (a) AI 가 pgvector 에 직접 쓰기(DB 계정 공유), (b) AI 가 벡터를 BE 에 넘기고 BE 가 저장, (c) 검색까지 AI 가 계속 소유 중 무엇으로 할지.
2. **벡터 전달 형식**: (b) 라면 콜백에 싣기에는 큼(청크 500개 × 1024 float ≈ 2MB JSON). 후보: S3 `parsed/embeddings.jsonl`(또는 `.npy`) 를 올리고 콜백엔 키만, 또는 `GET /internal/document-jobs/{jobId}/vectors` 페이지네이션. 모델 · 차원(`BAAI/bge-m3`, 1024, L2 정규화) 고정 여부도.
3. **실시간 회차 프로토콜**: 회차(round)의 질문 재생 · 답변 STT · 판정 · 꼬리질문을 BE 가 중계할지, FE↔AI WebSocket 을 BE 토큰으로 열지. 정해질 때까지 운영 앱에는 회차 라우트가 없습니다(잠정 노출도 안 함).
4. **재분석 · 삭제**: 파일 교체 시 BE 가 새 jobId 로 그 파일만 보내면 되는지(현재 개수 규칙은 작업 단위라 RFP · PROPOSAL 이 꼭 들어가야 함), 프로젝트/파일 삭제 시 AI 쪽 벡터 · parsed/ 정리를 누가 할지(삭제용 내부 API 필요 여부).
5. **콜백 경로 · 응답**: `POST /api/internal/document-jobs/{jobId}/result` 와 2xx=수신 확인으로 괜찮은지, BE 가 같은 콜백 중복 수신을 멱등 처리할 수 있는지.
6. **레플리카 수**: 작업 상태가 파드 로컬 SQLite 라 지금은 1개 전제. 늘리려면 작업 상태를 공유 DB 로 옮기거나 BE 가 큐(SQS 등)로 넘겨야 함.
7. **HWP**: 구 한글(.hwp) 지원이 필요하면 BE/FE 에서 HWPX·PDF 변환을 강제할지, AI 쪽에 변환기(LibreOffice 등)를 넣을지.

## 다음 단계 라우트 (설계안, 미구현)

READY 까지 필요한 흐름입니다. 모두 문서 분석과 같은 "202 접수 → 폴링/콜백" 패턴으로 만들 예정입니다(경로 · 필드는 합의 후 확정).

| 메서드 | 경로(안) | 설명 | 재사용할 로직 |
|---|---|---|---|
| POST | `/internal/persona-jobs` | `{jobId, projectId, documentJobId}` → 초기 심사위원 5명(평가 항목 배정 포함) 생성. 콜백 `/api/internal/persona-jobs/{jobId}/result` 에 페르소나 JSON | `proposals._node_evaluation_items` · `_node_judge_composition` · `docs/judge-personas-v1.json` |
| POST | `/internal/question-jobs` | `{jobId, projectId, personas[], expectedQaFileId?}` → 페르소나별 초기 질문 풀. 질문마다 `citations: [{fileId, elementId, quote}]` | `proposals._node_expected_qa_generation` · `_node_initial_questions` · `_node_gap_questions` |
| GET | `/internal/projects/{projectId}/files/{fileId}/elements/{elementId}` | 인용 원문 다시 열기 | **구현됨** (위 6장) |
| POST | `/internal/rounds/...` | 실시간 회차(질문 음성 · 답변 판정 · 꼬리질문 · 보고서) | `rounds.py` · `round_graphs.py` · `round_reports.py` (프로토콜 합의 후) |

BE 는 질문 풀까지 저장한 뒤 프로젝트를 READY 로 바꿉니다.
