# PT쌤

**제안서에 쓴 숫자와 판단 근거를 말로 설명해 보는 모의 심사입니다.**

RFP와 제안서를 올리면 AI 심사위원이 자료에서 확인할 부분을 찾아 질문합니다. 마이크로 답변하고, 끝난 뒤에는 질문별 녹음과 피드백을 다시 볼 수 있습니다.

[화면으로 보기](#화면으로-보기) · [로컬 실행](#로컬-실행) · [코드 구성](#코드-구성)

![실제 심사 화면에서 재무 위원이 질문한 뒤 답변 마이크가 켜지는 모습](docs/readme/live-qna.gif)

*PT쌤 도입 제안을 올려 진행한 실제 연습 회차입니다. 외부 전사 서비스에 드는 비용을 어떻게 산정했는지 묻고 답하는 장면입니다.*

## 화면으로 보기

### 1. 심사에 쓸 자료를 올립니다

RFP와 제안서를 필수로 등록하고, 예상 Q&A와 발표 슬라이드 같은 참고자료도 함께 넣을 수 있습니다. 파일을 읽어 질문에 인용할 문서 근거를 준비합니다. 홈에서 준비 진행률과 문제가 생긴 파일을 확인할 수 있습니다.

### 2. 위원을 고르고 답변합니다

재무 위원은 비용 산정 근거를, 기술 위원은 요구사항을 어떻게 충족하는지 묻습니다. **연습 모드**에서는 답해 보고 싶은 분야의 위원만 고를 수 있고, **실전 모드**에서는 구성한 위원 전원이 참여합니다. 답변에 따라 꼬리질문이 붙거나 위원이 중간에 확인 질문을 할 수 있습니다. 회차는 일시정지했다가 이어갈 수 있습니다.

<p align="center">
  <a href="docs/readme/proposal-upload.webp"><img src="docs/readme/proposal-upload.webp" width="48%" alt="RFP, 제안서, 예상 Q&A, 참고자료가 나뉜 제안 등록 화면"></a>
  <a href="docs/readme/panel-selection.webp"><img src="docs/readme/panel-selection.webp" width="48%" alt="연습·실전 모드와 참여 심사위원을 고르는 화면"></a>
</p>

### 3. 다음 발표 전에 내 답변을 다시 봅니다

회차가 끝나면 **정확성·논리성·설득력·대응태도** 점수와 문항별 피드백이 남습니다. 녹음을 다시 듣고, 어떤 수치나 설명이 빠졌는지 모범 답안과 비교할 수 있습니다. 판단 근거가 연결된 항목에서는 인용 문서도 확인할 수 있습니다.

같은 제안으로 다시 연습하면 대시보드에서 회차별 점수와 질문을 비교할 수 있습니다. 실제 심사에서 받은 질문은 **현장데이터**에 쌓고, 이후 위원 설정에 연결할 수 있습니다.

<a href="docs/readme/question-feedback.webp"><img src="docs/readme/question-feedback.webp" alt="대시보드에서 실제 답변을 다시 듣고 피드백과 모범 답안을 보는 화면"></a>

<details>
<summary>회차 보고서 화면</summary>

질문별 피드백 외에도 RFP 평가 항목, 심사위원별 점수, 답변 시간과 끼어들기 횟수를 한 곳에서 볼 수 있습니다. 보고서는 PDF로 저장할 수 있습니다.

![회차 점수, RFP 평가 항목, 심사위원별 결과를 정리한 실제 보고서](docs/readme/round-report.webp)

</details>

## 코드 구성

| 구성 | 역할 |
| --- | --- |
| [웹 화면 · Vue 3](services/frontend/) | 제안 등록, 심사위원 선택, 마이크 연결, 회차 대시보드와 보고서를 보여줍니다. |
| [백엔드 · Java 21, Spring WebFlux](services/backend-api/) | 회원 인증과 제안·회차 상태를 관리합니다. AI 작업을 요청하고, 결과를 받아 저장합니다. |
| [AI API·파일 워커 · Python, FastAPI, Celery](services/ai-server/) | 파일을 읽고 BGE-M3로 검색 벡터를 만듭니다. 문서 근거로 질문을 준비하고, 회차 중에는 음성 전사와 질문 음성을 처리합니다. |
| [저장소·큐](deploy/README.md) | PostgreSQL에는 업무 데이터와 pgvector 청크를, S3에는 원본 파일과 처리 결과를 저장합니다. Redis는 파일 작업 큐와 진행 상태 등에 사용합니다. |

문서는 파일 단위로 **파싱 → 임베딩 → DB 적재**를 거칩니다. 예를 들어 작은 RFP가 먼저 파싱되면 나머지 파일의 파싱을 기다리지 않고 임베딩을 시작합니다. 제출 자료가 준비되면 최초 위원 구성과 질문을 만들고, 질문까지 준비된 제안에서 심사를 시작할 수 있습니다.

음성 회차는 브라우저에서 백엔드를 거쳐 AI 서버까지 WebSocket으로 연결합니다. 발표자는 위원의 질문을 듣고, 답변이 끝나면 다음 질문이나 꼬리질문을 받습니다.

## 로컬 실행

### Docker로 실행

Docker와 Compose 플러그인이 필요합니다. 처음에는 이미지와 모델을 내려받으므로 인터넷 연결이 필요합니다. JDK·Node·Python은 컨테이너에서 실행합니다.

```bash
./tools/local/up.sh
```

첫 실행에서 **이 PC에서 BGE-M3 실행** 또는 **원격 BGE-M3 서버 연결**을 고릅니다. 로컬 BGE-M3를 선택해도 위원·질문 생성과 평가에는 OpenAI 키가 필요합니다. 스크립트가 준비를 마치면 터미널에 표시된 웹 주소를 엽니다. 기본 포트는 `5173`이며, 사용 중이면 빈 포트를 선택합니다.

| 로컬 계정 | 초기 비밀번호를 확인할 곳 |
| --- | --- |
| `user1@ptsd.demo` | `tools/local/.env`의 `DEV_SEED_PASSWORD` |
| `admin1@ptsd.demo` | `tools/local/.env`의 `DEV_SEED_ADMIN_PASSWORD` |

로그인 후 텍스트가 들어 있는 RFP와 제안서를 등록합니다. **심사 시작**이 나타나면 장치 점검을 마치고 마이크로 답변해 보세요. 회차를 종료한 뒤 **보고서 보기**에서 해당 답변을 확인할 수 있습니다.

<details>
<summary>Windows에서 처음 실행하기</summary>

1. 관리자 PowerShell에서 `wsl --install -d Ubuntu`를 실행합니다. 재부팅 후 Ubuntu를 열어 초기 사용자 계정을 만듭니다. [Microsoft WSL 설치 안내](https://learn.microsoft.com/ko-kr/windows/wsl/install)
2. Docker Desktop을 설치하고 **Use the WSL 2 based engine**을 켭니다. **Resources → WSL Integration**에서 Ubuntu를 선택한 뒤 Ubuntu 터미널에서 `docker compose version`으로 연결을 확인합니다. [Docker Desktop WSL 안내](https://docs.docker.com/desktop/features/wsl/)
3. ZIP으로 받았다면 Ubuntu의 홈 디렉터리에 풉니다. 경로의 Windows 사용자명과 ZIP 파일명은 받은 파일에 맞게 바꿉니다.

   ```bash
   sudo apt update && sudo apt install -y unzip curl
   mkdir -p ~/ptssam-submission
   unzip "/mnt/c/Users/<Windows 사용자명>/Downloads/<ZIP 파일명>.zip" -d ~/ptssam-submission
   cd ~/ptssam-submission/PTSD
   bash tools/local/up.sh
   ```

4. 준비가 끝나면 스크립트가 출력한 주소를 Windows 브라우저에서 엽니다.

</details>

```bash
./tools/local/up.sh --reconfigure  # 임베딩 서버 또는 API 키 변경
./tools/local/up.sh --only fe      # 프론트엔드만 다시 빌드
./tools/local/down.sh             # 데이터 볼륨을 남기고 종료
```

### 서비스별로 직접 실행

JDK 21, Node 22, Python 3.12, uv가 필요합니다. 로컬 음성에는 ffmpeg, 구형 DOC·PPT 변환에는 LibreOffice를 사용합니다. 이 방식은 Linux 또는 Apple Silicon macOS 14 이상을 기준으로 합니다. Intel Mac에서는 Docker로 실행하세요.

```bash
./tools/local/run.sh prepare
./tools/local/run.sh install-ai
./tools/local/run.sh infra
```

`infra`는 PostgreSQL·Redis·SeaweedFS만 Docker로 띄웁니다. 로컬 BGE-M3를 선택했다면 `./tools/local/run.sh embedding`을 새 터미널에서 먼저 실행합니다. 다음 명령도 서비스별로 터미널을 나눠 실행합니다.

```bash
./tools/local/run.sh backend
./tools/local/run.sh ai
./tools/local/run.sh worker
./tools/local/run.sh frontend
```

스토리지까지 직접 띄우려면 PostgreSQL 17에 pgvector를 설치하고, 빈 개발 DB에 [초기 스키마](services/backend-api/src/main/resources/schema.sql)를 적용합니다. 포트, 환경변수, 로그 확인 방법은 [서비스별 실행 안내](tools/local/README.md)에 있습니다.

### 환경변수와 모델

로컬 설정 파일은 `tools/local/.env`입니다. 제출 ZIP으로 받은 경우 포함된 파일에 키를 넣습니다. Git에서 받은 경우에는 실행 스크립트로 만들거나 [템플릿](tools/local/.env.example)을 복사해 채울 수 있습니다.

| 설정 | 쓰임새 |
| --- | --- |
| `OPENAI_API_KEY` | 위원·질문 생성과 평가에 사용합니다. |
| `DEEPGRAM_API_KEY` | 실시간 음성 전사에 사용합니다. 비어 있으면 로컬 SenseVoice를 선택합니다. |
| `ELEVENLABS_API_KEY` | 심사위원 질문 음성에 사용합니다. 비어 있으면 OpenAI TTS를 선택합니다. |
| `EMBEDDING_MODE` | `local`은 이 PC에서 BGE-M3를 띄웁니다. `remote`에는 서버의 HTTPS 기본 주소와 토큰이 필요합니다. |

JWT·작업 콜백 토큰·로컬 계정 비밀번호는 비어 있을 때 실행 스크립트가 생성합니다. 음성 모델은 `tools/local/voice/`에 내려받고, 로컬 BGE-M3 모델은 Docker 캐시 볼륨 또는 직접 실행 경로 `tools/local/.runtime/huggingface/`에 저장합니다. [음성 모델 안내](services/ai-server/poc-realtime-qna/VOICE_MODELS.md)
