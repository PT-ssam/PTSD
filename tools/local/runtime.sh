#!/usr/bin/env bash
# 로컬 Compose와 개별 실행이 같은 설정을 읽는다.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ENV_FILE="${PTSSAM_ENV_FILE:-$SCRIPT_DIR/.env}"
case "$ENV_FILE" in /*) ;; *) ENV_FILE="$PWD/$ENV_FILE" ;; esac
COMPOSE_FILE="$SCRIPT_DIR/compose.yaml"
VOICE_DIR="$SCRIPT_DIR/voice"
RUNTIME_DIR="${PTSSAM_RUNTIME_DIR:-$SCRIPT_DIR/.runtime}"
case "$RUNTIME_DIR" in /*) ;; *) RUNTIME_DIR="$PWD/$RUNTIME_DIR" ;; esac
RECONFIGURE=false
SKIP_VOICE_MODELS=false
EMBEDDING_OVERRIDE=""

log()  { printf '\033[1;34m[ptssam-local]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[주의]\033[0m %s\n' "$*"; }
err()  { printf '\033[1;31m[오류]\033[0m %s\n' "$*" >&2; }

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    err "'$1' 명령을 찾을 수 없습니다. 설치 후 다시 실행해 주세요."
    exit 1
  fi
}

gen_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import secrets; print(secrets.token_hex(32))'
  else
    od -An -tx1 -N32 /dev/urandom | tr -d '[:space:]'
  fi
}

get_env_val() {
  local key="$1"
  [ -f "$ENV_FILE" ] || return 0
  awk -F= -v k="$key" '$1 == k { sub(/^[^=]*=/, ""); print; exit }' "$ENV_FILE"
}

set_env_val() {
  local key="$1"
  local val="$2"
  local tmp
  tmp="$(mktemp "${ENV_FILE}.tmp.XXXXXX")"
  awk -F= -v k="$key" '$1 != k { print }' "$ENV_FILE" > "$tmp"
  printf '%s=%s\n' "$key" "$val" >> "$tmp"
  mv "$tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
}

prompt_secret() {
  local key="$1"
  local label="$2"
  local required="$3"
  local cur
  cur="$(get_env_val "$key")"
  local hint="엔터 시 비워둠"
  if [ -n "$cur" ]; then
    hint="현재 설정됨 — 엔터 시 기존 값 유지"
  elif [ "$required" = "true" ]; then
    hint="필수"
  fi
  while true; do
    printf '%s (%s): ' "$label" "$hint"
    local input=""
    IFS= read -rs input || return 1
    printf '\n'
    if [ -n "$input" ]; then
      set_env_val "$key" "$input"
      return 0
    fi
    if [ -n "$cur" ]; then
      return 0
    fi
    if [ "$required" != "true" ]; then
      set_env_val "$key" ""
      return 0
    fi
    warn "$key 는 필수입니다. 값을 입력해 주세요."
  done
}

prompt_plain() {
  local key="$1"
  local label="$2"
  local default_val="$3"
  local cur
  cur="$(get_env_val "$key")"
  local show="${cur:-$default_val}"
  printf '%s [기본: %s]: ' "$label" "$show"
  local input=""
  IFS= read -r input || return 1
  if [ -n "$input" ]; then
    set_env_val "$key" "$input"
  elif [ -n "$cur" ]; then
    set_env_val "$key" "$cur"
  else
    set_env_val "$key" "$default_val"
  fi
}

config_value() {
  local value
  value="$(get_env_val "$1")"
  printf '%s' "${value:-${2:-}}"
}

configure_env() {
  if [ ! -f "$ENV_FILE" ]; then
    (umask 077; cp "$SCRIPT_DIR/.env.example" "$ENV_FILE")
  fi
  local mode
  mode="${EMBEDDING_OVERRIDE:-$(get_env_val EMBEDDING_MODE)}"
  if [ -z "$mode" ] || { [ "$RECONFIGURE" = true ] && [ -z "$EMBEDDING_OVERRIDE" ]; }; then
    [ -t 0 ] || { err ".env에 EMBEDDING_MODE=local 또는 remote를 지정해 주세요."; return 1; }
    printf '\n임베딩 실행 방식\n  1. 이 PC에서 BGE-M3 실행\n  2. 원격 BGE-M3 서버 연결\n선택 [1]: '
    local selected
    IFS= read -r selected || return 1
    case "$selected" in
      ""|1) mode=local ;;
      2) mode=remote ;;
      *) err "1 또는 2를 선택해 주세요."; return 1 ;;
    esac
  fi
  case "$mode" in
    local|remote) set_env_val EMBEDDING_MODE "$mode" ;;
    *) err "임베딩 모드는 local 또는 remote여야 합니다."; return 1 ;;
  esac

  if [ "$mode" = remote ]; then
    if [ -t 0 ] && { [ "$RECONFIGURE" = true ] || [ -z "$(get_env_val FILE_EMBEDDING_URL)" ]; }; then
      prompt_plain FILE_EMBEDDING_URL "원격 BGE-M3 HTTPS 주소" ""
    fi
    if [ -t 0 ] && { [ "$RECONFIGURE" = true ] || [ -z "$(get_env_val FILE_EMBEDDING_TOKEN)" ]; }; then
      prompt_secret FILE_EMBEDDING_TOKEN "원격 BGE-M3 토큰" true
    fi
    local url token
    url="$(get_env_val FILE_EMBEDDING_URL)"
    token="$(get_env_val FILE_EMBEDDING_TOKEN)"
    if [[ ! "$url" =~ ^https://[^/@?#[:space:]]+(/[^?#[:space:]]*)?$ ]] || [ "${#token}" -lt 32 ]; then
      err "원격 임베딩에는 HTTPS 주소와 32자 이상의 토큰이 필요합니다. .env를 확인해 주세요."
      return 1
    fi
  fi

  if [ -t 0 ] && { [ "$RECONFIGURE" = true ] || [ -z "$(get_env_val OPENAI_API_KEY)" ]; }; then
    prompt_secret OPENAI_API_KEY "OpenAI API 키" true
    prompt_secret DEEPGRAM_API_KEY "Deepgram API 키 (선택)" false
    prompt_secret ELEVENLABS_API_KEY "ElevenLabs API 키 (선택)" false
  fi
  [ -n "$(get_env_val OPENAI_API_KEY)" ] || { err ".env에 OPENAI_API_KEY를 입력해 주세요."; return 1; }

  local key
  for key in JWT_SECRET JWT_REFRESH_SECRET DOCUMENT_JOB_DISPATCH_TOKEN DOCUMENT_JOB_CALLBACK_TOKEN; do
    if [ -z "$(get_env_val "$key")" ]; then
      set_env_val "$key" "$(gen_secret)"
    fi
  done
  for key in DEV_SEED_PASSWORD DEV_SEED_ADMIN_PASSWORD; do
    if [ -z "$(get_env_val "$key")" ]; then
      set_env_val "$key" "Pt!1$(gen_secret | cut -c1-16)"
    fi
  done
  if [ "$mode" = local ] && [ -z "$(get_env_val LOCAL_EMBEDDING_TOKEN)" ]; then
    set_env_val LOCAL_EMBEDDING_TOKEN "$(gen_secret)"
  fi
  if [ -n "$(get_env_val DEEPGRAM_API_KEY)" ]; then
    set_env_val PTSSAM_SESSION_STT deepgram
  else
    set_env_val PTSSAM_SESSION_STT sensevoice
  fi
  if [ -n "$(get_env_val ELEVENLABS_API_KEY)" ]; then
    set_env_val PTSSAM_TTS_PROVIDER elevenlabs
  else
    set_env_val PTSSAM_TTS_PROVIDER openai
  fi
}

embedding_url() {
  local url
  if [ "$(get_env_val EMBEDDING_MODE)" = local ]; then
    url="http://127.0.0.1:$(config_value EMBEDDING_PORT 8011)"
  else
    url="$(get_env_val FILE_EMBEDDING_URL)"
    url="${url%/}"
    url="${url%/v1/embed}"
  fi
  printf '%s' "$url"
}

embedding_token() {
  if [ "$(get_env_val EMBEDDING_MODE)" = local ]; then
    get_env_val LOCAL_EMBEDDING_TOKEN
  else
    get_env_val FILE_EMBEDDING_TOKEN
  fi
}

# 모델을 내려받는 동안에는 추론 요청을 쌓지 않는다.
local_embedding_ready() {
  local response
  response="$(printf 'Authorization: Bearer %s\n' "$(embedding_token)" |
    curl -fsS --noproxy '*' --max-time 5 --header @- "$(embedding_url)/health/ready")" || return 1
  [[ "$response" =~ \"embedding_loaded\"[[:space:]]*:[[:space:]]*true[[:space:]]*[,}] ]]
}

# 연결뿐 아니라 실제 BGE-M3 모델과 벡터 차원까지 점검한다. 토큰은 curl 인자로 노출하지 않는다.
check_embedding() {
  local response
  local proxy_options=()
  if [ "$(get_env_val EMBEDDING_MODE)" = local ]; then proxy_options=(--noproxy '*'); fi
  response="$(printf 'Authorization: Bearer %s\n' "$(embedding_token)" |
    curl -fsS --max-time "${1:-15}" ${proxy_options[@]+"${proxy_options[@]}"} --header @- --header 'Content-Type: application/json' \
      --data '{"texts":["PT쌤 로컬 실행 확인"]}' "$(embedding_url)/v1/embed")" || return 1
  [[ "$response" =~ \"model_id\"[[:space:]]*:[[:space:]]*\"BAAI/bge-m3\" &&
     "$response" =~ \"dimensions\"[[:space:]]*:[[:space:]]*1024[[:space:]]*[,}] ]]
}

compose() (
  local files=(-f "$COMPOSE_FILE")
  if [ "$(get_env_val EMBEDDING_MODE)" = local ]; then
    files+=(-f "$SCRIPT_DIR/compose.bge.yaml")
  fi
  local project key
  project="$(config_value COMPOSE_PROJECT_NAME ptssam-local-dev)"
  # 스크립트와 Compose에 같은 원문 값을 넘긴다. dotenv에서 토큰 속 $를 다시 치환하지 않는다.
  while IFS='=' read -r key _; do
    if [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]]; then
      export "$key=$(get_env_val "$key")"
    fi
  done < "$SCRIPT_DIR/.env.example"
  docker compose --project-name "$project" --env-file /dev/null "${files[@]}" "$@"
)


download_voice_models() {
  [ "$SKIP_VOICE_MODELS" = "true" ] && return 0
  mkdir -p "$VOICE_DIR/smart-turn"

  if [ ! -f "$VOICE_DIR/silero_vad.onnx" ]; then
    log "Silero VAD 모델 다운로드 중 (~640KB)..."
    curl -fL --progress-bar \
      "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx" \
      -o "$VOICE_DIR/silero_vad.onnx.tmp"
    mv "$VOICE_DIR/silero_vad.onnx.tmp" "$VOICE_DIR/silero_vad.onnx"
  fi

  if [ ! -f "$VOICE_DIR/smart-turn/smart-turn-v3.2-cpu.onnx" ]; then
    log "Smart Turn v3.2 모델 다운로드 중 (~8.7MB)..."
    curl -fL --progress-bar \
      "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx" \
      -o "$VOICE_DIR/smart-turn/smart-turn-v3.2-cpu.onnx.tmp"
    mv "$VOICE_DIR/smart-turn/smart-turn-v3.2-cpu.onnx.tmp" "$VOICE_DIR/smart-turn/smart-turn-v3.2-cpu.onnx"
  fi

  # Namo 턴 판정(실시간 전사 글자로 말 끝 판단). 받지 못하면 AI 서버가 Smart Turn 으로 판단하므로 실패해도 계속 진행
  local namo_dir="$VOICE_DIR/namo-korean"
  local namo_url="https://huggingface.co/videosdk-live/Namo-Turn-Detector-v1-Korean/resolve/main"
  if [ ! -f "$namo_dir/model_quant.onnx" ] || [ ! -f "$namo_dir/tokenizer.json" ]; then
    log "Namo 턴 판정 모델 다운로드 중 (~135MB)..."
    mkdir -p "$namo_dir"
    if curl -fL --progress-bar "$namo_url/model_quant.onnx" -o "$namo_dir/model_quant.onnx.tmp" \
      && curl -fL --progress-bar "$namo_url/tokenizer.json" -o "$namo_dir/tokenizer.json.tmp"; then
      mv "$namo_dir/model_quant.onnx.tmp" "$namo_dir/model_quant.onnx"
      mv "$namo_dir/tokenizer.json.tmp" "$namo_dir/tokenizer.json"
    else
      rm -f "$namo_dir/model_quant.onnx.tmp" "$namo_dir/tokenizer.json.tmp"
      warn "Namo 모델 다운로드 실패 → 턴 판정은 Smart Turn 으로 동작합니다. (다음 ./up.sh 때 다시 시도)"
    fi
  fi

  local stt_mode
  stt_mode="$(get_env_val PTSSAM_SESSION_STT)"
  if [ "$stt_mode" = "sensevoice" ] && [ ! -f "$VOICE_DIR/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx" ]; then
    log "DEEPGRAM_API_KEY 미설정 → 로컬 SenseVoice STT 모델 다운로드 중 (~240MB)..."
    curl -fL --progress-bar \
      "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2" \
      -o "$VOICE_DIR/sensevoice.tar.bz2"
    tar -xjf "$VOICE_DIR/sensevoice.tar.bz2" -C "$VOICE_DIR"
    rm -f "$VOICE_DIR/sensevoice.tar.bz2"
  fi
}
