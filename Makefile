# Windows: chạy từ Git Bash. Chọn nhóm: PROFILES=gateway,agents make up (nhóm khác: data, observability).
# Mọi target gọi lại nhiều lần đều an toàn.
SHELL := bash
.DEFAULT_GOAL := help
.PHONY: help env models up verify test stop status

help: ## Liệt kê target
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*## /\t/'

env: ## Sinh .env với secret ngẫu nhiên (giữ giá trị đã có)
	@bash scripts/init-env.sh

models: ## Tải mô hình embedding vào ./models (một lần)
	@bash scripts/models.sh

up: ## Khởi động và chờ sẵn sàng
	@bash scripts/up.sh

verify: ## Kiểm từng chặng
	@bash scripts/verify.sh

test: ## Chạy 10 case nghiệm thu Agent API
	@bash scripts/test-agent.sh

stop: ## Dừng container, giữ dữ liệu
	@docker compose --profile "*" stop

status: ## Trạng thái container
	@docker compose --profile "*" ps -a
