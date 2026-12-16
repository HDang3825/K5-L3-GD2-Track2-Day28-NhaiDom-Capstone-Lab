# Một image cho cả ba MCP server; MCP_SERVER chọn module chạy. Build context: ./services
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY mcp/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common/day28_auth.py .
COPY mcp/day28_mcp ./day28_mcp
USER 65534:65534
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn day28_mcp.${MCP_SERVER}:app --host 0.0.0.0 --port 8000 --no-access-log"]
