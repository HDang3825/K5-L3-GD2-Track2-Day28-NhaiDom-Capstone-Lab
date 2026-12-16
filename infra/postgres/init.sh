#!/bin/bash
# Tạo database, vai trò, schema. Mọi bước chạy lại được trên hệ đang có dữ liệu.
# Mật khẩu vai trò luôn được đồng bộ theo .env.
set -euo pipefail

run() { psql -X -q -v ON_ERROR_STOP=1 "$@"; }

# Mật khẩu được \getenv đọc trong SQL, không nằm trên dòng lệnh.
run -d postgres -f /init/01-roles.sql

# CREATE DATABASE không có IF NOT EXISTS nên kiểm tra trước.
create_db() {
  if [ -z "$(run -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = '$1'")" ]; then
    run -d postgres -c "CREATE DATABASE $1 OWNER $2"
  fi
  run -d postgres -c "REVOKE ALL ON DATABASE $1 FROM PUBLIC"
}
create_db capstone postgres
create_db airflow  airflow
create_db litellm  litellm
create_db langfuse langfuse
create_db agent    agent_state

run -d capstone -f /init/02-capstone.sql
run -d capstone -1 -f /schema.sql
echo "db-init: xong"
