# Build context: ./services
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY research-agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common/day28_auth.py research-agent/research.py research-agent/app.py ./
USER 65534:65534
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
