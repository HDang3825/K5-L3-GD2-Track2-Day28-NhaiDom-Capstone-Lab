#!/usr/bin/env bash
# Kiểm ba MCP server: gọi trực tiếp và qua LiteLLM. Dùng khách C-999* và tài liệu DOC-KIEMTHU-*,
# tự dọn khi xong. Nếu chưa có pipeline thật thì bật bản giả lập và ghi rõ trong kết quả.
source "$(dirname "$0")/lib.sh"

sql() { docker compose exec -T postgres psql -U postgres -d capstone -v ON_ERROR_STOP=1 -Atqc "$1" | tr -d '\r'; }
cleanup() {
  sql "DELETE FROM erp.credit_requests WHERE account_id LIKE 'C-9990%';
       DELETE FROM erp.orders WHERE account_id LIKE 'C-9990%';
       DELETE FROM crm.accounts WHERE id LIKE 'C-9990%'" || true
  if [ "${stub:-}" = 1 ]; then docker compose --profile stub rm -sf pipeline-stub >/dev/null 2>&1 || true; fi
}
trap cleanup EXIT
cleanup

PIPELINE_KIND=thật
if [ -z "$(docker ps -q --filter label=com.docker.compose.project=vin-day28 --filter label=com.docker.compose.service=pipeline)" ]; then
  stub=1 PIPELINE_KIND="GIẢ LẬP"
  docker compose --profile stub up -d --no-deps pipeline-stub >/dev/null 2>&1
fi

sql "INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd, updated_at) VALUES
       ('C-999001', 'Công ty Kiểm Thử A', 'Vùng kiểm thử', 'sme', 'active', 300000000, now()),
       ('C-999002', 'Công ty Kiểm Thử B', 'Vùng kiểm thử', 'mid', 'active', 900000000, now());
     INSERT INTO erp.orders (id, account_id, amount_vnd, status, updated_at) VALUES
       ('O-999001', 'C-999001', 50000000, 'confirmed', now()), ('O-999002', 'C-999001', 70000000, 'paid', now())"

AGENT_LITELLM_KEY=$(env_get AGENT_LITELLM_KEY)
RESEARCH_LITELLM_KEY=$(env_get RESEARCH_LITELLM_KEY)
IDEMPOTENCY_KEY="verify-mcp-$(date +%s)"
# Sự thật độc lập cho query_gold: bảng serving do bước publish ghi. Bản giả lập trả số cố định.
GOLD_EXPECTED="C-1001|120000000"
if [ -z "${stub:-}" ]; then
  GOLD_EXPECTED=$(sql "SELECT id || '|' || confirmed_total_vnd FROM serving.account_features WHERE confirmed_total_vnd > 0 ORDER BY id LIMIT 1")
  [ -n "$GOLD_EXPECTED" ] || { echo "RỚT  pipeline chưa công bố Gold lần nào, chờ DAG day28_cdc chạy xong"; exit 1; }
fi
export GOLD_EXPECTED
export AGENT_LITELLM_KEY RESEARCH_LITELLM_KEY IDEMPOTENCY_KEY PIPELINE_KIND
docker compose exec -T -e AGENT_LITELLM_KEY -e RESEARCH_LITELLM_KEY -e IDEMPOTENCY_KEY -e PIPELINE_KIND -e GOLD_EXPECTED \
  mcp-knowledge python - < <(cat scripts/verify_common.py scripts/verify_mcp.py)

echo "== Đối chiếu trực tiếp trong Postgres"
rows=$(sql "SELECT count(*) || '|' || min(status) FROM erp.credit_requests WHERE idempotency_key = '$IDEMPOTENCY_KEY'")
all=$(sql "SELECT count(*) FROM erp.credit_requests WHERE account_id LIKE 'C-9990%'")
[ "$rows" = "1|submitted" ] || { echo "RỚT  cùng key phải có đúng 1 dòng submitted, nhận $rows"; exit 1; }
echo "ĐẠT  cùng idempotency_key chỉ có 1 dòng submitted"
[ "$all" = 1 ] || { echo "RỚT  các lượt bị từ chối vẫn ghi dữ liệu: $all dòng"; exit 1; }
echo "ĐẠT  các lượt bị từ chối không ghi dòng nào"
echo "verify-mcp: đạt tất cả"
