#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ENV_FILE="$SCRIPT_DIR/.env"
COMPOSE_FILE="$SCRIPT_DIR/compose.yaml"
VOICE_DIR="$SCRIPT_DIR/voice"
PROJECT_NAME="ptssam-local-dev"

NO_BUILD=false
RECONFIGURE=false
RESET_DB=false
BUILD_AI=false
SKIP_VOICE_MODELS=false

usage() {
  cat <<'EOF'
사용법: ./up.sh [옵션]

옵션:
  --no-build           BE(bootJar) / FE(vite build) 빌드를 건너뛰고 기존 산출물로 기동
  --build-ai           AI Docker 이미지 강제 재빌드
  --reconfigure        API 키·설정을 다시 입력받아 .env 갱신
  --reset-db           기존 로컬 DB·S3·Redis 볼륨을 삭제하고 초기화 후 기동
  --skip-voice-models  음성 모델(VAD / Smart Turn / Namo) 다운로드 건너뛰기
  -h, --help           도움말 출력
EOF
}

for arg in "$@"; do
  case "$arg" in
    --no-build) NO_BUILD=true ;;
    --reconfigure) RECONFIGURE=true ;;
    --reset-db) RESET_DB=true ;;
    --build-ai) BUILD_AI=true ;;
    --skip-voice-models) SKIP_VOICE_MODELS=true ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[오류] 알 수 없는 옵션: $arg" >&2; usage; exit 1 ;;
  esac
done

log()  { printf '\033[1;34m[ptssam-local]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[주의]\033[0m %s\n' "$*"; }
err()  { printf '\033[1;31m[오류]\033[0m %s\n' "$*" >&2; }

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    err "'$1' 명령을 찾을 수 없습니다. 설치 후 다시 실행해 주세요."
    exit 1
  fi
}

require_cmd docker
require_cmd curl
if ! docker info >/dev/null 2>&1; then
  err "Docker 데몬이 실행 중이 아닙니다. Docker Desktop을 먼저 켜 주세요."
  exit 1
fi

gen_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import secrets; print(secrets.token_hex(32))'
  else
    LC_ALL=C tr -dc 'a-f0-9' </dev/urandom | head -c 64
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
  touch "$ENV_FILE"
  local tmp
  tmp="$(mktemp)"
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
    IFS= read -rs input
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
  IFS= read -r input
  if [ -n "$input" ]; then
    set_env_val "$key" "$input"
  elif [ -n "$cur" ]; then
    set_env_val "$key" "$cur"
  else
    set_env_val "$key" "$default_val"
  fi
}

configure_env() {
  local cur_openai
  cur_openai="$(get_env_val OPENAI_API_KEY)"
  if [ ! -f "$ENV_FILE" ] || [ "$RECONFIGURE" = "true" ] || [ -z "$cur_openai" ]; then
    log "로컬 실행용 .env 설정을 시작합니다. (저장 위치: $ENV_FILE)"
    prompt_secret "OPENAI_API_KEY" "OPENAI_API_KEY" "true"
    prompt_secret "DEEPGRAM_API_KEY" "DEEPGRAM_API_KEY (선택 — 비우면 로컬 SenseVoice STT)" "false"
    prompt_secret "ELEVENLABS_API_KEY" "ELEVENLABS_API_KEY (선택 — 비우면 OpenAI TTS)" "false"
    prompt_plain  "FILE_EMBEDDING_URL" "외부 임베딩 서버 URL" "https://ptssam.kro.kr"
    prompt_secret "FILE_EMBEDDING_TOKEN" "외부 임베딩 서버 토큰 (선택)" "false"
  fi

  # 내부 보안 토큰은 비어 있을 때만 랜덤 생성
  local k
  for k in JWT_SECRET JWT_REFRESH_SECRET DOCUMENT_JOB_DISPATCH_TOKEN DOCUMENT_JOB_CALLBACK_TOKEN; do
    if [ -z "$(get_env_val "$k")" ]; then
      set_env_val "$k" "$(gen_secret)"
    fi
  done

  # 키 유무에 따라 TTS/STT 프로바이더 자동 선택
  if [ -n "$(get_env_val ELEVENLABS_API_KEY)" ]; then
    set_env_val "PTSSAM_TTS_PROVIDER" "elevenlabs"
    set_env_val "ELEVENLABS_MODEL" "${ELEVENLABS_MODEL:-eleven_v4_turbo}"
    set_env_val "ELEVENLABS_EMOTION_MODEL" "${ELEVENLABS_EMOTION_MODEL:-eleven_v4_turbo}"
  else
    set_env_val "PTSSAM_TTS_PROVIDER" "openai"
  fi

  if [ -n "$(get_env_val DEEPGRAM_API_KEY)" ]; then
    set_env_val "PTSSAM_SESSION_STT" "deepgram"
  else
    set_env_val "PTSSAM_SESSION_STT" "sensevoice"
  fi

  [ -n "$(get_env_val FILE_EMBEDDING_PROVIDER)" ] || set_env_val "FILE_EMBEDDING_PROVIDER" "remote"
  [ -n "$(get_env_val SPRING_FLYWAY_OUT_OF_ORDER)" ] || set_env_val "SPRING_FLYWAY_OUT_OF_ORDER" "true"
}

# 우리 프로젝트 컨테이너가 이미 점유한 포트인지 확인
port_owned_by_us() {
  local port="$1"
  docker ps --filter "label=com.docker.compose.project=${PROJECT_NAME}" --format '{{.Ports}}' 2>/dev/null \
    | grep -qE "(127\.0\.0\.1|0\.0\.0\.0|\[::\]):${port}->"
}

