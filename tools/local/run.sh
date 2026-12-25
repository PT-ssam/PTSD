#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/runtime.sh"

usage() {
  printf '사용법: ./run.sh prepare [--reconfigure] | install-ai | infra | embedding | backend | ai | worker | frontend | logs [서비스]\n'
}

role="${1:---help}"
if [ "$role" = --help ] || [ "$role" = -h ]; then usage; exit 0; fi
if [ "$role" = prepare ]; then
  if [ "${2:-}" = --reconfigure ]; then RECONFIGURE=true; fi
  configure_env
  download_voice_models
  exit 0
fi
[ -f "$ENV_FILE" ] || { err "먼저 ./run.sh prepare를 실행해 주세요."; exit 1; }

case "$role" in
  install-ai)
    require_cmd uv
    mkdir -p "$RUNTIME_DIR"
    export UV_PROJECT_ENVIRONMENT="$RUNTIME_DIR/ai-venv"
    cd "$REPO_ROOT/services/ai-server/poc-realtime-qna"
    extras=(--extra file-jobs --extra parser --extra voice-lab)
    if [ "$(get_env_val EMBEDDING_MODE)" = local ]; then extras+=(--extra bge); fi
    if [ "$(uname -s)" != Linux ]; then
      exec uv sync --frozen --no-dev --python 3.12 "${extras[@]}"
    fi

    # Docker 빌드와 동일하게 Linux에서는 CPU용 PyTorch를 설치한다.
    req_dir="$(mktemp -d)"
    trap 'rm -rf "$req_dir"' EXIT
    uv export --frozen --no-dev --no-hashes --no-emit-project "${extras[@]}" > "$req_dir/locked.txt"
    awk '/^(torch|torchvision)==/ { print $1 }' "$req_dir/locked.txt" > "$req_dir/torch.txt"
    grep -vE '^(torch|triton|nvidia-|cuda-)' "$req_dir/locked.txt" > "$req_dir/cpu.txt"
    uv venv --allow-existing --python 3.12 "$UV_PROJECT_ENVIRONMENT"
    uv pip install --python "$UV_PROJECT_ENVIRONMENT/bin/python" --index-url https://download.pytorch.org/whl/cpu -r "$req_dir/torch.txt"
    uv pip install --python "$UV_PROJECT_ENVIRONMENT/bin/python" -r "$req_dir/cpu.txt"
    exit 0
    ;;
  logs)
    shift
    compose logs -f "$@"
    exit 0
    ;;
  infra)
    compose up -d --wait postgres redis s3 s3-browser
    exit 0
    ;;
  frontend)
    cd "$REPO_ROOT/services/frontend"
    [ -d node_modules ] || npm ci
    export API_PROXY_TARGET="http://127.0.0.1:$(config_value BACKEND_PORT 8080)"
    exec npm run dev -- --host localhost --strictPort --port "$(config_value FRONTEND_PORT 5173)"
    ;;
  backend|ai|worker|embedding) ;;
  *) usage >&2; exit 1 ;;
esac

for name in DOCUMENT_JOB_DISPATCH_TOKEN DOCUMENT_JOB_CALLBACK_TOKEN; do
  value="$(get_env_val "$name")"
  [ -n "$value" ] || { err "먼저 ./run.sh prepare로 내부 토큰을 생성해 주세요."; exit 1; }
  export "$name=$value"
done

unset AWS_SESSION_TOKEN AWS_PROFILE AWS_DEFAULT_PROFILE S3_PROFILE
export AWS_ACCESS_KEY_ID=ptssam-local AWS_SECRET_ACCESS_KEY=ptssam-local-storage
export AWS_EC2_METADATA_DISABLED=true
export AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED AWS_RESPONSE_CHECKSUM_VALIDATION=WHEN_REQUIRED
export AWS_ENDPOINT_URL_S3="http://127.0.0.1:$(config_value S3_PORT 8333)"
export S3_REGION=us-east-1 S3_BUCKET=ptssam-local-develop
export FILE_EMBEDDING_URL="$(embedding_url)" FILE_EMBEDDING_TOKEN="$(embedding_token)"
export FILE_EMBEDDING_PROVIDER=remote
export PTSSAM_BE_BASE_URL="http://127.0.0.1:$(config_value BACKEND_PORT 8080)"

