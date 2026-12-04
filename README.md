# PT쌤 · AI 발표 심사 연습

RFP와 제안서를 올리면 AI 심사위원이 문서 근거를 바탕으로 질문을 만듭니다. 음성으로 답변하고, 회차별 평가 보고서에서 답변과 개선점을 확인할 수 있습니다.

**[Docker로 시작](#1-docker로-한-번에-실행)** · **[서비스별 실행](#2-서비스별로-직접-실행)** · **[환경변수와 모델](#환경변수와-모델)** · **[첫 실행 확인](#첫-실행-확인)**

| 서비스                           | 역할                                      | 기본 로컬 주소                                    |
| -------------------------------- | ----------------------------------------- | ------------------------------------------------- |
| Vue 프론트엔드                   | 제안 등록, 실시간 질의응답, 평가 보고서   | [localhost:5173](http://localhost:5173)            |
| Spring WebFlux 백엔드            | 인증, 프로젝트·회차 관리, AI 작업 요청   | [localhost:8080](http://localhost:8080)            |
| AI API와 Celery 파일 워커        | 문서 처리, 질문 생성, 음성 질의응답, 평가 | [AI 준비 상태](http://localhost:5001/health/ready) |
| PostgreSQL · Redis · SeaweedFS | 프로젝트와 청크 저장, 작업 큐, 파일 보관  | [로컬 S3 브라우저](http://localhost:8888)          |

## 1. Docker로 한 번에 실행

Docker와 Compose 플러그인이 필요합니다. 처음 실행할 때 이미지와 모델을 다운로드하기 위해 인터넷 연결이 필요합니다. 빌드는 컨테이너 안에서 진행하므로 이 방법에서는 JDK·Node·Python을 따로 설치할 필요가 없습니다.

### Windows에서 처음 실행하기

1. 관리자 PowerShell에서 `wsl --install -d Ubuntu`를 실행합니다. 재부팅을 요청하면 재부팅하고 Ubuntu를 열어 초기 사용자 계정을 만듭니다. [Microsoft WSL 설치 안내](https://learn.microsoft.com/ko-kr/windows/wsl/install)
2. Docker Desktop을 설치하고 실행합니다. Docker Desktop 설정의 **General → Use the WSL 2 based engine**과 **Resources → WSL Integration → Ubuntu**를 켭니다. Ubuntu 터미널에서 `docker compose version`으로 연결을 확인합니다. [Docker Desktop WSL 안내](https://docs.docker.com/desktop/features/wsl/)
3. 제출 ZIP을 Windows 다운로드 폴더에 내려받고 Ubuntu 터미널에서 아래 명령을 실행합니다. `<Windows 사용자명>`은 Windows 사용자 폴더 이름으로 바꿉니다.

   ```bash
   sudo apt update && sudo apt install -y unzip curl
   mkdir -p ~/ptssam-submission
   unzip "/mnt/c/Users/<Windows 사용자명>/Downloads/PTSD-submission-2026-12-04.zip" -d ~/ptssam-submission
   cd ~/ptssam-submission/PTSD
   bash tools/local/up.sh
   ```
4. 임베딩 서버를 받은 적이 없다면 **1번 · 이 PC에서 BGE-M3 실행**을 고릅니다. 발급받은 OpenAI API 키를 입력하고 Deepgram과 ElevenLabs 입력은 엔터로 건너뛸 수 있습니다. 모두 준비되면 Windows 브라우저에서 스크립트가 출력한 웹 주소를 엽니다.

### macOS·Linux에서 실행하기

압축을 푼 `PTSD` 디렉터리에서 실행합니다.

```bash
./tools/local/up.sh
```

첫 실행에서 **이 PC에서 BGE-M3 실행** 또는 **원격 BGE-M3 서버 연결**을 선택합니다. OpenAI API 키를 입력하면 나머지 로컬 설정은 `tools/local/.env`에 저장됩니다. FE와 BE는 Docker 이미지 안에서 빌드합니다.

준비가 끝나면 스크립트에 출력된 웹 주소를 엽니다. 기본 로컬 관리자 계정은 `admin1@ptsd.demo`, 사용자 계정은 `user1@ptsd.demo`입니다. 초기 비밀번호는 각각 `tools/local/.env`의 `DEV_SEED_ADMIN_PASSWORD`, `DEV_SEED_PASSWORD`에서 확인할 수 있습니다.

```bash
./tools/local/up.sh --reconfigure  # 임베딩 서버·API 설정 변경
./tools/local/up.sh --only fe      # FE만 다시 빌드
./tools/local/down.sh             # 데이터 볼륨을 보존하고 종료
```

## 2. 서비스별로 직접 실행

JDK 21, Node 22, Python 3.12, uv가 필요합니다. 로컬 음성을 위해 ffmpeg, 구형 DOC·PPT 변환을 위해 LibreOffice를 설치합니다. 직접 실행은 Linux 또는 Apple Silicon macOS 14 이상을 기준으로 안내합니다. Intel Mac에서는 Docker 실행을 사용해 주세요.

```bash
./tools/local/run.sh prepare
./tools/local/run.sh install-ai
./tools/local/run.sh infra  # Docker에서 PostgreSQL·Redis·SeaweedFS만 실행
```

로컬 BGE-M3를 선택했다면 `./tools/local/run.sh embedding`을 별도 터미널에서 실행합니다. 아래 서비스도 각각 새 터미널에서 실행합니다.

```bash
./tools/local/run.sh backend
./tools/local/run.sh ai
./tools/local/run.sh worker
./tools/local/run.sh frontend
```

PostgreSQL·Redis·S3를 직접 준비하는 경우 개발용 PostgreSQL 17에 pgvector를 설치하고, **빈 로컬 DB에서만** [초기 스키마](services/backend-api/src/main/resources/schema.sql)를 실행합니다. 포트, S3 버킷, 로컬 연결 값은 [서비스별 실행 안내](tools/local/README.md)를 참고하세요.

## 환경변수와 모델

설정 파일은 `tools/local/.env` 한 곳입니다. 제출 ZIP에는 로컬 기본값이 들어 있고 키 입력란이 비어 있는 `.env`가 포함됩니다. `OPENAI_API_KEY`를 여기에 채우거나 첫 실행에서 입력할 수 있습니다. Git에서 받은 경우에는 [템플릿](tools/local/.env.example)을 복사하거나 실행 스크립트로 생성합니다.

| 설정                                         | 입력 방법                                                                                           |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `OPENAI_API_KEY`                           | 질문 생성·평가용 키를 로컬에서 입력합니다.                                                         |
| `DEEPGRAM_API_KEY`, `ELEVENLABS_API_KEY` | 선택 항목입니다. 비워 두면 각각 SenseVoice, OpenAI TTS를 사용합니다.                                |
| `EMBEDDING_MODE`                           | `local`은 이 PC에서 BGE-M3를 구동합니다. `remote`는 접근 가능한 HTTPS 주소와 토큰을 입력합니다. |
| JWT·콜백 토큰·시드 비밀번호                | 스크립트가 비어 있는 값을 로컬에서 생성합니다.                                                      |

음성 모델은 `tools/local/voice/`에 내려받습니다. Docker는 그 폴더를 컨테이너의 `/models/voice`에 연결하고, 직접 실행은 호스트 경로를 그대로 사용합니다. 로컬 BGE-M3 가중치(약 2GB)는 Docker 모델 캐시 볼륨 또는 직접 실행의 `tools/local/.runtime/huggingface/`에 처음 한 번 내려받습니다. 로컬 실행에는 Kubernetes PVC나 EFS가 필요 없습니다.

## 첫 실행 확인

1. 로컬 계정으로 로그인하고 텍스트가 포함된 RFP와 제안서를 올립니다.
2. 분석을 시작하고 제안에 **심사 시작**이 나타나는지 확인합니다.
3. 마이크를 확인한 뒤 질문에 음성으로 답하고, 회차를 종료합니다.
4. 평가 보고서에서 답변과 피드백을 확인합니다.

첫 의존성 설치와 모델 준비에는 시간이 걸릴 수 있습니다. [포트와 로그 확인 방법](tools/local/README.md) · [AI 모델 안내](services/ai-server/poc-realtime-qna/VOICE_MODELS.md)
