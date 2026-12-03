
# Backend API

Spring WebFlux 기반 백엔드 서버.

## 실행 환경

- Java 21
- PostgreSQL
- Redis

## 로컬 실행

1. pgvector가 설치된 PostgreSQL을 실행하고 사용할 데이터베이스를 준비한다. 스키마 초기화 계정에 확장 생성 권한이 필요하며, 권한이 제한된 환경에서는 DBA가 해당 DB에 `CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public`를 먼저 실행한다.
2. `src/main/resources/application-local.properties` 개인 설정이 있어야 한다. 기존 파일에 DB 접속 정보와 필요한 비밀값을 설정한다.

   ```properties
   spring.r2dbc.url=r2dbc:postgresql://localhost:5432/데이터베이스명
   spring.r2dbc.username=사용자명
   spring.r2dbc.password=비밀번호
   ```

3. 아래 BlockHound VM 옵션을 설정한 후 IntelliJ에서 `BackendApiApplication`을 실행한다. 터미널에서는 다음 명령어를 사용한다.

   ```bash
   SPRING_PROFILES_ACTIVE=local JAVA_TOOL_OPTIONS='-XX:+AllowRedefinitionToAddDeleteMethods' ./gradlew bootRun
   ```

프로필은 명시적으로 선택한다. 미지정 시 `local`로 전환하지 않는다. 서버 포트는 `8080`이고 개인 로컬 설정은 Git과 Docker 빌드에서 제외한다.

## 로컬 DB SQL 초기화

로컬 서버 시작 시 SQL 초기화를 사용하려면 `application-local.properties`에 추가한다.

```properties
# 로컬 PostgreSQL에서 서버 시작 시 SQL 실행
spring.sql.init.mode=always

# SQL 경로를 변경할 때만 사용 (기본 경로: classpath:schema.sql)
# spring.sql.init.schema-locations=classpath:db/local/schema.sql
```

`spring.sql.init.mode=always`를 켜면 시작 시 `schema.sql`이 테이블을 삭제하고 다시 만든다. **개인 로컬 DB에서만 사용한다.**

local·dev에서는 시작 시 없는 개발 계정과 테스트 프로젝트를 생성한다. test·prod에서는 자동 생성하지 않는다.

| 로그인 이메일 | 권한 | 테스트 프로젝트 |
| --- | --- | --- |
| `user1@ptsd.demo` | USER | 세션 테스트 프로젝트 1 |
| `user2@ptsd.demo` | USER | 세션 테스트 프로젝트 2 |
| `user3@ptsd.demo` | USER | 세션 테스트 프로젝트 3 |
| `admin1@ptsd.demo` | ADMIN | 없음 |

local 기본 비밀번호는 네 계정 모두 `Test1234!`다. dev는 `DEV_SEED_PASSWORD`(USER), `DEV_SEED_ADMIN_PASSWORD`(ADMIN)를 Secret으로 반드시 주입한다. 비밀번호는 8자 이상, UTF-8 72바이트 이하다. 기본값을 dev에 제공하지 않는다.

`DEV_SEED_ENABLED=false`로 자동 생성을 끌 수 있다. 기존 활성 계정은 비밀번호·권한을 바꾸지 않고, 새 USER를 생성할 때만 프로젝트를 하나 만든다. 단, `sql.init.mode=always`로 DB를 초기화했다면 기존 계정 자체가 삭제되므로 다시 생성된다. 프로젝트 ID는 응답/조회로 확인한다.

`local` 프로필로 Spring 컨텍스트를 실행하는 테스트에서도 초기화가 실행될 수 있으므로 별도 테스트 DB를 사용하거나 테스트에서 `spring.sql.init.mode=never`로 끈다. prod에서는 초기화를 끈다.

## BlockHound VM 옵션

`local` 프로필에서 BlockHound를 사용하므로 Java 21 실행 시 다음 JVM 옵션이 필요하다.

```text
-XX:+AllowRedefinitionToAddDeleteMethods
```

IntelliJ에서 `BackendApiApplication` 실행 설정의 **Edit Configurations → Modify options → Add VM options**를 선택하고 위 옵션을 입력한다. 실행 설정은 각자 설정한다.

Gradle 테스트에는 JVM 옵션이 설정되어 있으므로 아래 명령어로 실행한다.

```bash
./gradlew test
```

