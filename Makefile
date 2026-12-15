# Windows: chạy từ Git Bash. Mọi target gọi lại nhiều lần đều an toàn.
SHELL := bash
.DEFAULT_GOAL := help
.PHONY: help env models up verify stop status

help: ## Liệt kê target
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*## /\t/'

env: ## Sinh .env với secret ngẫu nhiên (giữ giá trị đã có)
	@bash scripts/init-env.sh

models: ## Tải mô hình embedding vào ./models (một lần)
	@bash scripts/models.sh

up: ## Khởi động và chờ sẵn sàng
	@bash scripts/up.sh

verify: ## Kiểm từng chặng
	@bash scripts/verify-core.sh
	@bash scripts/verify-gateway.sh
	@bash scripts/verify-mcp.sh
	@bash scripts/verify-a2a.sh

stop: ## Dừng container, giữ dữ liệu
	@docker compose --profile "*" stop

status: ## Trạng thái container
	@docker compose --profile "*" ps -a
