#!/usr/bin/env bash
# Kiểm CDC -> Airflow -> Gold đầu cuối bằng khách thử C-998001: thêm, vượt trần, xóa.
# Các DAG chạy theo lịch thật nên mất vài phút. Trong lúc vượt trần, Gold tạm ngừng công bố.
source "$(dirname "$0")/lib.sh"
fails=0
ACCOUNT=C-998001
WAIT=${DATA_WAIT_SECONDS:-420}

check() {
  if [ "$2" = "$3" ]; then echo "ĐẠT  $1 ($3)"
  else echo "RỚT  $1: mong đợi '$2', nhận '$3'"; fails=$((fails + 1)); fi
}
sql() { docker compose exec -T postgres psql -U postgres -d "${2:-capstone}" -v ON_ERROR_STOP=1 -Atqc "$1" 2>&1 | tr -d '\r'; }
# Khóa đi qua stdin để không lộ trong danh sách tiến trình.
api() { printf 'header = "Authorization: Bearer %s"\n' "$(env_get PIPELINE_TOKEN)" | curl -s -K - --max-time 60 "http://127.0.0.1:28116$1" || true; }
field() { grep -oE "\"$1\": ?\"?[^,\"}]+" | head -1 | sed -E 's/.*: ?"?//'; }
wait_for() { # wait_for "mong đợi" lệnh... ; in giá trị cuối
  local want=$1 got="" end=$((SECONDS + WAIT)); shift
  while [ $SECONDS -lt $end ]; do got=$("$@"); [ "$got" = "$want" ] && break; sleep 5; done
  echo "$got"
}
cleanup() { sql "DELETE FROM crm.accounts WHERE id = '$ACCOUNT'" >/dev/null || true; }
trap cleanup EXIT

echo "== Kafka và Debezium"
status=$(curl -s --max-time 20 http://127.0.0.1:28115/connectors/day28-cdc/status || true)
check "connector và task đều RUNNING" 2 "$(grep -o '"state":"RUNNING"' <<<"$status" | wc -l | tr -d ' ')"
config=$(curl -s --max-time 20 http://127.0.0.1:28115/connectors/day28-cdc/config || true)
check "REST của Connect không lộ mật khẩu cdc" 0 "$(grep -cF -- "$(env_get CDC_PASSWORD)" <<<"$config" || true)"
check "đủ 3 topic vin.*" 3 "$(docker compose exec -T -e KAFKA_HEAP_OPTS=-Xmx128m kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list | grep -cE '^vin\.(crm\.accounts|erp\.orders|erp\.credit_requests)')"

echo "== Airflow"
health=$(curl -s --max-time 20 http://127.0.0.1:28102/health || true)
check "metadatabase và scheduler healthy" "healthy healthy" "$(sed -E 's/.*"metadatabase": ?\{"status": ?"([a-z]+)".*/\1/' <<<"$(tr -d '\n' <<<"$health")") $(tr -d '\n ' <<<"$health" | grep -oE '"scheduler":\{[^}]*' | grep -oE '"status":"[a-z]+"' | cut -d'"' -f4)"
check "không có DAG lỗi import" 0 "$(sql 'SELECT count(*) FROM import_error' airflow)"
check "hai DAG đang bật" 2 "$(sql "SELECT count(*) FROM dag WHERE dag_id IN ('day28_cdc','day28_documents') AND NOT is_paused" airflow)"

echo "== Gold công bố lần đầu"
published() { [ -n "$(api /publication | field gold_version)" ] && echo có || echo chưa; }
check "đã có phiên bản Gold" có "$(wait_for có published)"
check "số khách trong serving khớp CRM" "$(sql 'SELECT count(*) FROM crm.accounts')" "$(sql 'SELECT count(*) FROM serving.account_features')"
check "doanh thu serving khớp SQL trên nguồn" "$(sql "SELECT sum(amount_vnd) FROM erp.orders WHERE status IN ('confirmed','paid')")" "$(sql 'SELECT sum(confirmed_total_vnd) FROM serving.account_features')"

echo "== Sửa nguồn (qua Debezium, Kafka và DAG theo lịch)"
credit() { api "/facts/$ACCOUNT" | field credit_vnd; }
v0=$(api /publication | field gold_version)
started=$SECONDS
sql "INSERT INTO crm.accounts VALUES ('$ACCOUNT', 'Công ty Kiểm Thử CDC', 'Hà Nội', 'sme', 'active', 90000000, now())"
check "khách mới xuất hiện trong Gold" 90000000 "$(wait_for 90000000 credit)"
v1=$(api /publication | field gold_version)
check "gold_version tăng" có "$([ "$v1" -gt "$v0" ] && echo có || echo "$v0 -> $v1")"
echo "     $v0 -> $v1 sau $((SECONDS - started))s"

since=$(sql 'SELECT now()' airflow)
contract() { sql "SELECT state FROM task_instance WHERE dag_id='day28_cdc' AND task_id='$1' AND state='$2' AND end_date > '$since' LIMIT 1" airflow; }
sql "UPDATE crm.accounts SET credit_vnd = 401000000, updated_at = now() WHERE id = '$ACCOUNT'"
check "vượt trần: contract_check failed" failed "$(wait_for failed contract contract_check failed)"
check "vượt trần: silver_to_gold upstream_failed" upstream_failed "$(wait_for upstream_failed contract silver_to_gold upstream_failed)"
check "vượt trần: Gold giữ nguyên phiên bản và giá trị" "$v1 90000000" "$(api /publication | field gold_version) $(credit)"

sql "DELETE FROM crm.accounts WHERE id = '$ACCOUNT'"
gone() { printf 'header = "Authorization: Bearer %s"\n' "$(env_get PIPELINE_TOKEN)" | curl -s -o /dev/null -w '%{http_code}' -K - "http://127.0.0.1:28116/facts/$ACCOUNT"; }
check "xóa nguồn: khách biến mất khỏi Gold, công bố lại được" 404 "$(wait_for 404 gone)"

echo "== Tài liệu"
points() { [ "$(printf 'header = "api-key: %s"\n' "$(env_get QDRANT_API_KEY)" | curl -s -K - http://127.0.0.1:28107/collections/docs | grep -oE '"points_count":[0-9]+' | cut -d: -f2)" -ge 40 ] 2>/dev/null && echo đủ || echo thiếu; }
check "Qdrant có ít nhất 40 tài liệu" đủ "$(wait_for đủ points)"

if [ $fails -gt 0 ]; then echo "verify-data: $fails mục rớt"; exit 1; fi
echo "verify-data: đạt tất cả"
