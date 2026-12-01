# deploy — 쿠버네티스 배포 정의

## 구조

```text
deploy/
├── base/                         # 서비스별 정의 (무엇을 띄우는지) — CI 가 적용
│   ├── backend-api/              #   Deployment · Service
│   ├── frontend/                 #   Deployment · Service (nginx 정적 파일)
│   ├── ai-server/                #   Deployment(ai-server · ai-file-worker) · Service(ai-api)
│   └── redis/                    #   Deployment · Service
├── overlays/dev/                 # EKS u1-6 설정 (어떻게 띄우는지) — CI 가 적용
│   ├── common/                   #   Ingress(/ → frontend, /api → backend-api) · Redis (모든 배포에서 먼저 적용)
│   ├── backend-api/              #   이미지 태그(CI 전용) · ConfigMap(backend-api.env) · 자원(resources.yaml)
│   ├── frontend/                 #   이미지 태그(CI 전용) · 자원(resources.yaml)
│   └── ai-server/                #   이미지 태그(CI 전용) · ConfigMap(ai-server.env) · 자원(resources*.yaml)
└── manual/                       # CI 배포 역할 권한 밖 → 사람이 team-kubectl 로 적용
    ├── ai-server-pvc.yaml        #   PVC ai-server-data (이미 있음. 없어졌을 때만 적용)
    └── redis-networkpolicy.yaml  #   Redis 접근 허용 대상 (바꿀 때만 적용)
```

## 배포 흐름

1. `develop` → `main` PR 병합
2. `.github/workflows/deploy-<서비스>.yaml` 이 바뀐 경로를 보고 실행 → `_deploy.yaml` (캠퍼스 self-hosted runner `u1-6-deploy`)
   - 먼저 `version` job(GitHub 러너)이 이번 배포 버전을 정한다 (아래 "버전 · 배포 태그")
3. GitHub OIDC 로 AWS 역할(Secret `AWS_ROLE_ARN`)을 빌림 — 저장된 AWS 키 없음, `main` push 에서만 허용
4. `services/<서비스>` 를 `linux/amd64` 로 빌드 → ECR `teams/u1-6/app:<서비스>-<커밋 7자리>` push (태그 덮어쓰기 불가, 같은 태그가 있으면 빌드 생략)
5. `kubectl apply -k overlays/dev/common` → `kubectl apply -k overlays/dev/<서비스>` → `rollout status` → (backend-api) 접속 확인
6. 배포 성공 시 `tag` job(GitHub 러너)이 git 태그 `<서비스>/v<버전>` 을 만든다

- 서비스별 overlay 만 적용하므로 다른 서비스의 이미지를 덮지 않는다. concurrency 그룹은 서비스별(`deploy-u1-6-<서비스>`)이다. 같은 서비스는 최신 커밋만 대기하고, 서로 다른 서비스는 러너 1대에서 차례로 실행된다 (그룹을 하나로 묶으면 대기 중인 다른 서비스 배포가 취소된다).
- `deploy/manual/` 과 문서만 바꾸면 배포가 실행되지 않는다 (workflow 감시 경로 밖).

### 버전 · 배포 태그

- 버전 형식은 `<큰 버전>.<두 자리 번호>` (예: `1.03`). **평소에는 `VERSION` 파일을 고치지 않는다.** 배포할 때마다 CI 가 자동으로 +0.01 한다.
- 계산: 이 커밋에 이미 `<서비스>/v*` 태그가 있으면 그 버전(Re-run), 없으면 `max(마지막 태그 + 0.01, services/<서비스>/VERSION)`. `x.99` 다음은 `(x+1).00`.
- 큰 버전을 바꿀 때만 `services/<서비스>/VERSION` 을 올린다 (예: `2.00`). 다음 배포부터 `2.00`, `2.01` … 로 이어진다.
- 배포가 실패하면 태그를 만들지 않으므로, 다음 배포가 같은 번호를 다시 쓴다.
- 버전은 이미지 라벨 `org.opencontainers.image.version` · Actions 실행 요약 · git 태그에 남는다. **ECR 이미지 태그는 그대로 `<서비스>-<커밋>`** 이다 (안내문 규칙).
- 태그는 "배포한 순번"이다. 태그가 없던 예전 커밋을 다시 배포하면 새 번호가 붙으므로, 번호가 크다고 코드가 더 최신인 것은 아니다.
- 권한: `version` job 은 `contents: read`, `tag` job 만 `contents: write` 이고 둘 다 GitHub 러너에서 API 만 호출한다(저장소 코드 실행 없음). 캠퍼스 러너의 `deploy` job 은 `contents: read` 그대로라 쓰기 토큰이 러너 PC 에 닿지 않는다. 호출 workflow 의 `contents: write` 는 상한선이므로, `_deploy.yaml` 의 job 마다 `permissions` 를 반드시 적는다(빠지면 write 를 물려받음).
- **실패해도 배포는 막지 않는다.** `version` job 이 실패하면 예전처럼 `VERSION` 파일 값으로 배포하고 태그는 남기지 않는다(실행 화면에 경고). `tag` job 이 실패해도(권한·Rulesets 등) 경고만 남기고 workflow 는 성공으로 끝난다.
- 확인: `git fetch --tags && git tag -l 'ai-server/*' --sort=-v:refname | head`

