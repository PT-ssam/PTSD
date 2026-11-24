#!/usr/bin/env bash
# T16 — duplicate / concurrent / stale AI→BE result callbacks must be idempotent (one result, no double insert).
#
# Usage (from a host that can reach the BE, e.g. kubectl port-forward svc/backend-api 8080:8080):
#   BE_BASE=http://localhost:8080 BE_TOKEN=... ./tools/verify/dup_callback.sh persona-generation-jobs <jobId> result.json
#   KIND: persona-generation-jobs | file-parsing-jobs | file-embedding-jobs | document-jobs
#   result.json: the exact body the AI would send (persona: {attemptNo, status, basePromptVersion, personas[...]})
#
# BE_TOKEN = the internal dispatch token (same value the AI uses for callbacks). Read it from the cluster Secret
# yourself; this script never prints it. Header name defaults to Authorization: Bearer (override BE_AUTH_HEADER).
#
# Expected (DB v2.05/2.07): 1st → 2xx; 2nd identical → 2xx (or 409) and ignored; 2 concurrent → exactly one applied;
# stale attemptNo (attemptNo-1) → rejected/ignored. Then check in the BE DB (원종현):
#   SELECT status, attempt_no FROM persona_generation_jobs WHERE id = '<jobId>';           -- SUCCEEDED once
#   SELECT persona_id, count(*) FROM questions WHERE persona_id IN (...) GROUP BY 1;        -- not doubled
set -euo pipefail

KIND=${1:?kind}; JOB=${2:?jobId}; BODY=${3:?result json file}
: "${BE_BASE:?set BE_BASE}"; : "${BE_TOKEN:?set BE_TOKEN}"
HEADER=${BE_AUTH_HEADER:-Authorization}
VALUE=$([ "$HEADER" = "Authorization" ] && echo "Bearer ${BE_TOKEN}" || echo "${BE_TOKEN}")
URL="${BE_BASE%/}/api/internal/${KIND}/${JOB}/result"

post() {  # $1 = label, $2 = body file
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$URL" -H "Content-Type: application/json" -H "${HEADER}: ${VALUE}" --data-binary "@$2")
  printf '%-22s %s\n' "$1" "$code"
}

echo "target: $URL"
post "1st"            "$BODY"
post "2nd (identical)" "$BODY"
post "concurrent A" "$BODY" & post "concurrent B" "$BODY" & wait

if command -v python3 >/dev/null && python3 -c "import json,sys; sys.exit(0 if 'attemptNo' in json.load(open('$BODY')) else 1)" 2>/dev/null; then
  STALE=$(mktemp)
  python3 - "$BODY" "$STALE" <<'EOF'
import json, sys
body = json.load(open(sys.argv[1]))
body['attemptNo'] = max(1, int(body['attemptNo']) - 1)
json.dump(body, open(sys.argv[2], 'w'), ensure_ascii=False)
EOF
  post "stale attemptNo" "$STALE"
  rm -f "$STALE"
fi
echo "now verify the DB rows (see header) and record the result as T16 in the 결함조치결과서."