# 호스트 포트가 현재 사용 중인지 확인
port_in_use() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1 && return 0
  elif command -v ss >/dev/null 2>&1; then
    ss -tln 2>/dev/null | grep -qE "[:.]${port}[[:space:]]" && return 0
  elif command -v python3 >/dev/null 2>&1; then
    python3 - "$port" <<'PY' >/dev/null 2>&1 || return 0
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    s.bind(('127.0.0.1', int(sys.argv[1])))
finally:
    s.close()
PY
    return 1
  fi
  return 1
}

RESERVED_PORTS=" "

allocate_port() {
  local key="$1"
  local default_port="$2"
  local cur
  cur="$(get_env_val "$key")"
  local port="${cur:-$default_port}"
  local initial="$port"

  while true; do
    if printf '%s' "$RESERVED_PORTS" | grep -q " ${port} "; then
      port=$((port + 1))
      continue
    fi
    if port_owned_by_us "$port"; then
      break
    fi
    if port_in_use "$port"; then
      port=$((port + 1))
      continue
    fi
    break
  done

  if [ "$port" != "$initial" ]; then
    warn "[포트 충돌] ${key} ${initial} 사용 중 → ${port} 로 자동 변경"
  fi
  RESERVED_PORTS="${RESERVED_PORTS}${port} "
  set_env_val "$key" "$port"
}

resolve_ports() {
  log "호스트 포트 사용 가능 여부 점검 중..."
  allocate_port "FRONTEND_PORT"   5173
  allocate_port "BACKEND_PORT"    8080
  allocate_port "AI_PORT"         5001
  allocate_port "POSTGRES_PORT"   5432
  allocate_port "REDIS_PORT"      6379
  allocate_port "S3_PORT"         8333
  allocate_port "S3_BROWSER_PORT" 8888
}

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

build_artifacts() {
  local jar="$REPO_ROOT/services/backend-api/build/libs/backend-api-0.0.1-SNAPSHOT.jar"
  local dist="$REPO_ROOT/services/frontend/dist/index.html"

  if [ "$NO_BUILD" = "true" ]; then
    if [ ! -f "$jar" ] || [ ! -f "$dist" ]; then
      err "--no-build 옵션이지만 기존 빌드 산출물(backend jar 또는 frontend dist)이 없습니다."
      exit 1
    fi
    log "--no-build: 기존 BE/FE 산출물 사용"
    return 0
  fi

  log "백엔드 빌드 중 (./gradlew bootJar -x test)..."
  (cd "$REPO_ROOT/services/backend-api" && ./gradlew bootJar -x test)

  log "프론트엔드 빌드 중 (npm run build)..."
  (
    cd "$REPO_ROOT/services/frontend"
    if [ ! -d node_modules ]; then
      npm ci
    fi
    npm run build
  )
}

main() {
  configure_env

  if [ "$RESET_DB" = "true" ]; then
    warn "기존 로컬 DB·Redis·S3·AI 볼륨을 모두 삭제합니다."
    printf '정말 초기화할까요? (y/N): '
    local ans=""
    IFS= read -r ans
    if [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
      docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" down -v
    else
      log "DB 초기화를 취소했습니다."
    fi
  fi

  resolve_ports
  download_voice_models
  build_artifacts

  local build_flag=()
  if [ "$BUILD_AI" = "true" ] || ! docker image inspect "${PROJECT_NAME}-ai:latest" >/dev/null 2>&1; then
    log "AI Docker 이미지 빌드 포함 실행 (최초 1회는 수 분 소요될 수 있습니다)..."
    build_flag=(--build)
  fi

  log "컨테이너 기동 중..."
  # 셸에 남아 있는 오래된 API 키가 .env를 덮어쓰지 않도록 정리
  unset OPENAI_API_KEY DEEPGRAM_API_KEY ELEVENLABS_API_KEY FILE_EMBEDDING_URL FILE_EMBEDDING_TOKEN
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d ${build_flag[@]+"${build_flag[@]}"}

  local fe_port be_port ai_port pg_port rd_port s3_port s3b_port
  fe_port="$(get_env_val FRONTEND_PORT)"
  be_port="$(get_env_val BACKEND_PORT)"
  ai_port="$(get_env_val AI_PORT)"
  pg_port="$(get_env_val POSTGRES_PORT)"
  rd_port="$(get_env_val REDIS_PORT)"
  s3_port="$(get_env_val S3_PORT)"
  s3b_port="$(get_env_val S3_BROWSER_PORT)"

  log "서비스 준비 대기 중..."
  local i
  for i in $(seq 1 40); do
    if curl -fsS "http://127.0.0.1:${fe_port}/" >/dev/null 2>&1 \
      && curl -fsS "http://127.0.0.1:${ai_port}/health/ready" >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done

  cat <<EOF

============================================================
 PT쌤 로컬 풀스택 준비 완료
------------------------------------------------------------
  웹 화면 (FE)   : http://localhost:${fe_port}
  백엔드 (BE)    : http://localhost:${be_port}
  AI 서버        : http://localhost:${ai_port}
  S3 브라우저    : http://localhost:${s3b_port}
  PostgreSQL     : 127.0.0.1:${pg_port} (db=ptssam_dev_local / user=ptssam / pw=ptssam-local-only)
  Redis          : 127.0.0.1:${rd_port}
  S3 Endpoint    : http://127.0.0.1:${s3_port}
------------------------------------------------------------
  TTS : $(get_env_val PTSSAM_TTS_PROVIDER)  |  STT : $(get_env_val PTSSAM_SESSION_STT)
  종료(DB 유지)  : ./down.sh
  전체 초기화    : ./down.sh --clean
============================================================
EOF
}

main
