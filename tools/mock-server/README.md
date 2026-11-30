# Session 테스트용 더미 서버

## 실행

Docker Desktop을 실행하고 `tools/mock-server/`에서 PostgreSQL, Redis, AI, FE를 띄운다.

```bash
docker compose up -d --build
docker compose ps
```

기본 호스트 포트는 PostgreSQL `5432`, Redis `6379`다. 포트를 바꾸려면 이 폴더의 `.env`에 `PTSSAM_POSTGRES_PORT`, `PTSSAM_REDIS_PORT`를 지정하고 백엔드에도 같은 포트를 넣는다.

백엔드의 `application-local.properties`에 Compose 접속 정보를 넣고 IntelliJ에서 `ACTIVE=local`로 실행한다. [백엔드 실행 옵션](../../services/backend-api/readme.md#로컬-실행)

```properties
spring.r2dbc.url=r2dbc:postgresql://localhost:5432/ptssam_ws_local
spring.r2dbc.username=ptssam
spring.r2dbc.password=ptssam-local-only
spring.data.redis.host=localhost
spring.data.redis.port=6379
spring.sql.init.mode=always
```

DB 이름이나 비밀번호를 바꿔 새 DB를 초기화하려면 `.env`에 `PTSSAM_POSTGRES_DB`, `PTSSAM_POSTGRES_PASSWORD`와 새 `PTSSAM_POSTGRES_VOLUME` 이름을 지정한다. 기존 볼륨은 기존 DB 설정을 유지한다.

`always`를 켜면 서버 시작 때마다 테스트 DB를 초기화하고 시드 데이터를 넣는다. AI는 첫 실행에 STT 모델을 받고 Docker 볼륨에 저장한다. 다운로드 진행은 `docker compose logs -f ai`로 본다.

## 확인사항

- [더미 FE](http://localhost:5173)에서 `session01@example.invalid` / `Test1234!` / 프로젝트 ID `1`을 입력한다.
- **마이크 테스트 시작**을 누르고 브라우저에서 마이크를 허용한다. **마이크 전송 중**이 뜨면 말하고 **말하기 종료**를 누른다. 30초가 되면 자동으로 전송을 끝낸다.
- 말하는 동안 **실시간 전사**가 갱신되고, 종료 후 **최종 전사**와 응답 시간이 표시된다. WAV 파일로 확인하려면 입력 방식을 **WAV 파일**로 바꾼다.
- **AI 응답 방식**에서 **STT + 음성 되듣기**를 선택하면 AI가 한국어 전사를 음성으로 보내고 브라우저가 바로 재생한다. 두 번 연속 일치한 단어를 먼저 읽고, 종료하면 남은 전사를 읽는다. 마이크 테스트 중 재생음이 다시 들어가는 것을 줄이려면 이어폰을 사용한다.
