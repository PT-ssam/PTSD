#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/runtime.sh"
LAST_REF_FILE="$RUNTIME_DIR/last-up-ref"

NO_BUILD=false
RESET_DB=false
BUILD_AI=false
CHANGED_ONLY=false
ONLY_SERVICES=""

PARTIAL_MODE=false
DO_FE=false
DO_BE=false
DO_AI=false
DO_WORKER=false

usage() {
  cat <<'EOF'
사용법: ./up.sh [옵션]

옵션:
  --changed            직전 기동 이후 수정된 서비스(FE/BE/AI)만 자동 감지해 빌드·재기동
  --only <서비스목록>   지정한 서비스만 빌드·재기동 (쉼표 구분: fe,be,ai,ai-api,worker)
  --no-build           이미지 재빌드를 건너뛰고 기존 이미지 사용
  --embedding <모드>   local 또는 remote
  --build-ai           AI/파일 워커를 빌드 대상에 추가
  --reconfigure        API 키·설정을 다시 입력받아 .env 갱신
  --reset-db           확인 후 로컬 볼륨 초기화 (전체 기동에서만 사용)
  --skip-voice-models  음성 모델(VAD / Smart Turn / Namo) 다운로드 건너뛰기
  -h, --help           도움말 출력

예시:
  ./up.sh --changed         # git 변경분 기준 바뀐 서비스만 반영
  ./up.sh --only fe         # 프론트엔드만 빌드·반영
  ./up.sh --only be,ai      # 백엔드 + AI(워커 포함)만 빌드·재기동
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --changed) CHANGED_ONLY=true ;;
    --only)
      shift
      if [ $# -eq 0 ] || [ -z "$1" ]; then
        echo "[오류] --only 옵션에는 서비스 목록(예: fe,be,ai)이 필요합니다." >&2
        usage
        exit 1
      fi
      ONLY_SERVICES="$1"
      ;;
    --only=*) ONLY_SERVICES="${1#--only=}" ;;
    --embedding)
      shift
      EMBEDDING_OVERRIDE="${1:-}"
      [ -n "$EMBEDDING_OVERRIDE" ] || { usage >&2; exit 1; }
      ;;
    --embedding=*) EMBEDDING_OVERRIDE="${1#--embedding=}" ;;
    --no-build) NO_BUILD=true ;;
    --reconfigure) RECONFIGURE=true ;;
    --reset-db) RESET_DB=true ;;
    --build-ai) BUILD_AI=true ;;
    --skip-voice-models) SKIP_VOICE_MODELS=true ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[오류] 알 수 없는 옵션: $1" >&2; usage; exit 1 ;;
  esac
  shift
done

if [ "$CHANGED_ONLY" = "true" ] && [ -n "$ONLY_SERVICES" ]; then
  echo "[오류] --changed 와 --only 는 함께 사용할 수 없습니다." >&2
  exit 1
fi
if [ "$RESET_DB" = true ] && { [ "$CHANGED_ONLY" = true ] || [ -n "$ONLY_SERVICES" ]; }; then
  err "--reset-db는 --changed 또는 --only와 함께 사용할 수 없습니다."
  exit 1
fi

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
  [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$port" -le 65535 ] || { err "$key 포트를 확인해 주세요."; exit 1; }
  local initial="$port"

  while true; do
    if [ "$port" -gt 65535 ]; then err "$key 에 쓸 빈 포트를 찾지 못했습니다."; exit 1; fi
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
  if [ "$(get_env_val EMBEDDING_MODE)" = "local" ]; then allocate_port "EMBEDDING_PORT" 8011; fi
}

stack_running() {
  local running
  running="$(compose ps --status running --services 2>/dev/null || true)"
  local svc
  for svc in postgres redis s3 backend frontend ai-api file-worker; do
    if ! printf '%s\n' "$running" | grep -qx "$svc"; then
      return 1
    fi
  done
  if [ "$(get_env_val EMBEDDING_MODE)" = local ]; then
    printf '%s\n' "$running" | grep -qx bge-m3 || return 1
  fi
  return 0
}

