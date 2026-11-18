# ai-server (PT쌤 AI FastAPI 서버) — AWS 환경 테스트용

박준형 개인 저장소(`ai-presentation-qna-coach`의 `poc-realtime-qna`)에 있는 AI 서버를 AWS 환경에서 따로 시험해 보려고 옮겨 둔 브랜치입니다.
`services/backend-api` 등 다른 서비스와 배포 설정(`deploy/`, `.github/`)은 건드리지 않았습니다.

- 원본: `ai-presentation-qna-coach` 브랜치 `feat/v11-ui-async-judging` 388dcd2 (11.18 시안 반영)
- 구성: FastAPI + LangGraph, BGE-M3 임베딩, faster-whisper 최종 STT, MariaDB/SQLite, Redis
- 폴더 구조는 원본과 같게 유지합니다(코드가 `../docs/*.json` 을 상대경로로 찾음).
  - `poc-realtime-qna/` 서버 코드 · 테스트 · `pyproject.toml` · `uv.lock`
  - `docs/` 서버가 읽는 계약 · 심사위원 페르소나 JSON
  - `Dockerfile` 이 폴더를 빌드 컨텍스트로 쓰는 이미지(`_build-image.yaml` 규칙과 같음)

## 빌드 · 실행

```bash
docker build --platform linux/amd64 -t ai-server services/ai-server
docker run --env-file poc-realtime-qna/.env -p 8000:8000 \
  -v ai-data:/data -v hf-cache:/models/huggingface ai-server
# 확인: http://localhost:8000/ai-lab , API 는 /api/* (또는 /ptssam-api/*)
```

- 환경변수 목록은 `poc-realtime-qna/.env.example` 을 참고하세요. `.env` 는 커밋하지 않습니다.
- 모델 가중치(BGE-M3 약 5.7GB, whisper 약 1.6GB)는 이미지에 없습니다. 처음 실행 때 `HF_HOME` 볼륨으로 내려받습니다.
- 음성 회차용 모델(sensevoice, zipformer, smart-turn)은 `poc-realtime-qna/models/voice` 에 둡니다. `VOICE_MODELS.md` 참고.
- 메모리: CPU 추론 기준 약 3~7Gi.
- 이 브랜치에 push 해도 CI는 돌지 않습니다(`build-backend-api.yaml` 은 master 의 backend-api 변경에만 반응).
