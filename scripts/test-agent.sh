#!/usr/bin/env bash
source "$(dirname "$0")/lib.sh"

if [ ! -f .env ]; then
  echo "Thiếu .env của stack Compose. Kiểm tra make up." >&2
  exit 1
fi
for name in ANALYST_PASSWORD VIEWER_PASSWORD PIPELINE_TOKEN LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY JWT_SECRET AGENT_LITELLM_KEY; do
  if [ -z "${!name-}" ]; then export "$name=$(env_get "$name")"; fi
done
export PIPELINE_URL=${PIPELINE_URL:-http://127.0.0.1:28116}
export LANGFUSE_BASE_URL=${LANGFUSE_BASE_URL:-http://127.0.0.1:28109}
export ACCEPTANCE_DSN=${ACCEPTANCE_DSN:-postgresql://agent_app:$(env_get APP_DB_PASSWORD)@postgres:5432/capstone}

exec "${PYTHON:-python}" -m tests.agent_acceptance --compose-data "$@"
