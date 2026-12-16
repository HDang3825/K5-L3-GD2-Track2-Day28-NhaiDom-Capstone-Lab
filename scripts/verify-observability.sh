#!/usr/bin/env bash
# Kiểm Prometheus, Grafana, Langfuse và các kho phía sau. Có gọi mô hình thật một lượt ngắn
# nếu LiteLLM đang chạy, để xác nhận trace tới Langfuse.
source "$(dirname "$0")/lib.sh"
fails=0
check() {
  if [ "$2" = "$3" ]; then echo "ĐẠT  $1 ($3)"
  else echo "RỚT  $1: mong đợi '$2', nhận '$3'"; fails=$((fails + 1)); fi
}
running() { [ -n "$(docker compose ps -q --status running "$1" 2>/dev/null)" ]; }

echo "== Kho phía sau"
check "redis cần mật khẩu" 1 "$(docker compose exec -T -e REDISCLI_AUTH= redis redis-cli ping 2>&1 | grep -c NOAUTH)"
check "clickhouse từ chối mật khẩu sai" 1 "$(docker compose exec -T clickhouse clickhouse-client --user langfuse --password sai -q 'SELECT 1' 2>&1 | grep -c 'Authentication failed')"

echo "== Prometheus"
targets=$(curl -s --max-time 20 'http://127.0.0.1:28106/api/v1/query?query=up' | grep -oE '"job":"[^"]+"\},"value":\[[^]]+\]' | sed -E 's/"job":"([^"]+)".*"([01])"\]/\1 \2/')
check "đủ 10 target" 10 "$(grep -c . <<<"$targets")"
for job in prometheus qdrant litellm mcp-data mcp-knowledge mcp-actions research-agent pipeline agent-api sandbox-runner; do
  [ "$job" = prometheus ] || running "$job" || { echo "----  target $job: service không chạy trong lần kiểm này"; continue; }
  check "target $job up" 1 "$(sed -n "s/^$job //p" <<<"$targets")"
done

rules=$(curl -s --max-time 20 'http://127.0.0.1:28106/api/v1/rules')
check "rule AgentAvailabilityLow đã nạp" 1 "$(grep -c '"name":"AgentAvailabilityLow"' <<<"$rules")"
check "rule PipelineStalled đã nạp" 1 "$(grep -c '"name":"PipelineStalled"' <<<"$rules")"

echo "== Grafana"
auth() { printf 'user = "admin:%s"\n' "$(env_get GRAFANA_ADMIN_PASSWORD)"; }
check "datasource Prometheus hoạt động" OK "$(auth | curl -s --max-time 20 -K - http://127.0.0.1:28105/api/datasources/uid/prometheus/health | grep -oE '"status":"[A-Z]+"' | cut -d'"' -f4)"
dashboard=$(auth | curl -s --max-time 20 -K - http://127.0.0.1:28105/api/dashboards/uid/day28-operations)
panels=$( { grep -oE '"type":"timeseries"' <<<"$dashboard" || true; } | wc -l)
check "dashboard Day 28 có ít nhất 12 panel" có "$([ "$panels" -ge 12 ] && echo có || echo không)"
check "không cho truy cập ẩn danh" 401 "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:28105/api/search)"

echo "== Langfuse"
langfuse() { printf 'user = "%s:%s"\n' "$(env_get LANGFUSE_PUBLIC_KEY)" "$(env_get LANGFUSE_SECRET_KEY)" | curl -s --max-time 20 -K - "http://127.0.0.1:28109$1"; }
check "khóa project dùng được" 1 "$(langfuse /api/public/projects | grep -c '"id":"day28"')"
if running litellm; then
  since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  AGENT_LITELLM_KEY=$(env_get AGENT_LITELLM_KEY) docker compose exec -T -e AGENT_LITELLM_KEY litellm python - <<'PY'
import json, os, urllib.request
body = {"model": "llm", "max_tokens": 500, "messages": [{"role": "user", "content": "Trả lời đúng một từ: xin chào"}]}
request = urllib.request.Request("http://127.0.0.1:4000/v1/chat/completions", data=json.dumps(body).encode(),
    headers={"Authorization": "Bearer " + os.environ["AGENT_LITELLM_KEY"], "Content-Type": "application/json"})
urllib.request.urlopen(request, timeout=120).read()
PY
  traces=0
  for _ in $(seq 1 36); do
    traces=$(langfuse "/api/public/traces?limit=1&fromTimestamp=$since" | grep -oE '"totalItems":[0-9]+' | cut -d: -f2)
    [ "${traces:-0}" -gt 0 ] && break
    sleep 5
  done
  check "lượt chat qua LiteLLM có trace trong Langfuse" có "$([ "${traces:-0}" -gt 0 ] && echo có || echo không)"
else
  echo "----  trace LiteLLM: litellm không chạy trong lần kiểm này"
fi

if [ $fails -gt 0 ]; then echo "verify-observability: $fails mục rớt"; exit 1; fi
echo "verify-observability: đạt tất cả"
