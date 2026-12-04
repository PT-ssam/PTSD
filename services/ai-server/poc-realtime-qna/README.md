# poc-realtime-qna — PT쌤 AI 서버 파이썬 프로젝트

설명·실행 방법·코드 지도는 상위 [`services/ai-server/README.md`](../README.md)에 있습니다.

```bash
uv sync --extra file-jobs --extra voice-lab --extra parser
uv run --no-sync python -m pytest -q          # 테스트
uv run --no-sync python -m src.run_service    # AI 서버(환경변수는 .env.example 참고)
```

폴더 이름은 초기 PoC 저장소에서 옮겨 올 때의 이름입니다. 배포 설정이 이 경로를 쓰므로 바꾸지 않았고, 초기 PoC 코드는 12/04에 정리했습니다.
