#!/usr/bin/env bash
# kustomization.yaml 의 images 에서 해당 서비스의 newTag 만 바꾼다. (주석·형식 유지)
# 사용: ci/scripts/bump-image-tag.sh <overlay 폴더> <서비스> <태그>
# 예:   ci/scripts/bump-image-tag.sh deploy/overlays/dev/backend-api backend-api backend-api-a1b2c3d
set -euo pipefail

overlay="${1:?overlay 폴더}"; svc="${2:?서비스 이름}"; tag="${3:?태그}"
file="$overlay/kustomization.yaml"
[ -f "$file" ] || { echo "::error::$file 이 없습니다"; exit 1; }

tmp="$(mktemp)"
if ! awk -v svc="$svc" -v tag="$tag" '
  $0 ~ "^[[:space:]]*- name:[[:space:]]*\"?" svc "\"?[[:space:]]*$" { in_svc = 1 }
  in_svc && $0 ~ /^[[:space:]]*newTag:/ {
    sub(/newTag:.*/, "newTag: \"" tag "\""); in_svc = 0; done = 1
  }
  { print }
  END { exit done ? 0 : 3 }
' "$file" > "$tmp"; then
  rm -f "$tmp"
  echo "::error::$file 의 images 에 '$svc' 항목(newTag 포함)이 없습니다"; exit 1
fi
mv "$tmp" "$file"
echo "$svc → $tag"
grep -n -A2 "name: $svc" "$file"
