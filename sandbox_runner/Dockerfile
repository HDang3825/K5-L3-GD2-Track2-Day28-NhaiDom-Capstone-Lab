FROM python:3.11-slim
WORKDIR /app
COPY sandbox_runner/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sandbox_runner /app/sandbox_runner
CMD ["uvicorn", "sandbox_runner.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
