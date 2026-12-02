# PT쌤 로컬 풀스택 실행 환경 (`tools/mock-server`)

팀원 각자의 PC에서 **FE + BE + AI + File Worker + PostgreSQL(pgvector) + Redis + S3(SeaweedFS)** 전체를 한 번에 띄워 테스트하기 위한 로컬 Docker Compose 환경입니다.

## 빠른 시작

```bash
cd tools/mock-server
./up.sh
```

최초 실행 시 자동으로 수행되는 작업:
1. **대화형 `.env` 생성**: `OPENAI_API_KEY`(필수), `DEEPGRAM_API_KEY`(선택), `ELEVENLABS_API_KEY`(선택), 외부 임베딩 URL/토큰을 입력받고 내부 JWT/콜백 토큰은 랜덤 자동 생성(`.env`는 `.gitignore` 처리).
2. **포트 충돌 자동 회피**: 기본 포트(`5173`, `8080`, `5001`, `5432`, `6379`, `8333`, `8888`)가 다른 프로세스에 점유돼 있으면 빈 포트로 자동 증가시켜 바인딩하고 `WS_ALLOWED_ORIGIN`까지 동기화.
3. **음성 모델 자동 다운로드**: `voice/silero_vad.onnx`, `voice/smart-turn/smart-turn-v3.2-cpu.onnx`, `voice/namo-korean/`(Namo 턴 판정 `model_quant.onnx`·`tokenizer.json`, ~135MB) 최초 1회 다운로드 (`DEEPGRAM_API_KEY` 미입력 시 SenseVoice 로컬 STT 모델도 자동 다운로드). Namo 다운로드에 실패하면 턴 판정은 Smart Turn으로 동작하고 다음 실행 때 다시 받습니다.
4. **BE / FE 빌드 및 기동**: `backend-api` JAR·`frontend` `dist` 빌드 후 8개 컨테이너 기동 (`ai-server/poc-realtime-qna/src`는 핫마운트).

## 자주 쓰는 옵션

```bash
./up.sh --changed       # 직전 기동 이후 git 변경분 기준 바뀐 서비스(FE/BE/AI)만 빌드·재기동
./up.sh --only fe       # 프론트엔드만 빌드·반영 (be, ai, ai-api, worker 조합 가능: --only be,ai)
./up.sh --no-build      # BE/FE 재빌드 생략, 컨테이너만 빠르게 재기동
./up.sh --reconfigure   # API 키·임베딩 설정 다시 입력
./up.sh --build-ai      # AI Docker 이미지 강제 재빌드 (pyproject.toml 변경 시)
./up.sh --reset-db      # DB/S3/Redis 볼륨 초기화 후 재기동

./down.sh               # 컨테이너 종료 (DB·업로드 파일 유지)
./down.sh --clean       # 볼륨까지 전부 삭제
```

## 기본 정책
- **임베딩**: 외부 원격 임베딩(`FILE_EMBEDDING_PROVIDER=remote`) 기본 사용 (로컬 PC에 2GB BGE-M3 모델 불필요).
- **턴 판정**: `voice/namo-korean/`이 있고 Deepgram 실시간 전사가 열린 턴은 Namo(전사 글자 기준), 아니면 Smart Turn(음성 기준). `PTSSAM_TURN_MODEL=smart-turn`이면 Smart Turn 고정.
- **음성 TTS/STT**: `ELEVENLABS_API_KEY` 입력 시 ElevenLabs v4 Turbo(미입력 시 OpenAI TTS 자동 폴백), `DEEPGRAM_API_KEY` 입력 시 Deepgram(미입력 시 로컬 SenseVoice 자동 폴백).
- **주의**: `.env` 파일은 절대 커밋하지 마세요.
