
# Backend API

Spring WebFlux 기반 백엔드 서버.

## 실행 환경

- Java 21
- PostgreSQL

## 로컬 실행

1. PostgreSQL을 실행하고 사용할 데이터베이스를 준비한다.
2. `src/main/resources/application-local.properties` 파일을 만들고 접속 정보를 입력한다.

   ```properties
   spring.r2dbc.url=r2dbc:postgresql://localhost:5432/데이터베이스명
   spring.r2dbc.username=사용자명
   spring.r2dbc.password=비밀번호
   ```

3. 아래 BlockHound VM 옵션을 설정한 후 IntelliJ에서 `BackendApiApplication`을 실행한다. 터미널에서는 다음 명령어를 사용한다.

   ```bash
   JAVA_TOOL_OPTIONS='-XX:+AllowRedefinitionToAddDeleteMethods' ./gradlew bootRun
   ```

기본 프로필은 `local`, 서버 포트는 `8080`이다. 로컬 설정 파일은 Git에 포함되지 않는다.

## 로컬 DB SQL 초기화

로컬 서버 시작 시 SQL 초기화를 사용하려면 `application-local.properties`에 추가한다.

```properties
# 로컬 PostgreSQL에서 서버 시작 시 SQL 실행
spring.sql.init.mode=always

# SQL 경로를 변경할 때만 사용 (기본 경로: classpath:schema.sql)
# spring.sql.init.schema-locations=classpath:db/local/schema.sql
```

현재 `src/main/resources/schema.sql`은 서버가 시작될 때 `users` 테이블을 삭제하고 다시 만든다. **기존 사용자 데이터가 삭제되므로 개인 로컬 개발용 DB에서만 사용한다.**

`local` 프로필로 Spring 컨텍스트를 실행하는 테스트에서도 초기화가 실행될 수 있으므로 별도 테스트 DB를 사용하거나 테스트에서 `spring.sql.init.mode=never`로 끈다. 배포 환경에는 이 설정을 적용하지 않는다.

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

- `application.properties`: Git에 올리는 공통 설정. DB 접속 정보는 `DB_URL`, `DB_USERNAME`, `DB_PASSWORD` 환경변수로 받는다.
- `application-local.properties`: 각자 만드는 로컬 설정. `local` 프로필에서는 이 파일에 입력한 DB 설정이 공통 설정보다 우선한다.
- 프로필은 `ACTIVE` 환경변수로 선택한다. 설정하지 않으면 `local`을 사용한다.
- Kubernetes 배포 시 `ACTIVE`와 DB 접속 정보를 환경변수로 주입한다. 일반 설정은 ConfigMap, 비밀번호 등 민감한 값은 Secret을 사용한다.
- `application-dev.properties` 등 프로필별 설정 파일도 Git에서 제외된다. 필요한 설정은 배포 환경에서 별도로 제공한다.