if [ "$role" = backend ]; then
  cd "$REPO_ROOT/services/backend-api"
  export ACTIVE=dev SERVER_PORT="$(config_value BACKEND_PORT 8080)" COOKIE_SECURE=false
  export SPRING_PROFILES_ACTIVE=dev
  export SPRING_SQL_INIT_MODE=never SPRING_FLYWAY_BASELINE_ON_MIGRATE=true SPRING_FLYWAY_OUT_OF_ORDER=true
  pg_addr="127.0.0.1:$(config_value POSTGRES_PORT 5432)/ptssam_dev_local"
  export DB_URL="r2dbc:postgresql://$pg_addr" DB_JDBC_URL="jdbc:postgresql://$pg_addr"
  export DB_USERNAME=ptssam DB_PASSWORD=ptssam-local-only
  export REDIS_HOST=127.0.0.1 REDIS_PORT="$(config_value REDIS_PORT 6379)"
  export WS_AI_URL="ws://127.0.0.1:$(config_value AI_PORT 5001)/internal/ws/sessions"
  export WS_ALLOWED_ORIGIN="http://localhost:$(config_value FRONTEND_PORT 5173)"
  export S3_ENABLED=true
  export FILE_PARSING_DISPATCH_ENABLED=true FILE_EMBEDDING_DISPATCH_ENABLED=true FILE_EMBEDDING_INDEX_ENABLED=true
  export PROJECT_ANALYSIS_RETRY_ENABLED=true DOCUMENT_JOB_DISPATCH_ENABLED=true DOCUMENT_JOB_RECONCILE_ENABLED=true
  export PERSONA_JOB_DISPATCH_ENABLED=true EVALUATION_JOB_DISPATCH_ENABLED=true
  for name in JWT_SECRET JWT_REFRESH_SECRET DEV_SEED_PASSWORD DEV_SEED_ADMIN_PASSWORD; do
    export "$name=$(get_env_val "$name")"
  done
  exec ./gradlew bootRun
fi

cd "$REPO_ROOT/services/ai-server/poc-realtime-qna"
require_cmd uv
mkdir -p "$RUNTIME_DIR/ai" "$RUNTIME_DIR/huggingface"
export UV_PROJECT_ENVIRONMENT="$RUNTIME_DIR/ai-venv"
[ -x "$UV_PROJECT_ENVIRONMENT/bin/python" ] || { err "먼저 ./run.sh install-ai를 실행해 주세요."; exit 1; }
export HF_HOME="$RUNTIME_DIR/huggingface"
if [ "$role" = embedding ]; then
  [ "$(get_env_val EMBEDDING_MODE)" = local ] || { err "원격 모드에서는 별도 모델 서버가 필요 없습니다."; exit 1; }
  export PTSSAM_INFERENCE_TOKEN="$FILE_EMBEDDING_TOKEN"
  export PTSSAM_BGE_DEVICE=cpu PTSSAM_BGE_WARM=1 PTSSAM_BGE_LOCAL_FILES_ONLY=0
  exec uv run --no-sync uvicorn src.ai_eval.inference_service:app --host 127.0.0.1 --port "$(config_value EMBEDDING_PORT 8011)"
fi

check_embedding || { err "먼저 로컬 BGE-M3를 띄우거나 원격 임베딩 연결을 확인해 주세요."; exit 1; }
for name in OPENAI_API_KEY DEEPGRAM_API_KEY ELEVENLABS_API_KEY ELEVENLABS_MODEL ELEVENLABS_EMOTION_MODEL PTSSAM_SESSION_STT PTSSAM_TTS_PROVIDER; do
  export "$name=$(get_env_val "$name")"
done
export PTSSAM_PROFILE=dev PTSSAM_AI_PROVIDER=openai PTSSAM_AI_JOBS=on PTSSAM_QUESTION_PIPELINE=agents
export PTSSAM_BE_QUESTIONS_AS_OBJECTS=on PTSSAM_BE_CHUNK_SEARCH_ENABLED=on PTSSAM_EMBEDDING_CALLBACK_ENABLED=true
export PTSSAM_LOCAL_EMBEDDING=off FILE_EMBEDDING_CHUNKING=semantic
export PTSSAM_VOICE_MODELS_DIR="$VOICE_DIR" PTSSAM_FINAL_STT_MODEL=off
export PTSSAM_PORT="$(config_value AI_PORT 5001)"
export PTSSAM_PREP_REDIS_URL="redis://127.0.0.1:$(config_value REDIS_PORT 6379)/0"
export FILE_JOBS_REDIS_URL="redis://127.0.0.1:$(config_value REDIS_PORT 6379)/14"
export PTSSAM_S3_BUCKET="$S3_BUCKET" PTSSAM_S3_REGION="$S3_REGION" PTSSAM_S3_ENDPOINT_URL="$AWS_ENDPOINT_URL_S3"
export PTSSAM_LAB_DB_PATH="$RUNTIME_DIR/ai/ai-lab.sqlite3" PTSSAM_JOB_DB_PATH="$RUNTIME_DIR/ai/document-jobs.sqlite3"
export PTSSAM_DOC_STORE=sqlite PTSSAM_VECTOR_BACKEND=sqlite PTSSAM_VECTOR_DB_PATH="$RUNTIME_DIR/ai/vectors.sqlite3"
export PTSSAM_DATA_DIR="$RUNTIME_DIR/ai/files" FILE_JOBS_SCRATCH_DIR="$RUNTIME_DIR/ai/scratch"
if [ "$role" = ai ]; then
  exec uv run --no-sync python -m src.run_service
fi
exec uv run --no-sync celery -A src.file_jobs.worker:app worker -B -Q ptssam-file-jobs --concurrency=1 \
  --schedule="$RUNTIME_DIR/ai/file-beat" --loglevel=INFO
