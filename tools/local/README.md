# 로컬 실행 상세

권장 실행 순서는 [프로젝트 README](../../README.md)에 있습니다. 설정은 이 디렉터리의 `.env`에서 관리합니다. API 키나 토큰을 바꿀 때는 `./up.sh --reconfigure`를 실행하거나 `.env`에 따옴표 없이 `KEY=value` 형식으로 입력해 주세요.

## 서비스별 실행

| 프로세스 | 실행 명령 | 확인 |
| --- | --- | --- |
| PostgreSQL·Redis·SeaweedFS | `./run.sh infra` | 현재 Docker 환경에 기반 서비스만 띄웁니다. |
| 로컬 BGE-M3 | `./run.sh embedding` | 로컬 모드에서만 실행합니다. 기본 포트는 8011입니다. |
| BE | `./run.sh backend` | `GET /api/user/csrf`에 200이 오는지 확인합니다. |
| AI API | `./run.sh ai` | `GET /health/ready`를 확인합니다. |
| 파일 워커 | `./run.sh worker` | Celery 로그에 준비 메시지가 뜨는지 확인합니다. |
| FE | `./run.sh frontend` | `http://localhost:5173`에서 로그인합니다. |

Docker 없이 기반 서비스를 직접 준비하는 경우에는 아래 로컬 연결 정보를 맞춥니다.

- **PostgreSQL 17 + pgvector** · 데이터베이스 `ptssam_dev_local`, 사용자 `ptssam`, 로컬용 비밀번호 `ptssam-local-only`. 빈 개발 DB에만 [schema.sql](../../services/backend-api/src/main/resources/schema.sql)을 적용합니다. BE가 실행될 때 Flyway가 변경분을 반영합니다.
- **Redis 7** · 기본 6379 포트. 준비 진행률은 DB 0, 파일 작업 큐는 DB 14를 사용합니다.
- **SeaweedFS S3** · 기본 8333 포트, 버킷 `ptssam-local-develop`. 로컬 실행 스크립트의 S3 환경값과 같은 로컬용 자격증명을 설정합니다. [Compose 구성](compose.yaml)

`./down.sh`로 Docker 컨테이너만 종료하면 로컬 데이터가 남습니다. `./down.sh --clean`은 확인 후 볼륨을 제거합니다. 서비스별 실행은 각각의 터미널에서 Ctrl+C로 종료합니다.

## 임베딩 연결과 실패 확인

- **로컬** · Docker에서는 AI API와 파일 워커가 같은 네트워크의 loopback으로 BGE-M3를 호출합니다. 로컬 모델에는 실행 스크립트가 발급한 토큰을 사용합니다.
- **원격** · `FILE_EMBEDDING_URL`에 접근 가능한 HTTPS 주소를 입력하고 토큰을 지정합니다. 실행 스크립트는 모델과 1,024차원 응답을 확인합니다.
- 연결 검사가 실패하면 선택한 서버 주소와 토큰을 확인합니다. 원격 장애가 발생하면 기존 분석 작업은 설정한 원격 서버로 재시도합니다.

## 로그 보기

```bash
./run.sh logs backend ai-api file-worker
./run.sh logs bge-m3  # 로컬 임베딩 모드
```

Docker 모드는 `up.sh`가 비어 있는 호스트 포트를 골라 `.env`에 저장합니다. 직접 실행에서는 `.env`에 포트를 먼저 지정한 뒤 모든 프로세스를 같은 설정으로 실행해 주세요.
