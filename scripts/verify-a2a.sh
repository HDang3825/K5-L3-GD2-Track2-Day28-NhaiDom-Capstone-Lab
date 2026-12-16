#!/usr/bin/env bash
# Kiểm research-agent qua giao thức A2A, gọi mô hình thật (hai lượt ngắn).
# Có tạm dừng mcp-knowledge để kiểm ca lỗi, rồi bật lại.
source "$(dirname "$0")/lib.sh"
trap 'docker compose start mcp-knowledge >/dev/null 2>&1 || true' EXIT

A2A_TOKEN=$(env_get A2A_TOKEN)
export A2A_TOKEN
count() { docker compose exec -T postgres psql -U postgres -d capstone -Atqc 'SELECT count(*) FROM erp.credit_requests' | tr -d '\r'; }

before=$(count)
docker compose exec -T -e A2A_TOKEN mcp-knowledge python - < <(cat scripts/verify_common.py scripts/verify_a2a.py)
after=$(count)
[ "$before" = "$after" ] || { echo "RỚT  nghiên cứu đã làm thay đổi ERP: $before -> $after"; exit 1; }
echo "ĐẠT  không tạo yêu cầu hạn mức nào ($before dòng trước và sau)"

echo "== Ca lỗi: mcp-knowledge ngừng chạy"
docker compose stop mcp-knowledge >/dev/null 2>&1
docker compose exec -T -e FAULT=1 research-agent python - < <(cat scripts/verify_common.py scripts/verify_a2a.py)
echo "verify-a2a: đạt tất cả"