## 수정 규칙

- overlay `kustomization.yaml` 의 **`images:` (ECR_REGISTRY · `*-set-by-ci`) 는 손으로 고치지 않는다.** CI 가 러너 작업 폴더에서만 실제 주소·태그로 바꿔 적용한다 (저장소에 커밋하지 않음).
- **CI 배포 역할은 ConfigMap · Service · Deployment · Ingress 만 다룰 수 있다.** PVC · NetworkPolicy 는 조회도 안 되므로 `base/`·`overlays/` 에 넣지 말고 `manual/` 에 둔다. 삭제 권한도 없으므로 ConfigMap 은 해시 접미사를 끈다(`disableNameSuffixHash`).
- **Secret 은 이 폴더에 넣지 않는다.** 아래 명령으로 직접 만든다. (YAML 의 base64 는 암호화가 아니다)
- Namespace · ResourceQuota · Role · RoleBinding 은 넣지 않는다. 강사 관리 항목이다.
- backend-api · ai-server · ai-file-worker 는 S3 를 쓰므로 ServiceAccount `s3-access` 로 실행한다. 이미지는 ECR 에서 노드 권한으로 받으므로 `imagePullSecrets` 가 필요 없다.
- `.env` 를 바꿔 `main` 에 병합하면 ConfigMap 이 갱신되고, 이미지가 그대로여도 배포 workflow 가 파드를 재시작한다.
- 병합 전 렌더링 결과는 `kubectl kustomize deploy/overlays/dev/<서비스>` 로 확인한다.

## 사람이 적용하는 리소스 (`deploy/manual/`)

| 파일 | 언제 | 명령 (`KUBECONFIG=~/.kube/u1-6.yaml`) |
| --- | --- | --- |
| `ai-server-pvc.yaml` | PVC 가 없어졌거나 새 환경을 처음 만들 때 | `kubectl apply -f deploy/manual/ai-server-pvc.yaml` |
| `redis-networkpolicy.yaml` | Redis 에 접근하는 서비스(라벨 `app`)를 추가·제거할 때 | `kubectl -n u1-6 diff -f …` 로 확인 후 `kubectl apply -f deploy/manual/redis-networkpolicy.yaml` |

- PVC 는 파드 교체·재시작·배포와 무관하게 남는다. 평소 배포 때 적용할 필요가 없다. **삭제하면 AI 작업 데이터(SQLite)가 사라진다.**
- NetworkPolicy 에 없는 파드가 Redis 에 연결하면 거부가 아니라 **타임아웃**이 난다.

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
| `rds-credentials`       | `PGUSER`, `PGPASSWORD` 등                                    | backend-api DB 접속                                        | 강사 제공 (만들지 않음) |
| `team-tls`              | 인증서                                                       | Ingress HTTPS                                              | 강사 제공 (만들지 않음) |
| `backend-api-secrets`   | `JWT_SECRET`, `JWT_REFRESH_SECRET`                           | backend-api 토큰 서명                                      | 인프라 담당             |
| `document-job-tokens`   | `DOCUMENT_JOB_CALLBACK_TOKEN`, `DOCUMENT_JOB_DISPATCH_TOKEN` | backend-api ↔ AI 문서 처리 요청 인증 (양쪽이 같은 값 사용) | 인프라 담당             |
| `ai-api-secrets`        | `OPENAI_API_KEY`, `FILE_EMBEDDING_URL`, `FILE_EMBEDDING_TOKEN` (+선택 `PTSSAM_INFERENCE_URL`, `PTSSAM_INFERENCE_TOKEN`) | ai-server: 분석·질문 생성(OpenAI), 원격 BGE-M3 임베딩 | AI 담당 |
| `s3-config` (ConfigMap) | `S3_BUCKET`, `AWS_REGION`                                    | backend-api · ai-server S3 접근                            | 강사 제공 (만들지 않음) |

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
| frontend                             | 50m / 32Mi            | 100m / 64Mi          |
| ai-server (Service `ai-api:5001`)    | 200m / 768Mi          | 600m / 1536Mi        |
| ai-file-worker                       | 100m / 512Mi          | 700m / 2Gi           |
| **합계**                             | 600m / 1888Mi         | **2250m / 4800Mi**   |

