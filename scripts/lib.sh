# Dùng chung cho các script. Nạp bằng: source "$(dirname "$0")/lib.sh"
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Git Bash đổi /đường/dẫn trong tham số docker thành đường dẫn Windows; tắt đi.
export MSYS_NO_PATHCONV=1
# Nhóm service đang bật. Core luôn bật, nhiều nhóm cách nhau bằng dấu phẩy; `PROFILES= make up` chỉ chạy core.
export COMPOSE_PROFILES=${PROFILES-gateway,data,agents,observability}
if [ "${LAPTOP:-0}" = 1 ]; then
  export COMPOSE_PATH_SEPARATOR=:
  export COMPOSE_FILE=compose.yaml:compose.laptop.yaml
fi

has_profile() { [[ ",$COMPOSE_PROFILES," == *",$1,"* ]]; }

# Service đang bật nhưng repo chưa có mã để build. In mỗi dòng một tên.
services_without_code() {
  local svc
  for svc in agent-api sandbox-runner; do
    if has_profile agents && [ ! -f "${svc//-/_}/Dockerfile" ]; then echo "$svc"; fi
  done
}

# Service đang bật và chạy được.
enabled_services() {
  docker compose config --services | tr -d '\r' | sort | grep -vxF -f <(services_without_code; echo '#') || true
}

env_get() { sed -n "s/^$1=//p" .env | tail -1 | tr -d '\r'; }

# In "<service> <trạng thái>" cho mọi service của enabled_services.
# Service chạy một lần (restart: "no") chỉ xong khi đã thoát, nên lúc đang chạy được báo là starting.
# Trạng thái: healthy | unhealthy | crashloop | starting | running | exited:<mã> | missing
service_states() {
  local svc id
  for svc in $(enabled_services); do
    id=$(docker compose ps -aq "$svc" | tr -d '\r' | head -1)
    if [ -z "$id" ]; then echo "$svc missing"; continue; fi
    echo "$svc $(docker inspect -f '{{if eq .State.Status "running"}}{{if .State.Health}}{{if and (ne .State.Health.Status "healthy") (ge .RestartCount 3)}}crashloop{{else}}{{.State.Health.Status}}{{end}}{{else if eq .HostConfig.RestartPolicy.Name "no"}}starting{{else}}running{{end}}{{else}}{{.State.Status}}:{{.State.ExitCode}}{{end}}' "$id" | tr -d '\r')"
  done
}
