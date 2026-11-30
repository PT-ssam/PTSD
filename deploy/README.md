# deploy — 쿠버네티스 배포 정의

## 구조

```text
deploy/
├── base/                    # 서비스별 공통 정의 (무엇을 띄우는지)
│   ├── backend-api/         #   Deployment · Service
│   ├── redis/               #   Deployment · Service · NetworkPolicy (backend-api 만 접근)
│   └── smoke/               #   임시 확인용 페이지 → web 배포 후 삭제
└── overlays/dev/            # EKS u1-6 설정 (어떻게 띄우는지)
    ├── kustomization.yaml   #   포함할 서비스 · 이미지 태그(CI 전용) · ConfigMap 생성
    ├── backend-api.env      #   backend-api 설정값 (비밀 아님)
    ├── ingress.yaml         #   / → smoke(→ web), /api → backend-api
    └── patches/resources.yaml  # CPU · 메모리 배분
```

## 수정 규칙

- `overlays/dev/kustomization.yaml` 의 **`images:` 태그는 CI 가 만든 배포 브랜치(`ci/deploy-<서비스>`)의 PR 로만 바꾼다.** 손으로 고치면 충돌한다.
- **Secret 은 이 폴더에 넣지 않는다.** 아래 명령으로 직접 만든다. (YAML 의 base64 는 암호화가 아니다)
- Namespace · ResourceQuota · Role · RoleBinding 은 넣지 않는다. 강사 관리 항목이라 Argo CD 동기화가 거부된다.
- backend-api 는 S3 를 쓰므로 ServiceAccount `s3-access` 로 실행한다. 이 SA 에는 `harbor-cred` 가 없어 `imagePullSecrets` 를 직접 넣었다.
- 배포 과정에서 ConfigMap을 갱신한다. 컨테이너 환경변수 변경은 파드 재시작 시 적용된다.
- push 전에 BE 배포 결과는 `kubectl kustomize deploy/overlays/dev/backend-api`로 확인한다.

### dev DB 마이그레이션

- dev BE는 `schema.sql` 자동 실행을 끄고 Flyway로 변경분만 적용한다. 기존 JDBC 자격 증명은 `rds-credentials`에서 가져온다.
- 처음 전환할 때 개발 DB의 스키마가 현재 `schema.sql`의 기준 구조와 일치하는지 확인한 뒤, Flyway `baseline`을 버전 0으로 한 번 실행한다. 빈 DB는 먼저 기준 스키마를 준비한다. 기존 DB에 `schema.sql`을 실행하면 데이터가 삭제된다.
- Flyway CLI를 쓴다면 JDBC URL·사용자·비밀번호는 `FLYWAY_URL`, `FLYWAY_USER`, `FLYWAY_PASSWORD`에 설정하고, 백엔드 디렉토리에서 `flyway -baselineVersion=0 -locations=filesystem:src/main/resources/db/migration baseline`을 실행한다.
- Flyway는 `db/migration`의 `V001`부터 적용한다. BE는 RollingUpdate 중 이전 파드와 잠깐 겹치므로 두 코드 버전이 모두 쓸 수 있는 변경부터 적용한다. 이전 이미지가 부팅할 때 DB를 초기화하는 상태라면, 첫 전환 때 그 이미지가 재기동해도 초기화하지 않도록 배포 환경에서 `SPRING_SQL_INIT_MODE=never`를 우선 적용한다.

### dev S3 경로 버전

- 기본값은 `S3_VERSIONED_STORAGE_ENABLED=false`다. 신규 업로드는 기존 `projects/<projectId>/files/<fileId>/` 경로를 쓴다.
- AI API·파일 워커를 모두 갱신하고 새 prefix 권한을 확인한 뒤 `S3_VERSIONED_STORAGE_ENABLED=true`로 켠다. 버전 기본값은 `S3_STORAGE_VERSION=2026.11.25`다.
- 켠 뒤 새 원본과 분석 결과는 `dev/<버전>/projects/<projectId>/files/<fileId>/<UUID>/`에 저장한다. 재시도·콜백은 DB에 기록된 원본 키를 기준으로 처리하므로, 이미 버전 경로에 올린 파일은 이후 설정을 꺼도 해당 경로를 유지한다.
- AI API가 버전 경로 지원을 확인해 주기 전에는 켜진 상태에서 신규 업로드가 503을 반환한다. 구버전 AI가 작업 ID 없이 보낸 최초 심사위원 콜백은 BE가 해당 작업 ID의 AI 상태 조회로 복구한다.

## Secret 목록 (값은 Git 밖에서 관리)

