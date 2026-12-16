#!/usr/bin/env bash
# Tải mô hình embedding vào ./models. File đã đúng checksum thì bỏ qua; tải dở thì tải tiếp.
set -euo pipefail
cd "$(dirname "$0")/.."

NAME=paraphrase-multilingual-MiniLM-L12-v2
REVISION=e8f8c211226b894fcb81acc59f3b34ba3efd5f42
URL="https://huggingface.co/sentence-transformers/$NAME/resolve/$REVISION"
DEST="models/$NAME"
checksums=infra/embedding/SHA256SUMS
if [ "${LAPTOP:-0}" = 1 ]; then checksums+=.onnx; fi

sha() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1 | tr -d '\\'; }

while read -r expected file; do
  target="$DEST/$file"
  if [ -f "$target" ] && [ "$(sha "$target")" = "$expected" ]; then continue; fi
  echo "models: tải $file"
  mkdir -p "$(dirname "$target")"
  curl -fL --retry 5 --retry-delay 3 -C - --no-progress-meter -o "$target.part" "$URL/$file"
  if [ "$(sha "$target.part")" != "$expected" ]; then
    rm -f "$target.part"
    echo "models: $file sai checksum, đã xóa. Chạy lại make models." >&2
    exit 1
  fi
  mv "$target.part" "$target"
done < "$checksums"
echo "models: $NAME sẵn sàng"
