# Session 테스트용 더미 서버

## 실행

1. PostgreSQL, Redis, 백엔드를 띄운다. 백엔드는 `ACTIVE=local`과 `spring.sql.init.mode=always`로 실행한다. [백엔드 로컬 설정](../../services/backend-api/readme.md#로컬-db-sql-초기화)
2. `ai/`에서 Python 3.11 또는 3.12 가상 환경을 켜고 실행한다.

   ```bash
   python -m pip install -r requirements.txt
   hf download Systran/faster-whisper-small --local-dir ~/models/ptssam-whisper-small
   STT_MODEL_PATH="$HOME/models/ptssam-whisper-small" python app.py
   ```

   PowerShell에서는 `$env:STT_MODEL_PATH = "$HOME/models/ptssam-whisper-small"`을 설정하고 `python app.py`를 실행한다.
3. `frontend/`에서 실행한 뒤 브라우저로 접속한다. [더미 FE](http://localhost:5173)

   ```bash
   npm ci
   npm run dev
   ```

## 확인사항

- `session01@example.invalid` / `Test1234!` / 프로젝트 ID `1`을 입력한다.
- 30초 이하의 한국어 WAV를 고르고 **음성 테스트 시작**을 누른다.
- 화면에 인식 문장과 응답 시간이 나오는지 확인한다.
