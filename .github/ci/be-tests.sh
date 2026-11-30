#!/usr/bin/env bash
# BE 테스트: 임시 pgvector·Redis 컨테이너와 JDK 21 컨테이너가 한 네트워크 공간(localhost)을 같이 쓰게 띄워 ./gradlew test.
#   사용: .github/ci/be-tests.sh
# - 테스트 설정(application-test.properties)이 localhost:5432 / localhost:6379 를 보므로 컨테이너 네트워크를 공유한다.
# - Gradle 캐시는 도커 볼륨(ptsd-ci-gradle)에 둔다. 끝나면 DB·Redis 컨테이너는 지운다.
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
NAME="ptsd-ci-be-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-0}"
PG_PASSWORD="ci-$(date +%s)"   # 컨테이너 밖으로 나가지 않는 일회용 값
cleanup() { docker rm -f "$NAME-redis" "$NAME-pg" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

docker run -d --name "$NAME-pg" -e POSTGRES_USER=ptssam -e POSTGRES_PASSWORD="$PG_PASSWORD" -e POSTGRES_DB=ptssam_test \
  pgvector/pgvector:pg16 >/dev/null
docker run -d --name "$NAME-redis" --network "container:$NAME-pg" redis:7-alpine >/dev/null
# 초기화 중에는 임시 서버가 소켓으로만 열린다 → TCP(127.0.0.1)로 실제 쿼리가 될 때까지 기다린다
ready=false
for _ in $(seq 1 90); do
  if docker exec -e PGPASSWORD="$PG_PASSWORD" "$NAME-pg" psql -h 127.0.0.1 -U ptssam -d ptssam_test -qtAc 'SELECT 1' >/dev/null 2>&1; then
    ready=true; break
  fi
  sleep 1
done
[ "$ready" = true ] || { echo "::error::테스트 DB 가 90초 안에 뜨지 않았습니다"; docker logs "$NAME-pg" | tail -20; exit 1; }
docker exec -e PGPASSWORD="$PG_PASSWORD" "$NAME-pg" psql -h 127.0.0.1 -U ptssam -d ptssam_test -qc 'CREATE EXTENSION IF NOT EXISTS vector' >/dev/null

status=0
docker run --rm --network "container:$NAME-pg" \
  -v "$ROOT/services/backend-api:/src" -w /src -v ptsd-ci-gradle:/root/.gradle \
  -e PTSSAM_TEST_DB_PORT=5432 -e SPRING_R2DBC_USERNAME=ptssam -e SPRING_R2DBC_PASSWORD="$PG_PASSWORD" \
  eclipse-temurin:21-jdk ./gradlew test --no-daemon --console=plain -q || status=$?

# 결과 요약 (실패한 테스트 이름)
python3 - "$ROOT/services/backend-api/build/test-results/test" <<'PY' || true
import glob, re, sys
t = f = e = s = 0; bad = []
for path in glob.glob(sys.argv[1] + '/*.xml'):
    head = open(path, encoding='utf-8').read(4000)
    m = re.search(r'tests="(\d+)" skipped="(\d+)" failures="(\d+)" errors="(\d+)"', head)
    if not m:
        continue
    a, b, c, d = map(int, m.groups()); t += a; s += b; f += c; e += d
    if c or d:
        bad.append(re.search(r'testsuite name="([^"]+)"', head).group(1))
print(f'BE 테스트: {t}건, 건너뜀 {s}, 실패 {f}, 오류 {e}')
for name in bad:
    print(f'::error::실패: {name}')
PY
exit $status
