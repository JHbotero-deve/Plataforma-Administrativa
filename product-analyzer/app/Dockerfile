FROM python:3.12-slim-bookworm
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN opentelemetry-bootstrap -a install
COPY . .
RUN python -m compileall -q .
CMD ["sh", "-c", "exec opentelemetry-instrument uvicorn api:app --host 0.0.0.0 --port ${PORT:-8000}"]
