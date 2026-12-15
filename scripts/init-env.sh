#!/usr/bin/env bash
# Sinh .env từ .env.example. Chỉ điền biến còn thiếu hoặc trống, không bao giờ đổi giá trị đã có.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

rand() { od -An -N16 -tx1 /dev/urandom | tr -d ' \n'; }

touch .env
chmod 600 .env
# Trình soạn thảo trên Windows có thể để lại CRLF hoặc thiếu xuống dòng cuối.
if grep -q $'\r' .env; then content=$(tr -d '\r' < .env); printf '%s\n' "$content" > .env; fi
if [ -s .env ] && [ -n "$(tail -c1 .env)" ]; then echo >> .env; fi

added=0
while IFS= read -r line; do
  line=${line%$'\r'}
  [[ $line =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]] || continue
  name=${BASH_REMATCH[1]} value=${BASH_REMATCH[2]}
  case $name in LLM_*) continue ;; esac            # thuộc .llm.env
  grep -qE "^${name}=.+" .env && continue
  if [ -z "$value" ]; then
    value=$(rand)
    case $name in
      LITELLM_MASTER_KEY | *_LITELLM_KEY) value="sk-$value" ;;  # LiteLLM yêu cầu tiền tố sk-
      LANGFUSE_PUBLIC_KEY) value="pk-lf-$value" ;;
      LANGFUSE_SECRET_KEY) value="sk-lf-$value" ;;
      LANGFUSE_ENCRYPTION_KEY) value="$value$(rand)" ;;          # đúng 64 ký tự hex
      AIRFLOW_FERNET_KEY) value=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_') ;;
    esac
  fi
  if grep -q "^${name}=" .env; then
    sed -i "s|^${name}=.*|${name}=${value}|" .env
  else
    printf '%s=%s\n' "$name" "$value" >> .env
  fi
  added=$((added + 1))
done < .env.example
echo "init-env: thêm ${added} biến vào .env"
