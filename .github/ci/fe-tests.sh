#!/usr/bin/env bash
# FE 테스트: Node 22 컨테이너에서 npm ci 후 node --test.
#   사용: .github/ci/fe-tests.sh
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
docker run --rm -v "$ROOT/services/frontend:/src" -w /src -v ptsd-ci-npm:/root/.npm node:22-bookworm-slim \
  sh -c 'npm ci --no-audit --no-fund --loglevel=error && node --test tests/*.test.js'
