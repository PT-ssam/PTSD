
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

## BlockHound VM 옵션

`local` 프로필에서 BlockHound를 사용하므로 Java 21 실행 시 다음 JVM 옵션이 필요하다.

```text
-XX:+AllowRedefinitionToAddDeleteMethods
```

IntelliJ에서 `BackendApiApplication` 실행 설정의 **Edit Configurations → Modify options → Add VM options**를 선택하고 위 옵션을 입력한다. 실행 설정은 각자 설정한다.

Gradle 테스트에 필요한 JVM 옵션은 아직 빌드 설정에 추가되지 않았다. 테스트에서 `local` 프로필을 사용할 때는 아래처럼 실행할 수 있다.

```bash
JAVA_TOOL_OPTIONS='-XX:+AllowRedefinitionToAddDeleteMethods' ./gradlew test
```

DB 연결 과정에서 BlockHound 감지가 발생할 수 있어 실제 DB 기능 구현 후 다시 확인한다.

## 설정과 프로필

- `application.properties`: Git에 올리는 공통 설정. DB 접속 정보는 `DB_URL`, `DB_USERNAME`, `DB_PASSWORD` 환경변수로 받는다.
- `application-local.properties`: 각자 만드는 로컬 설정. `local` 프로필에서는 이 파일에 입력한 DB 설정이 공통 설정보다 우선한다.
- 프로필은 `ACTIVE` 환경변수로 선택한다. 설정하지 않으면 `local`을 사용한다.
- Kubernetes 배포 시 `ACTIVE`와 DB 접속 정보를 환경변수로 주입한다. 일반 설정은 ConfigMap, 비밀번호 등 민감한 값은 Secret을 사용한다.
- `application-dev.properties` 등 프로필별 설정 파일도 Git에서 제외된다. 필요한 설정은 배포 환경에서 별도로 제공한다.