DB 연결 과정에서 BlockHound 감지가 발생할 수 있어 실제 DB 기능 구현 후 다시 확인한다.

### 테스트 DB

- PostgreSQL에 `ptssam_test` 데이터베이스를 미리 생성한다. 예: `CREATE DATABASE ptssam_test;`
- 테스트는 `localhost:5432/ptssam_test`에 연결하며, 계정과 비밀번호는 `application-local.properties`의 R2DBC 설정을 사용한다. 해당 계정에 테스트 DB 접속 및 테이블 생성·삭제 권한이 필요하다.
- 테스트 클래스는 `local`과 `test` 프로필을 함께 활성화한다. `local`에서 계정 정보와 BlockHound 설정을 읽고, `src/test/resources/application-test.properties`에서 테스트 DB 설정을 적용한다. 테스트 클래스의 `@TestPropertySource`는 이 설정을 일반 환경변수보다 우선 적용한다.
- 테스트용 Spring 컨텍스트가 시작될 때 `schema.sql`을 실행한다. 스크립트의 `DROP TABLE`은 `ptssam_test`의 데이터를 삭제하므로 이 DB에는 필요한 데이터를 저장하지 않는다.
- IntelliJ에서 `src/test/java`를 우클릭해 전체 테스트를 실행하거나 각 테스트 클래스를 따로 실행할 수 있다.
- CI에서도 동일한 테스트 DB와 접속 설정이 필요하다.

## 설정과 프로필

`SPRING_PROFILES_ACTIVE=dev` 또는 `prod`를 명시한다. 기존 `ACTIVE`도 지원하며, 둘 다 설정하면 `SPRING_PROFILES_ACTIVE`가 우선한다. 미지정 시 공통 설정만 사용하고 SQL 초기화는 꺼진다. 프로필은 하나만 선택한다(테스트의 `local,test` 조합 제외).

| 프로필 | SQL 초기화 | 설정 파일 |
| --- | --- | --- |
| 미지정 | `never` | `application.properties` |
| `dev` | `never` (Flyway) | 공유 `application-dev.properties` |
| `prod` | `never` | 공유 `application-prod.properties` |
| `local` | 개인 설정에 따름(공통 기본은 `never`) | 기존 개인 `application-local.properties` 필요 |

