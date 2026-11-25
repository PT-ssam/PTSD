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
- 설정값(`*.env`)을 바꿔 push 하면 ConfigMap 이름이 바뀌어 파드가 자동 재시작된다.
- push 전에 결과를 확인한다: `kubectl kustomize deploy/overlays/dev`

### dev S3 경로 버전

- BE dev 기본값은 `S3_STORAGE_VERSION=2026.11.25`다. 바꾸려면 dev backend-api 환경 설정에 새 `YYYY.MM.DD` 값을 넣는다.
- 버전을 바꾸면 dev BE가 재시작하면서 `schema.sql`을 다시 실행한다. 기존 S3 객체는 계속 남는다.
- 새 원본·AI 산출물은 `dev/<버전>/projects/<projectId>/files/<fileId>/<UUID>/`에 저장한다. 재시도는 처음 저장한 전체 키를 사용한다.
- 전환 전 새 prefix의 S3 읽기·쓰기 권한을 확인한다. AI API와 파일 워커를 먼저 갱신한 뒤 BE를 갱신한다. 이미 저장한 객체는 따로 옮기거나 삭제해야 할 때만 작업한다.
- BE가 먼저 올라가도 파일 분석 API가 버전 경로 지원을 응답할 때까지 신규 업로드는 503으로 재시도를 안내한다.
- dev BE는 `Recreate`로 교체한다. DB 초기화 중 이전 BE가 새 작업을 가져가지 않도록 하고, 교체 동안 잠시 요청을 받지 않는다.

## Secret 목록 (값은 Git 밖에서 관리)

| Secret                  | 키                                                           | 사용                                                       | 만드는 사람             |
| ----------------------- | ------------------------------------------------------------ | ---------------------------------------------------------- | ----------------------- |
| `rds-credentials`       | `PGUSER`, `PGPASSWORD` 등                                    | backend-api DB 접속                                        | 강사 제공 (만들지 않음) |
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

## 자원 배분 (팀 쿼터 CPU 2 · 메모리 4Gi)

| 서비스                               | requests CPU / 메모리 | limits CPU / 메모리  |
| ------------------------------------ | --------------------- | -------------------- |
| backend-api                          | 200m / 512Mi          | 700m / 1Gi           |
| redis                                | 50m / 64Mi            | 200m / 128Mi         |
| web                                  | 50m / 32Mi            | 100m / 64Mi          |
| **합계**                             | 300m / 608Mi          | **1000m / 약 1.2Gi** |

ai-server(Service 이름 `ai-api:5001`)는 남은 limits 에 맞춰 **400m / 1536Mi**(requests 100m / 512Mi)로 둔다. `Recreate` 전략이라 교체 중 추가 자원이 없다.
로컬 BGE-M3(약 3.2Gi)는 쿼터에 들어가지 않으므로 임베딩은 원격 주소(`FILE_EMBEDDING_URL`)만 쓴다.
외부 터널(Tailscale·cloudflared·ngrok) 파드는 새로 만들 수 없으니, 원격 임베딩은 파드가 밖으로 호출하는 HTTPS 주소여야 한다.

### ai-server 처음 켤 때
1. `ai-api-secrets` 생성(위 명령). `document-job-tokens` 는 backend-api 와 같은 것을 쓴다
2. develop → main 병합 시 `Deploy ai-server` workflow 가 빌드·배포 (`services/ai-server/VERSION`)
3. 확인: `kubectl -n u1-6 get pod -l app=ai-server`, `kubectl -n u1-6 exec deploy/ai-server -- curl -s localhost:8000/health/ready`

## 배포 · 롤백

- **배포**: `master` 병합 → CI 가 이미지 빌드 · Harbor push · 배포 브랜치(`ci/deploy-<서비스>`, `newTag` 한 줄 변경) push → **사람이 그 브랜치로 `master` PR 생성**(리뷰어는 review-assign.yml 이 지정) → 병합
- **롤백**: 배포 PR 의 병합 커밋을 revert 하는 PR 을 병합

## 처음 켤 때 (backend-api)

1. Harbor 에 `backend-api` 이미지가 있는지 확인 (CI 첫 빌드)
2. `backend-api-secrets` 생성 (위 명령)
3. RDS 에 스키마 적용 — 백엔드 담당과 1회만 수동 적용 (`schema.sql` 은 DROP 후 생성이라 자동 실행 금지)
4. `overlays/dev/kustomization.yaml` 의 `# - ../../base/backend-api` 주석 해제 → PR → `master`

## 확인 필요

- [ ] `rds-credentials` 의 키 이름이 `PGUSER` / `PGPASSWORD` 인지 (`kubectl describe secret rds-credentials -n u1-6`)
- [ ] `/api/actuator/health` 를 로그인 없이 허용하면 헬스체크를 포트 확인 → HTTP 확인으로 변경
- [ ] `DB_URL` 의 `sslMode=require` 로 RDS 연결되는지 첫 배포 로그로 확인
