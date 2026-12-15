#!/usr/bin/env bash
# Chạy bộ kiểm của từng nhóm đang bật. Dừng ở nhóm đầu tiên bị rớt.
source "$(dirname "$0")/lib.sh"

bash scripts/verify-core.sh
if has_profile gateway || has_profile data || has_profile agents; then bash scripts/verify-gateway.sh; fi
if has_profile data; then bash scripts/verify-data.sh; fi
if has_profile agents; then bash scripts/verify-mcp.sh; bash scripts/verify-a2a.sh; fi
if has_profile observability; then bash scripts/verify-observability.sh; fi

echo "== Toàn hệ thống"
running=$(docker compose ps --format '{{.Service}} {{.Health}}' | tr -d '\r' | grep -c ' healthy$' || true)
missing=$(services_without_code | paste -sd ' ' -)
echo "$running container healthy, nhóm đang bật: core,$COMPOSE_PROFILES"
if [ -n "$missing" ]; then
  echo "RỚT  chưa đủ hệ thống: chưa có mã cho $missing"
  exit 1
fi
if has_profile gateway && has_profile data && has_profile agents && has_profile observability && [ "$running" != 22 ]; then
  echo "RỚT  cần 22 container healthy"
  exit 1
fi
echo "verify: đạt"
