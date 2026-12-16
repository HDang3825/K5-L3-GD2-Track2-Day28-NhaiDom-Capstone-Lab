FROM python:3.11-slim
WORKDIR /app
COPY agent_api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=65534:65534 agent_api /app/agent_api
COPY --chown=65534:65534 services/common/day28_auth.py /app/services/common/day28_auth.py
USER 65534:65534
EXPOSE 8000
CMD ["uvicorn", "agent_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
