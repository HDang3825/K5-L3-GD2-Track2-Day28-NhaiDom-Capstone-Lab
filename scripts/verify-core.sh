#!/usr/bin/env bash
# Kiểm nhóm core từ bên ngoài. Thoát mã 1 nếu có mục rớt.
source "$(dirname "$0")/lib.sh"
fails=0

check() { # check "mô tả" "mong đợi" "thực tế"
  if [ "$2" = "$3" ]; then echo "ĐẠT  $1 ($3)"
  else echo "RỚT  $1: mong đợi '$2', nhận '$3'"; fails=$((fails + 1)); fi
}
sql() { docker compose exec -T postgres psql -U postgres -d "${2:-capstone}" -Atc "$1" 2>&1 | tr -d '\r'; }
# Chạy SQL bằng đúng tài khoản và mật khẩu của vai trò, qua TCP để mật khẩu được kiểm thật.
sql_as() { # sql_as vai_trò BIẾN_MẬT_KHẨU câu_lệnh
  PGPASSWORD=$(env_get "$2") docker compose exec -T -e PGPASSWORD postgres \
    psql -h postgres -U "$1" -d capstone -Atc "$3" 2>&1 | tr -d '\r' || true
}
denied() { grep -q 'permission denied' <<<"$1" && echo "từ chối" || echo "$1"; }
http() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$@" || true; }

echo "== Postgres"
check "wal_level" logical "$(sql 'SHOW wal_level')"
check "extension vector" 1 "$(sql "SELECT count(*) FROM pg_extension WHERE extname='vector'")"
check "đủ 5 database" 5 "$(sql "SELECT count(*) FROM pg_database WHERE datname IN ('capstone','airflow','litellm','langfuse','agent')")"
check "cdc có REPLICATION" t "$(sql "SELECT rolreplication FROM pg_roles WHERE rolname='cdc'")"
check "không vai trò ứng dụng nào là superuser" 0 "$(sql "SELECT count(*) FROM pg_roles WHERE rolsuper AND rolname IN ('cdc','ingest','agent_app','airflow','litellm','langfuse','agent_state')")"
check "đủ 3 bảng nguồn" 3 "$(sql "SELECT count(*) FROM pg_tables WHERE schemaname||'.'||tablename IN ('crm.accounts','erp.orders','erp.credit_requests')")"

echo "== Quyền tối thiểu (đăng nhập thật bằng từng vai trò)"
check "cdc đọc được crm.accounts" t "$(sql_as cdc CDC_PASSWORD 'SELECT count(*) >= 0 FROM crm.accounts')"
check "agent_app đọc được erp.orders" t "$(sql_as agent_app APP_DB_PASSWORD 'SELECT count(*) >= 0 FROM erp.orders')"
check "agent_app không sửa được crm.accounts" "từ chối" "$(denied "$(sql_as agent_app APP_DB_PASSWORD 'UPDATE crm.accounts SET credit_vnd = 0 WHERE false')")"
check "agent_app không sửa được credit_requests" "từ chối" "$(denied "$(sql_as agent_app APP_DB_PASSWORD "UPDATE erp.credit_requests SET status = 'approved' WHERE false")")"
check "agent_app không xóa được credit_requests" "từ chối" "$(denied "$(sql_as agent_app APP_DB_PASSWORD 'DELETE FROM erp.credit_requests WHERE false')")"
check "agent_app có quyền INSERT credit_requests" t "$(sql_as agent_app APP_DB_PASSWORD "SELECT has_table_privilege('erp.credit_requests','INSERT')")"
check "ingest không đọc được crm.accounts" "từ chối" "$(denied "$(sql_as ingest INGEST_DB_PASSWORD 'SELECT 1 FROM crm.accounts LIMIT 1')")"
check "ingest ghi được serving.account_features" "DELETE 0" "$(sql_as ingest INGEST_DB_PASSWORD 'DELETE FROM serving.account_features WHERE false')"
check "agent_app đọc được serving.account_features" t "$(sql_as agent_app APP_DB_PASSWORD 'SELECT count(*) >= 0 FROM serving.account_features')"
check "publication CDC có đủ 3 bảng" 3 "$(sql "SELECT count(*) FROM pg_publication_tables WHERE pubname='day28_publication'")"

echo "== MinIO"
check "health" 200 "$(http http://127.0.0.1:28103/minio/health/live)"
buckets=$(docker compose exec -T minio sh -c 'MC_HOST_l="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@127.0.0.1:9000" mc ls l' | tr -d '\r' | awk '{print $NF}' | sort | tr -d '\n')
check "đủ 3 bucket" "artifacts/lake/langfuse/" "$buckets"
check "chặn truy cập ẩn danh" 403 "$(http http://127.0.0.1:28103/lake/)"

echo "== Qdrant"
check "thiếu api-key" 401 "$(http http://127.0.0.1:28107/collections)"
# Header đi qua stdin để khóa không lộ trong danh sách tiến trình.
check "đúng api-key" 200 "$(printf 'header = "api-key: %s"\n' "$(env_get QDRANT_API_KEY)" | http -K - http://127.0.0.1:28107/collections)"

echo "== Compose"
ids=$(docker compose ps -aq | tr -d '\r')
if [ -z "$ids" ]; then
  check "có container để kiểm" "có" "không"
else
  check "mọi cổng host chỉ bind 127.0.0.1" 0 "$(docker compose ps --format '{{.Ports}}' | grep -cE '(0\.0\.0\.0|\[::\]):' || true)"
  check "mọi container có mem_limit" 0 "$(xargs docker inspect -f '{{.HostConfig.Memory}}' <<<"$ids" | tr -d '\r' | grep -cx 0 || true)"
fi

echo
if [ $fails -gt 0 ]; then echo "verify-core: $fails mục rớt"; exit 1; fi
echo "verify-core: đạt tất cả"
