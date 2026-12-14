# 로컬 실행 상세

## 빠르게 시작하기 (Docker)

Docker와 Compose 플러그인만 있으면 됩니다. JDK · Node · Python은 컨테이너 안에서 실행하고, 첫 실행 때 이미지와 모델을 내려받습니다.

```bash
./tools/local/up.sh
```

1. 첫 실행에서 **이 PC에서 BGE-M3 실행** 또는 **원격 BGE-M3 서버 연결**을 고릅니다. 어느 쪽이든 위원 · 질문 생성과 평가에는 OpenAI 키가 필요합니다.
2. 준비가 끝나면 터미널에 나온 주소를 엽니다. 기본 포트는 `5173`이고, 사용 중이면 빈 포트를 고릅니다.
3. 아래 계정으로 로그인해 텍스트가 들어 있는 RFP와 제안서를 등록합니다. **심사 시작** → 장치 점검 → 마이크로 답변 → 회차 종료 후 **보고서 보기** 순서로 확인합니다.

| 로컬 계정 | 초기 비밀번호 위치 |
| --- | --- |
| `user1@ptsd.demo` | `tools/local/.env`의 `DEV_SEED_PASSWORD` |
| `admin1@ptsd.demo` | `tools/local/.env`의 `DEV_SEED_ADMIN_PASSWORD` |

| 명령 | 하는 일 |
| --- | --- |
| `./tools/local/up.sh --reconfigure` | 임베딩 서버나 API 키 변경 |
| `./tools/local/up.sh --only fe` | 프론트엔드만 다시 빌드 |
| `./tools/local/down.sh` | 데이터 볼륨은 남기고 종료 |

<details>
<summary>Windows에서 처음 실행하기</summary>

1. 관리자 PowerShell에서 `wsl --install -d Ubuntu`를 실행합니다. 재부팅 후 Ubuntu를 열어 사용자 계정을 만듭니다. [WSL 설치 안내](https://learn.microsoft.com/ko-kr/windows/wsl/install)
2. Docker Desktop을 설치하고 **Use the WSL 2 based engine**을 켭니다. **Resources → WSL Integration**에서 Ubuntu를 선택한 뒤, Ubuntu 터미널에서 `docker compose version`으로 확인합니다. [Docker Desktop WSL 안내](https://docs.docker.com/desktop/features/wsl/)
3. ZIP으로 받았다면 Ubuntu 홈 디렉터리에 풀고 실행합니다. 사용자명과 ZIP 파일명은 받은 파일에 맞게 바꿉니다.

   ```bash
   sudo apt update && sudo apt install -y unzip curl
   mkdir -p ~/ptssam-submission
   unzip "/mnt/c/Users/<Windows 사용자명>/Downloads/<ZIP 파일명>.zip" -d ~/ptssam-submission
   cd ~/ptssam-submission/PTSD
   bash tools/local/up.sh
   ```

4. 스크립트가 알려 준 주소를 Windows 브라우저에서 엽니다.

</details>

<details>
<summary>Docker 없이 서비스별로 직접 실행하기</summary>

**필요한 것:** JDK 21, Node 22, Python 3.12, uv. 로컬 음성에는 ffmpeg, 구형 DOC · PPT 변환에는 LibreOffice를 씁니다. Linux 또는 Apple Silicon macOS 14 이상 기준이며, Intel Mac은 Docker로 실행하세요.

```bash
./tools/local/run.sh prepare
./tools/local/run.sh install-ai
./tools/local/run.sh infra       # PostgreSQL · Redis · SeaweedFS만 Docker로 실행
./tools/local/run.sh embedding   # 로컬 BGE-M3를 골랐을 때만, 새 터미널에서 먼저
```

이어서 터미널을 하나씩 나눠 실행합니다.

```bash
./tools/local/run.sh backend
./tools/local/run.sh ai
./tools/local/run.sh worker
./tools/local/run.sh frontend
```

저장소까지 직접 띄우려면 PostgreSQL 17에 pgvector를 설치하고, 빈 개발 DB에 [초기 스키마](../../services/backend-api/src/main/resources/schema.sql)를 적용합니다. 포트 · 환경변수 · 로그 확인은 [서비스별 실행 안내](#서비스별-실행)를 보세요.

</details>

## 환경변수와 모델

설정 파일은 `tools/local/.env`입니다. 제출 ZIP에는 이 파일이 들어 있고, Git으로 받았다면 실행 스크립트가 만들거나 [템플릿](.env.example)을 복사해 채웁니다.

| 설정 | 쓰임새 | 비어 있으면 |
| --- | --- | --- |
| `OPENAI_API_KEY` | 위원 · 질문 생성과 평가 | 필수 |
| `DEEPGRAM_API_KEY` | 실시간 음성 전사 | 로컬 SenseVoice 사용 |
| `ELEVENLABS_API_KEY` | 심사위원 질문 음성 | OpenAI TTS 사용 |
| `EMBEDDING_MODE` | `local`: 이 PC에서 BGE-M3 실행 · `remote`: 서버 HTTPS 주소와 토큰 필요 | — |

- JWT · 작업 콜백 토큰 · 로컬 계정 비밀번호는 비어 있으면 실행 스크립트가 만듭니다.
- 음성 모델은 `tools/local/voice/`에, 로컬 BGE-M3 모델은 Docker 캐시 볼륨(직접 실행 시 `tools/local/.runtime/huggingface/`)에 저장합니다. [음성 모델 안내](../../services/ai-server/poc-realtime-qna/VOICE_MODELS.md)

권장 실행 순서는 위의 [빠르게 시작하기](#빠르게-시작하기-docker)를 따릅니다. 설정은 이 디렉터리의 `.env`에서 관리합니다. API 키나 토큰을 바꿀 때는 `./up.sh --reconfigure`를 실행하거나 `.env`에 따옴표 없이 `KEY=value` 형식으로 입력해 주세요.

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