| Secret                  | 키                                                           | 사용                                                       | 만드는 사람             |
| ----------------------- | ------------------------------------------------------------ | ---------------------------------------------------------- | ----------------------- |
| `rds-credentials`       | `PGUSER`, `PGPASSWORD` 등                                    | backend-api DB 접속, ai-server `ai` 스키마(PTSD-251)        | 강사 제공 (만들지 않음) |
| `team-tls`              | 인증서                                                       | Ingress HTTPS                                              | 강사 제공 (만들지 않음) |
| `harbor-cred`           | 레지스트리 인증                                              | 이미지 pull (default ServiceAccount 에 연결됨)             | 강사 제공 (만들지 않음) |
| `backend-api-secrets`   | `JWT_SECRET`, `JWT_REFRESH_SECRET`                           | backend-api 토큰 서명                                      | 인프라 담당             |
| `document-job-tokens`   | `DOCUMENT_JOB_CALLBACK_TOKEN`, `DOCUMENT_JOB_DISPATCH_TOKEN` | backend-api ↔ AI 문서 처리 요청 인증 (양쪽이 같은 값 사용) | 인프라 담당             |
| `ai-api-secrets`        | `OPENAI_API_KEY`, `FILE_EMBEDDING_URL`, `FILE_EMBEDDING_TOKEN` (+선택 `PTSSAM_INFERENCE_URL`, `PTSSAM_INFERENCE_TOKEN`) | ai-server: 분석·질문 생성(OpenAI), 원격 BGE-M3 임베딩 | AI 담당 |
| `s3-config` (ConfigMap) | `S3_BUCKET`, `AWS_REGION`                                    | backend-api S3 업로드                                      | 강사 제공 (만들지 않음) |

```bash
# backend-api-secrets — 값을 그 자리에서 만들어 넣으므로 셸 기록에 값이 남지 않는다
kubectl create secret generic backend-api-secrets -n u1-6 \
  --from-literal=JWT_SECRET="$(openssl rand -base64 48)" \
  --from-literal=JWT_REFRESH_SECRET="$(openssl rand -base64 48)"

# document-job-tokens — backend-api 와 AI 서비스가 같은 Secret 을 참조한다
kubectl create secret generic document-job-tokens -n u1-6 \
  --from-literal=DOCUMENT_JOB_CALLBACK_TOKEN="$(openssl rand -hex 32)" \
  --from-literal=DOCUMENT_JOB_DISPATCH_TOKEN="$(openssl rand -hex 32)"

# 이미 있는 키(예: 외부 API 키)는 화면·기록에 남지 않게 입력받는다
read -s OPENAI_API_KEY; echo
read -s FILE_EMBEDDING_TOKEN; echo
kubectl create secret generic ai-api-secrets -n u1-6 --from-literal=OPENAI_API_KEY="$OPENAI_API_KEY" \
  --from-literal=FILE_EMBEDDING_URL="https://<원격 BGE-M3 주소>" --from-literal=FILE_EMBEDDING_TOKEN="$FILE_EMBEDDING_TOKEN"
unset OPENAI_API_KEY FILE_EMBEDDING_TOKEN

kubectl describe secret backend-api-secrets -n u1-6   # 키 이름과 크기만 보인다
```

## 자원 배분 (팀 쿼터 CPU 4 · 메모리 16Gi)

쿼터는 `kubectl -n u1-6 describe resourcequota team-quota` 로 확인한다 (requests·limits 각각 CPU 4 · 메모리 16Gi, PVC 6개, EBS 20Gi).

| 서비스                               | requests CPU / 메모리 | limits CPU / 메모리  |
| ------------------------------------ | --------------------- | -------------------- |
| backend-api                          | 200m / 512Mi          | 650m / 1Gi           |
| redis                                | 50m / 64Mi            | 200m / 128Mi         |
| web                                  | 50m / 32Mi            | 100m / 64Mi          |
| ai-server (Service `ai-api:5001`)    | 200m / 768Mi          | 600m / 1536Mi        |
| ai-file-worker                       | 100m / 512Mi          | 700m / 2Gi           |
| **합계**                             | 600m / 1888Mi         | **2250m / 4800Mi**   |

ai-server · ai-file-worker · redis 는 `Recreate` 전략이라 교체 중 추가 자원이 없다.
BE RollingUpdate 중 추가 BE 파드 한 개까지 포함하면 limits 는 CPU 2900m, 메모리 5824Mi 다.
임베딩은 원격 주소(`FILE_EMBEDDING_URL`)만 쓴다 (로컬 BGE-M3 약 3.2Gi 는 ai-server 에 넣지 않는다).
외부 터널(Tailscale·cloudflared·ngrok) 파드는 새로 만들 수 없으니, 원격 임베딩은 파드가 밖으로 호출하는 HTTPS 주소여야 한다.