ai-server · ai-file-worker · redis 는 `Recreate` 전략이라 교체 중 추가 자원이 없다.
BE RollingUpdate 중 추가 BE 파드 한 개까지 포함하면 limits 는 CPU 2900m, 메모리 5824Mi 다.
⚠️ 같은 네임스페이스에 다른 테스트 파드(ptssam-* 등)를 함께 띄우면 쿼터가 차서 BE 교체용 파드를 만들지 못하고 배포가 멈춘다. 그때는 테스트 파드를 내리거나, `base/backend-api/deployment.yaml` 을 `maxSurge: 0` · `maxUnavailable: 1` 로 바꾼다(배포 중 BE 1~3분 끊김).
임베딩은 원격 주소(`FILE_EMBEDDING_URL`)만 쓴다 (로컬 BGE-M3 약 3.2Gi 는 ai-server 에 넣지 않는다).
- `FILE_EMBEDDING_URL` 에는 **주소만** 넣는다(예: `https://<원격 BGE-M3 주소>`). 코드가 `/v1/embed` 를 붙인다. 경로까지 넣어도 떼어 내지만, 11/30 에는 `/v1/embed/v1/embed` → 404 로 임베딩이 실패했다.
- ai-server 의 분석·질문 생성·회차도 같은 원격을 쓴다(`FILE_EMBEDDING_PROVIDER=remote` 이면 `FILE_EMBEDDING_URL`·`TOKEN` 을 함께 씀). 다른 서버를 쓰려면 `PTSSAM_EMBED_URL`·`PTSSAM_EMBED_TOKEN` 을 Secret 에 넣는다.
- `PTSSAM_LOCAL_EMBEDDING=off`(ai-server.env): 원격 설정이 빠졌을 때 BGE-M3 를 파드 안에 올리지 않고 원인을 말하는 오류로 멈춘다. 11/30 에는 분석 중 BGE-M3 를 올리다 메모리 한도(1.5Gi)를 넘어 OOMKilled 됐다.
외부 터널(Tailscale·cloudflared·ngrok) 파드는 새로 만들 수 없으니, 원격 임베딩은 파드가 밖으로 호출하는 HTTPS 주소여야 한다.

### ai-server 처음 켤 때
1. `ai-api-secrets` 생성(위 명령). `document-job-tokens` 는 backend-api 와 같은 것을 쓴다
2. PVC · NetworkPolicy 적용: `kubectl apply -f deploy/manual/` (이미 있으면 건너뜀)
3. develop → main 병합 시 `Deploy ai-server` workflow 가 빌드·배포 (버전은 자동, 위 "버전 · 배포 태그")
4. 확인: `kubectl -n u1-6 get pod -l app=ai-server`, `kubectl -n u1-6 exec deploy/ai-server -- curl -s localhost:8000/health/ready`

### AI 작업 상태 저장 (PTSD-254)

AI 서버는 DB 에 직접 접근하지 않는다. 작업 상태(BE↔AI ID 연결, 작업 기록, 분석 원본, 회차 상태)는 BE 내부 API `/internal/ai-states` 로 저장한다(`PTSSAM_STATE_BACKEND=be`). 전환 전까지는 PVC 의 SQLite 를 쓴다. AI 파드에는 `rds-credentials` 를 연결하지 않는다.

## 배포 · 롤백

- **배포**: `develop` → `main` 병합 (위 "배포 흐름"). 결과는 Actions 실행 요약에 이미지·버전·커밋이 남고, git 태그 `<서비스>/v<버전>` 이 생긴다.
- **롤백 (기본)**: 문제 된 병합 커밋을 revert 하는 PR 을 `main` 에 병합한다. 새 커밋으로 다시 빌드·배포된다.
- **롤백 (긴급)**: `kubectl -n u1-6 rollout undo deployment/<서비스>` 로 직전 이미지로 즉시 되돌린 뒤 revert PR 을 올린다. 다음 `main` 배포가 덮어쓰므로 revert 없이 끝내지 않는다.
  - PTSD-70 수동 재시도를 활성화한 환경에서는 [수동 재시도 롤백 점검](../services/backend-api/readme.md#수동-재시도-배포-롤백)이 통과한 뒤 진행한다.

## 배포 러너 (캠퍼스 PC)

- 러너는 macOS 서비스(`svc.sh`)로 실행되며, **Docker Desktop 이 켜져 있고 PC 가 로그인·깨어 있는 상태**여야 한다. 꺼져 있으면 job 이 `Waiting for a runner` 로 대기하거나 "Docker 실행 확인" 단계에서 멈춘다.
- 러너 서비스에서는 맥 키체인을 쓸 수 없어서, workflow 가 job 전용 `DOCKER_CONFIG`(`$RUNNER_TEMP/docker`)에 ECR 로그인 정보를 저장한다. job 이 끝나면 로그아웃·삭제된다.
- Apple Silicon 에서 `linux/amd64` 로 빌드하므로 에뮬레이션으로 느리다. Docker Desktop 의 "Use Rosetta for x86_64/amd64 emulation" 을 켜 둔다.
- 실패한 실행을 **Re-run 하면 그 커밋의 workflow 로 다시 돈다.** workflow 를 고친 뒤에는 새 병합으로 실행한다.

## 확인 필요

- [ ] `rds-credentials` 의 키 이름이 `PGUSER` / `PGPASSWORD` 인지 (`kubectl describe secret rds-credentials -n u1-6`)
- [ ] `/api/actuator/health` 를 로그인 없이 허용하면 헬스체크를 포트 확인 → HTTP 확인으로 변경
- [ ] `DB_URL` 의 `sslMode=require` 로 RDS 연결되는지 첫 배포 로그로 확인