dev는 기존 DB를 보존하고 Flyway로 `db/migration`의 새 변경분을 기동 시 적용한다. 첫 전환 때 `schema.sql`을 기준으로 버전 0을 등록하고, Flyway 변경분은 `V001`부터 적용한다. [dev DB 전환 절차](../../deploy/README.md#dev-db-마이그레이션)를 참고한다. dev에는 위 개발 계정을 생성하고 prod 스키마는 배포 전에 별도로 적용한다.

운영처럼 Flyway를 비활성화한 환경에서는 채점 진행률을 제공하는 BE를 배포하기 전에 기존 DB에 [V013 평가 진행률 마이그레이션](src/main/resources/db/migration/V013__add_evaluation_job_progress.sql)을 적용한다.

dev에서는 PTSD-291의 `V013_291`보다 PTSD-289의 `V013`을 먼저 적용한다. 대상 DB에 `V013_291`을 먼저 적용했다면 아직 적용하지 않은 PTSD-289 마이그레이션을 대상 DB의 최신 적용 버전보다 높은 번호로 올린 뒤 배포한다.

DB(`DB_URL`, `DB_USERNAME`, `DB_PASSWORD`, dev의 `DB_JDBC_URL`), JWT(`JWT_SECRET`, `JWT_REFRESH_SECRET`), Redis(`REDIS_HOST`, `REDIS_PORT`) 값을 환경변수로 주입한다. 사용하는 기능의 토큰과 S3 설정도 환경변수로 전달한다. Kubernetes에서는 일반 설정은 ConfigMap, 비밀번호·서명키·토큰은 Secret으로 관리한다. dev/prod 파일만 Git과 Docker 빌드에 포함하고 개인 설정과 `.env`는 제외한다.

로그는 stdout으로 출력한다. 공통 root/Spring Security 레벨은 `INFO`, 시간 표시는 `Asia/Seoul`과 오프셋을 포함한 `yyyy-MM-dd'T'HH:mm:ss.SSSXXX`다. 시스템·JVM·DB 시간대는 바꾸지 않는다. 개인 설정이나 환경변수가 공통 로그 설정을 덮어쓸 수 있다.

인증 실패는 `SecurityFailureLog`에 메서드·경로·상태·사유를 한 번 기록한다. JWT, CSRF, WS 티켓/Origin, 내부 서비스 토큰 실패를 구분한다. 쿼리·인증 헤더·쿠키·본문은 기록하지 않는다. 클러스터에서는 `kubectl logs -f <파드명> -n <네임스페이스>`로 확인한다.

DB 없이 프로필 설정만 확인하려면 다음 테스트를 실행한다.

```bash
./gradlew test --tests com.ptssam.backendapi.config.ProfileConfigurationTest
```

## 프로젝트 분석 재시도

프로젝트 상세 조회 `GET /api/project/{projectId}`의 `canRetry`가 켜져 있으면 같은 상세의 `analysisAttempt`를 보낸다.

```http
POST /api/project/42/retry
Content-Type: application/json

{"analysisAttempt":1}
```

소유자 인증과 기존 CSRF 헤더·쿠키를 사용한다. 접수되면 `202`로 `data.projectId`, `data.status`, `data.analysisAttempt`를 반환한다. 같은 실패 회차로 다시 보내면 이미 시작한 회차를 돌려준다. 완료 상태라면 `200`, 재시도할 수 없는 상태나 오래된 회차는 `409`다. 프로젝트가 없거나 타인 소유·휴지통 상태면 `404`다.

원본 파일과 성공한 결과는 보존한다. 재파싱이 필요한 경우에만 해당 파일의 새 작업 ID 아래에 결과를 저장한다. 처리 상태는 기존 프로젝트 상세와 파일 목록으로 확인한다.

적재가 켜진 환경에서 제출 파일의 임베딩 결과가 크기 한도를 초과하면 상세의 `canRetry`는 `false`다. 같은 회차로 직접 호출하면 `409`를 반환한다. 이 경우 파일을 줄여 새 프로젝트에 제출한다.

`PROJECT_ANALYSIS_RETRY_ENABLED`는 기본 `false`다. 이때 상세의 `canRetry`는 `false`이고 요청은 `503`이다. V003을 적용한 뒤 AI API·파일 워커와 BE 파드를 모두 새 버전으로 교체하고 플래그를 켠다.

### 수동 재시도 배포 롤백

1. 모든 BE 파드에서 `PROJECT_ANALYSIS_RETRY_ENABLED=false`가 적용될 때까지 기다린다. 기존 BE·AI 워커는 계속 실행한다.
2. 레포 루트에서 운영 PostgreSQL 주 서버 접속 정보(`PTSSAM_PRIMARY_DB`)를 지정하고 아래 점검을 실행한다. 복제본에서는 점검이 실패한다. 파싱·임베딩·적재·초안과 **질문만 다시 만드는 작업**이 모두 끝나야 통과한다. 탈퇴 계정의 작업은 집계에서 제외한다.
3. 종료 코드가 0이면 구버전으로 교체한다. 실패 메시지에 남은 단계별 작업 수가 나오면 현재 버전에서 처리한 뒤 다시 점검한다.

초안·질문 작업이 `FAILED / AI_JOB_LOST`면 같은 시도의 늦은 결과를 받을 수 있어 점검이 실패한다. 실제 결과가 확정될 때까지 현재 버전의 워커를 유지한다.

```bash
psql -X --dbname="${PTSSAM_PRIMARY_DB:?운영 PostgreSQL 주 서버 접속 정보가 필요합니다}" -v ON_ERROR_STOP=1 -f services/backend-api/src/main/resources/db/maintenance/check-project-analysis-retry-drained.sql
```

청크 적재를 사용하지 않는 환경에서는 명령 앞에 `PGOPTIONS='-c ptssam.rollback_check_embedding_index=off'`를 붙인다.

## prod 최초 운영자 등록

`schema.sql` 기준 기존 회원과 신규 가입의 기본 역할은 `USER`다.

가입을 마친 운영자 본인의 사용자 ID를 확인한 뒤 권한이 있는 DB 계정으로 실행한다.

```sql
-- psql에서 실행한다.
\prompt '운영자 사용자 ID: ' admin_id
UPDATE users SET role = 'ADMIN', updated_at = CURRENT_TIMESTAMP
WHERE id = :'admin_id'::bigint AND deleted_at IS NULL AND role = 'USER'
RETURNING id, role;
```

## 비밀번호 변경

`PATCH /api/user/me/password`에 Bearer 액세스 토큰과 CSRF 쿠키·헤더를 보내고, JSON에 `currentPassword`와 `newPassword`를 넣는다. `204`를 받으면 프론트에서 액세스 토큰을 지우고 로그인 화면으로 이동한다.

`schema.sql`에 `users.auth_version`이 포함돼 있다. 모든 BE 파드를 새 버전으로 교체한 뒤 프론트에서 비밀번호 변경을 연다. 구버전 파드는 변경으로 무효화된 JWT의 인증 버전을 검사하지 않는다.

## 기존 DB를 유지하는 페르소나 작업 배포

1. dev는 `spring.sql.init.mode=never`로 기동하고 Flyway가 [재시도 스키마 변경](src/main/resources/db/migration/V002__recover_persona_dispatch_rejection.sql)을 적용한다. Flyway가 꺼진 환경은 기존 DB에 해당 SQL을 먼저 적용한다.
2. Flyway [V001](src/main/resources/db/migration/V001__repair_initial_persona_project_status.sql)은 최초 생성 성공 상태와 롤링 중 늦은 성공을 보정한다. 구버전에서 완료된 실패 상태를 보정하거나 Flyway를 쓰지 않는 환경은 롤링 교체 후 [프로젝트 상태 보정 SQL](src/main/resources/db/maintenance/reconcile-initial-persona-project-status.sql)을 실행한다.
3. 구버전으로 롤백하기 전에는 신버전에서 거절 작업 처리를 마친다. 휴지통 등에 남은 거절은 신버전의 처리 종료 뒤 아래 SQL로 확정하고, 프로젝트 상태 보정 SQL을 실행한다.

```sql
UPDATE persona_generation_jobs
SET status = 'FAILED', completed_at = CURRENT_TIMESTAMP,
    error_code = 'AI_DISPATCH_REJECTED', dispatch_rejection_retry_at = NULL
WHERE status = 'PENDING' AND dispatch_rejection_retry_at IS NOT NULL;
```

## Session WebSocket

로컬에서는 PostgreSQL과 Redis를 띄우고 `ACTIVE=local`로 백엔드를 실행한다. [로컬 DB SQL 초기화](#로컬-db-sql-초기화)를 켜면 시드 계정으로 접속을 확인할 수 있다.

| 환경 변수 | 로컬 기본값 |
| --- | --- |
| `WS_ALLOWED_ORIGIN` | `http://localhost:5173` |
| `WS_AI_URL` | `ws://127.0.0.1:5001/internal/ws/sessions` |

배포에서는 FE의 실제 Origin과 내부 AI WebSocket 주소를 각각 설정한다.

1. 로그인 후 `POST /api/sessions`에 `{"projectId":1}`을 보내 `data.sessionId`를 받는다. ID는 숫자를 담은 문자열이다.
2. `POST /api/ws/sessions/{sessionId}/ticket`에 빈 본문을 보내 `data.ticket`과 `data.expiresAt`을 받는다. 두 POST 요청에는 Bearer 토큰과 CSRF 헤더·쿠키가 필요하다.
3. 티켓을 받은 뒤 30초 안에 `ws://localhost:8080/api/ws/sessions/{sessionId}?ticket=...`에 연결한다. 브라우저는 자기 Origin을 자동으로 전송하고, Postman에서는 `Origin` 헤더를 `WS_ALLOWED_ORIGIN`과 같은 값으로 넣는다. 티켓은 한 번만 쓸 수 있다.

BE는 AI 연결이 열리면 아래 이벤트를 먼저 보낸다. 이후에는 FE와 AI 사이에서 JSON 텍스트와 바이너리 음성 프레임을 그대로 중계한다. 로컬 음성 테스트는 16 kHz 모노 PCM signed 16-bit little-endian을 사용한다. 20 ms 분량은 640바이트다.

```json
{"v":1,"type":"session.start","data":{"sessionId":"1"}}
```

BE가 AI 연결을 시작할 때 세션을 `IN_PROGRESS`로 바꾼다. 소켓이 닫히거나 AI 연결이 실패하면 `ENDED`로 기록한다. 다시 시작하려면 새 세션을 만든다.
