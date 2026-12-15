FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=65534:65534 . /app/agent_api
USER 65534:65534
EXPOSE 28101
CMD ["uvicorn", "agent_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "28101"]