parse_only_services() {
  local raw="$1"
  local IFS=','
  local item
  for item in $raw; do
    item="$(printf '%s' "$item" | tr -d '[:space:]')"
    case "$item" in
      fe|frontend) DO_FE=true ;;
      be|backend)  DO_BE=true ;;
      ai)          DO_AI=true; DO_WORKER=true ;;
      ai-api)      DO_AI=true ;;
      worker|file-worker) DO_WORKER=true ;;
      "") ;;
      *)
        err "알 수 없는 서비스 이름: $item (사용 가능: fe, be, ai, ai-api, worker)"
        exit 1
        ;;
    esac
  done
  if [ "$DO_FE" = "false" ] && [ "$DO_BE" = "false" ] && [ "$DO_AI" = "false" ] && [ "$DO_WORKER" = "false" ]; then
    err "--only 에 유효한 서비스를 1개 이상 지정해 주세요."
    exit 1
  fi
  PARTIAL_MODE=true
}

detect_changed_services() {
  if ! command -v git >/dev/null 2>&1 || [ "$(git -C "$REPO_ROOT" rev-parse --show-toplevel 2>/dev/null || true)" != "$REPO_ROOT" ]; then
    warn "git 저장소를 확인할 수 없어 전체 기동으로 전환합니다."
    PARTIAL_MODE=false
    return 0
  fi

  local changed_files=""
  local wt_files=""
  wt_files="$(git -C "$REPO_ROOT" status --porcelain | awk '{ if (NF >= 4 && $(NF-1) == "->") print $NF; else { sub(/^.../, ""); print } }' || true)"

  local committed_files=""
  if [ -f "$LAST_REF_FILE" ]; then
    local last_ref
    last_ref="$(tr -d '[:space:]' < "$LAST_REF_FILE")"
    if [ -n "$last_ref" ] && git -C "$REPO_ROOT" rev-parse --verify "${last_ref}^{commit}" >/dev/null 2>&1; then
      committed_files="$(git -C "$REPO_ROOT" diff --name-only "${last_ref}..HEAD" || true)"
    fi
  elif [ -z "$wt_files" ]; then
    log "직전 기동 기록(.runtime/last-up-ref)이 없어 직전 커밋(HEAD~1..HEAD) 기준으로 변경 감지..."
    committed_files="$(git -C "$REPO_ROOT" diff --name-only "HEAD~1..HEAD" 2>/dev/null || true)"
  fi

  changed_files="$(printf '%s\n%s\n' "$wt_files" "$committed_files" | sed '/^[[:space:]]*$/d' | sort -u)"

  if [ -z "$changed_files" ]; then
    log "변경된 파일이 없습니다. (강제 반영은 ./up.sh 또는 --only <fe|be|ai> 사용)"
    exit 0
  fi

  local need_full=false
  local f
  while IFS= read -r f; do
    case "$f" in
      services/frontend/*)
        DO_FE=true
        ;;
      services/backend-api/*)
        DO_BE=true
        ;;
      services/ai-server/Dockerfile|services/ai-server/*/pyproject.toml|services/ai-server/*/uv.lock|services/ai-server/*/requirements*)
        DO_AI=true
        DO_WORKER=true
        BUILD_AI=true
        ;;
      services/ai-server/*)
        DO_AI=true
        DO_WORKER=true
        ;;
      tools/local/*)
        need_full=true
        ;;
    esac
  done <<< "$changed_files"

  if [ "$need_full" = "true" ]; then
    log "Compose/Caddy 설정 변경 감지 → 전체 스택 반영으로 전환"
    PARTIAL_MODE=false
    return 0
  fi

  if [ "$DO_FE" = "false" ] && [ "$DO_BE" = "false" ] && [ "$DO_AI" = "false" ] && [ "$DO_WORKER" = "false" ]; then
    log "서비스(FE/BE/AI) 코드 변경이 없습니다. (문서·스크립트 등만 변경됨)"
    exit 0
  fi

  PARTIAL_MODE=true
}

record_last_ref() {
  if command -v git >/dev/null 2>&1 && [ "$(git -C "$REPO_ROOT" rev-parse --show-toplevel 2>/dev/null || true)" = "$REPO_ROOT" ]; then
    mkdir -p "$RUNTIME_DIR"
    git -C "$REPO_ROOT" rev-parse HEAD > "$LAST_REF_FILE" 2>/dev/null || true
  fi
}

main() {
  require_cmd docker
  require_cmd curl
  docker info >/dev/null 2>&1 || { err "Docker를 실행해 주세요."; return 1; }
  local previous_mode
  previous_mode="$(get_env_val EMBEDDING_MODE)"
  configure_env
  PROJECT_NAME="$(config_value COMPOSE_PROJECT_NAME ptssam-local-dev)"
  local mode
  mode="$(get_env_val EMBEDDING_MODE)"
  if [ "$mode" = remote ]; then
    log "원격 BGE-M3 호출을 확인합니다."
    check_embedding || { err "원격 임베딩 서버의 연결·토큰·모델을 확인해 주세요."; return 1; }
  fi

  if [ "$RESET_DB" = true ]; then
    printf '로컬 데이터와 모델 캐시 볼륨을 삭제할까요? (y/N): '
    local answer
    IFS= read -r answer || return 1
    if [[ ! "$answer" =~ ^[yY]$ ]]; then
      log "초기화를 취소했습니다."
      return 0
    fi
    compose down --remove-orphans -v
  fi

  local already_running=false
  if stack_running; then already_running=true; fi
  if [ "$CHANGED_ONLY" = true ] && [ "$already_running" = true ]; then
    detect_changed_services
  elif [ -n "$ONLY_SERVICES" ]; then
    parse_only_services "$ONLY_SERVICES"
  fi
  if [ "$BUILD_AI" = true ]; then
    DO_AI=true
    DO_WORKER=true
  fi
  if [ "$RESET_DB" = true ] || [ "$RECONFIGURE" = true ] || [ "$mode" != "$previous_mode" ] || [ "$already_running" = false ]; then
    PARTIAL_MODE=false
  fi

  resolve_ports
  if [ "$PARTIAL_MODE" = false ] || [ "$DO_AI" = true ] || [ "$DO_WORKER" = true ]; then
    download_voice_models
  fi
  local build_flag=(--build)
  [ "$NO_BUILD" = true ] && build_flag=(--no-build)
  local services=()
  if [ "$PARTIAL_MODE" = true ]; then
    if [ "$DO_AI" = true ]; then
      services+=(ai-api file-worker)
      [ "$mode" = local ] && services+=(bge-m3)
    elif [ "$DO_WORKER" = true ]; then
      services+=(file-worker)
    fi
    [ "$DO_BE" = true ] && services+=(backend)
    [ "$DO_FE" = true ] && services+=(frontend)
    compose up -d --wait --wait-timeout 180 --no-deps --force-recreate "${build_flag[@]}" "${services[@]}"
  else
    compose up -d --wait --wait-timeout 180 --remove-orphans "${build_flag[@]}"
  fi

  if [ "$mode" = local ]; then
    log "로컬 BGE-M3 준비를 확인합니다. 처음 실행할 때는 모델을 다운로드합니다."
    local deadline=$((SECONDS + 600))
    until local_embedding_ready 2>/dev/null && check_embedding 20 2>/dev/null; do
      if [ "$SECONDS" -ge "$deadline" ]; then
        err "로컬 임베딩 확인에 실패했습니다. docker compose 로그에서 bge-m3를 확인해 주세요."
        return 1
      fi
      sleep 3
    done
  fi
  record_last_ref
  log "실행 완료 — 웹 http://localhost:$(get_env_val FRONTEND_PORT) · S3 브라우저 http://localhost:$(get_env_val S3_BROWSER_PORT)"
}

main
