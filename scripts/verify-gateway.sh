#!/usr/bin/env bash
# Kiểm LiteLLM và embedding. Phần gọi API chạy bằng Python trong container litellm
# để máy host không cần cài gì. Có gọi mô hình thật (hai lượt ngắn).
source "$(dirname "$0")/lib.sh"

AGENT_LITELLM_KEY=$(env_get AGENT_LITELLM_KEY)
KNOWLEDGE_LITELLM_KEY=$(env_get KNOWLEDGE_LITELLM_KEY)
export AGENT_LITELLM_KEY KNOWLEDGE_LITELLM_KEY

echo "== Gateway"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1:28108/health/liveliness || true)
[ "$code" = 200 ] && echo "ĐẠT  liveliness từ host (200)" || { echo "RỚT  liveliness từ host: $code"; exit 1; }
docker compose exec -T -e AGENT_LITELLM_KEY -e KNOWLEDGE_LITELLM_KEY litellm python - < scripts/verify_gateway.py

echo "== Cô lập vllm-embedding"
ports=$(docker inspect -f '{{json .HostConfig.PortBindings}}' "$(docker compose ps -q vllm-embedding | tr -d '\r')" | tr -d '\r')
case $ports in '{}' | null) echo "ĐẠT  không publish cổng" ;; *) echo "RỚT  có publish cổng: $ports"; exit 1 ;; esac
if docker compose exec -T vllm-embedding python3 -c "import socket; socket.create_connection(('1.1.1.1', 443), 4)" 2>/dev/null; then
  echo "RỚT  vllm-embedding ra được Internet"; exit 1
fi
echo "ĐẠT  không ra được Internet"
echo "verify-gateway: đạt tất cả"
