#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/runtime.sh"

CLEAN=false
for arg in "$@"; do
  case "$arg" in
    --clean|-v) CLEAN=true ;;
    -h|--help)
      echo "사용법: ./down.sh [--clean]"
      echo "  기본     : 컨테이너만 중지·제거 (DB/S3/Redis 데이터 유지)"
      echo "  --clean  : 볼륨까지 모두 삭제 (DB/S3 초기화)"
      exit 0
      ;;
    *) echo "[오류] 알 수 없는 옵션: $arg" >&2; exit 1 ;;
  esac
done

if [ ! -f "$ENV_FILE" ]; then
  echo "아직 .env가 없습니다."
  exit 0
fi

if [ "$CLEAN" = "true" ]; then
  printf '로컬 DB·Redis·S3·AI 볼륨을 모두 삭제할까요? (y/N): '
  IFS= read -r ans
  if [ "$ans" != "y" ] && [ "$ans" != "Y" ]; then
    echo "취소했습니다."
    exit 0
  fi
  compose down --remove-orphans -v
else
  compose down --remove-orphans
fi
