#!/usr/bin/env bash
# Khởi động các service đang bật và chờ sẵn sàng.
# Không dùng `docker compose up --wait`: lệnh đó không hợp với service chạy một lần rồi thoát mã 0.
source "$(dirname "$0")/lib.sh"
WAIT_SECONDS=${WAIT_SECONDS:-600}
# Giảm đỉnh RAM lúc Docker khởi động nhiều service trên laptop.
export COMPOSE_PARALLEL_LIMIT=${COMPOSE_PARALLEL_LIMIT:-3}

docker info >/dev/null 2>&1 || { echo "Docker chưa chạy. Hãy mở Docker rồi thử lại." >&2; exit 1; }
bash scripts/init-env.sh

if docker compose config --services | grep -q '^vllm-embedding'; then
  bash scripts/models.sh
  if ! grep -qsE '^LLM_MODEL=.+' .llm.env; then
    echo "CẢNH BÁO: .llm.env chưa có LLM_MODEL. Embedding vẫn chạy, alias llm sẽ báo lỗi." >&2
  fi
fi
if has_profile agents && ! docker image inspect python:3.11-slim >/dev/null 2>&1; then
  docker pull python:3.11-slim
fi
mapfile -t services < <(enabled_services)
docker compose up -d --build "${services[@]}"

deadline=$((SECONDS + WAIT_SECONDS))
while :; do
  states=$(service_states)
  failed=$(grep -E ' (exited:([1-9]|0[0-9])|dead|unhealthy|crashloop)' <<<"$states" || true)
  pending=$(grep -vE ' (healthy|running|exited:0)$' <<<"$states" || true)
  if [ -z "$pending" ]; then
    echo "Sẵn sàng sau ${SECONDS}s:"
    column -t <<<"$states" 2>/dev/null || echo "$states"
    missing=$(services_without_code | paste -sd ' ' -)
    if [ -n "$missing" ]; then echo "CHƯA ĐỦ HỆ THỐNG: chưa có mã cho $missing, đã bỏ qua." >&2; fi
    exit 0
  fi
  if [ -n "$failed" ] || [ $SECONDS -ge $deadline ]; then
    echo "Chưa sẵn sàng:" >&2
    echo "$pending" >&2
    while read -r svc _; do
      echo "--- log $svc" >&2
      docker compose logs --no-color --tail 20 "$svc" >&2
    done <<<"$pending"
    exit 1
  fi
  sleep 3
done
