# ---------- 1단계: 빌드 ----------
FROM eclipse-temurin:21-jdk-noble AS build

WORKDIR /src

# Gradle 설정을 먼저 복사해 Docker 캐시 활용
COPY gradlew settings.gradle build.gradle ./
COPY gradle ./gradle

RUN chmod +x gradlew \
    && ./gradlew dependencies --no-daemon > /dev/null

# 애플리케이션 빌드 및 레이어 추출
COPY src ./src

RUN ./gradlew bootJar -x test --no-daemon \
    && cp build/libs/*.jar application.jar \
    && java -Djarmode=tools -jar application.jar extract \
        --layers --destination extracted


# ---------- 2단계: 실행 ----------
FROM eclipse-temurin:21-jre-noble

# root가 아닌 사용자로 실행
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home app

WORKDIR /app

# 변경 빈도가 낮은 레이어부터 복사
COPY --from=build --chown=app:app /src/extracted/dependencies/ ./
COPY --from=build --chown=app:app /src/extracted/spring-boot-loader/ ./
COPY --from=build --chown=app:app /src/extracted/snapshot-dependencies/ ./
COPY --from=build --chown=app:app /src/extracted/application/ ./

USER 10001

EXPOSE 8080

ENTRYPOINT ["java", "-jar", "application.jar"]