# Stage 1: Build React + TypeScript + Vite Voice Operations Console
FROM node:22-alpine AS web-builder
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Stage 2: FastAPI + WebSocket Voice Server
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts
COPY run.py .
COPY --from=web-builder /web/dist ./web/dist

RUN useradd --create-home --shell /bin/sh appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app/data

USER appuser

ENV PORT=5000
ENV DATABASE_PATH=/app/data/call_agent.db
EXPOSE 5000

CMD ["sh", "-c", "uvicorn run:app --host 0.0.0.0 --port ${PORT:-5000}"]
