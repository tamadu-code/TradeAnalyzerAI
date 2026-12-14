FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml PLAN.md ./
COPY config ./config
COPY src ./src
COPY web ./web

RUN pip install --no-cache-dir .

ENV PORT=8000
EXPOSE 8000

# Runs 24/7 on Railway, Render, Fly.io, or any Docker VPS
CMD ["sh", "-c", "uvicorn src.api.server:app --host 0.0.0.0 --port ${PORT:-8000}"]