### ai-server 처음 켤 때
1. `ai-api-secrets` 생성(위 명령). `document-job-tokens` 는 backend-api 와 같은 것을 쓴다
2. develop → main 병합 시 `Deploy ai-server` workflow 가 빌드·배포 (`services/ai-server/VERSION`)
3. 확인: `kubectl -n u1-6 get pod -l app=ai-server`, `kubectl -n u1-6 exec deploy/ai-server -- curl -s localhost:8000/health/ready`

### AI 저장소 PostgreSQL 전환 (PTSD-251)

AI 작업 상태(BE↔AI ID 연결, 분석 원본, 작업 기록, 회차 상태, 질문 벡터)를 PVC 의 SQLite 에서 BE 와 같은 RDS 의 `ai` 스키마로 옮긴다. BE 담당 승인 완료. BE 테이블(`public`)은 건드리지 않는다.

- 접속: `rds-credentials` 의 `PGHOST`·`PGDATABASE`·`PGUSER`·`PGPASSWORD` 를 환경 변수로 받고, `PTSSAM_PG_DSN=sslmode=require` 만 ConfigMap 에 둔다. 새 Secret 은 만들지 않는다.
- 스키마: `PTSSAM_PG_PREPARE_ON_START=1` 이라 **배포 때 서버가 시작하면서** `migrations/postgres/037_ai_schema.sql` 을 멱등 적용한다(`CREATE SCHEMA IF NOT EXISTS ai` 포함). 백엔드가 아직 sqlite여도 돈다. Flyway 밖에서 관리한다.
  - 확인: 파드 로그 첫 줄 `PostgreSQL schema 'ai' ready: N tables`. 실패하면 `PostgreSQL schema prepare skipped: …` 경고만 남기고 서버는 SQLite 로 정상 기동한다.
- 켜는 순서 (SQLite 데이터를 잃지 않게):
  1. 이 설정이 들어간 이미지가 main 으로 배포된 상태에서(아직 `PTSSAM_DB_BACKEND=sqlite`) 옮길 내용을 확인한다(dry-run, 쓰지 않음)
     `kubectl -n u1-6 exec deploy/ai-server -- .venv/bin/python tools/migrate_sqlite_to_pg.py`
  2. 실제로 옮긴다. 다시 돌려도 이미 있는 행은 건너뛴다
     `kubectl -n u1-6 exec deploy/ai-server -- .venv/bin/python tools/migrate_sqlite_to_pg.py --apply`
  3. `ai-server.env` 의 `PTSSAM_DB_BACKEND=postgres`, `PTSSAM_VECTOR_BACKEND=pgvector` 로 바꾸는 PR → main 배포
  4. 배포 직전·직후 사이에 생긴 SQLite 변경분을 한 번 더 옮긴다: 새 파드에서 2번을 다시 실행(PVC 의 SQLite 파일은 그대로 남아 있다)
  5. 확인: `/health/ready`, 기존 프로젝트로 회차 시작·질문 생성이 되는지
- 되돌리기: `PTSSAM_DB_BACKEND=sqlite` 로 되돌리면 PVC 의 SQLite 로 돌아간다(전환 뒤 PG 에만 쓴 데이터는 빠진다).
- 전환 뒤에도 당분간 `replicas: 1`, `Recreate` 를 유지한다. 서버 시작 시 미완료 작업 복구(`recover_*_jobs`)가 파드 하나를 가정한다.

## 배포 · 롤백

- **배포**: `master` 병합 → CI 가 이미지 빌드 · Harbor push · 배포 브랜치(`ci/deploy-<서비스>`, `newTag` 한 줄 변경) push → **사람이 그 브랜치로 `master` PR 생성**(리뷰어는 review-assign.yml 이 지정) → 병합
- **롤백**: 배포 PR 의 병합 커밋을 revert 하는 PR 을 병합
  - PTSD-70 수동 재시도를 활성화한 환경에서는 [수동 재시도 롤백 점검](../services/backend-api/readme.md#수동-재시도-배포-롤백)이 통과한 뒤 진행한다.

## 처음 켤 때 (backend-api)

1. Harbor 에 `backend-api` 이미지가 있는지 확인 (CI 첫 빌드)
2. `backend-api-secrets` 생성 (위 명령)
3. RDS 에 스키마 적용 — 백엔드 담당과 1회만 수동 적용 (`schema.sql` 은 DROP 후 생성이라 자동 실행 금지)
4. `overlays/dev/kustomization.yaml` 의 `# - ../../base/backend-api` 주석 해제 → PR → `master`

## 확인 필요

- [ ] `rds-credentials` 의 키 이름이 `PGUSER` / `PGPASSWORD` 인지 (`kubectl describe secret rds-credentials -n u1-6`)
- [ ] `/api/actuator/health` 를 로그인 없이 허용하면 헬스체크를 포트 확인 → HTTP 확인으로 변경
- [ ] `DB_URL` 의 `sslMode=require` 로 RDS 연결되는지 첫 배포 로그로 확인
