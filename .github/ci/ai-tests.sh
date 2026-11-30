#!/usr/bin/env bash
# AI 서버 테스트: 이미지(ECR 에서 받았거나 러너에서 빌드한 것)의 가상환경 위에 PR 코드를 올려 pytest 를 돌린다.
#   사용: .github/ci/ai-tests.sh <이미지> [플랫폼, 예: linux/amd64]
# - 이미지에는 운영 의존성만 있어서 dev 그룹(pytest·moto)을 uv.lock 버전 그대로 컨테이너 안에서만 설치한다.
# - 실패한 테스트는 한 번만 다시 돌린다(전체 실행 때만 가끔 실패하는 테스트가 있음). 다시 돌려도 실패하면 실패.
# - 비밀값·AWS 자격 증명은 컨테이너에 넘기지 않는다.
set -euo pipefail
IMAGE="${1:?이미지를 지정하세요}"
PLATFORM="${2:-}"
ROOT="$(git rev-parse --show-toplevel)"

docker run --rm ${PLATFORM:+--platform "$PLATFORM"} -u 0 \
  -v "$ROOT/services/ai-server:/ci" -w /ci/poc-realtime-qna \
  -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp/ci-home -e LANGSMITH_TRACING=false -e HF_HUB_OFFLINE=1 \
  -e PTSSAM_LAB_DB_PATH=/tmp/ci/ai-lab.sqlite3 -e PTSSAM_JOB_DB_PATH=/tmp/ci/document-jobs.sqlite3 \
  -e PTSSAM_VECTOR_DB_PATH=/tmp/ci/vectors.sqlite3 -e PTSSAM_DATA_DIR=/tmp/ci/files \
  --entrypoint sh "$IMAGE" -c '
set -eu
PY=/app/poc-realtime-qna/.venv/bin/python
mkdir -p /tmp/ci /tmp/ci-home
uv export --frozen --only-group dev --no-hashes --no-emit-project --project . -q > /tmp/ci/dev-requirements.txt
uv pip install --python "$PY" -q -r /tmp/ci/dev-requirements.txt
OPTS="-q -o cache_dir=/tmp/ci/pytest-cache"
if "$PY" -m pytest $OPTS tests; then exit 0; fi
echo "::warning::실패한 테스트만 한 번 다시 실행합니다"
"$PY" -m pytest $OPTS --last-failed --last-failed-no-failures none tests
'
