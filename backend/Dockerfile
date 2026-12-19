# syntax=docker/dockerfile:1

# ---- build: resolve dependencies into a virtualenv with uv --------------------
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ---- runtime: slim image, non-root user --------------------------------------
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    UPLOAD_DIR=/app/uploads
# Tesseract OCR reads scanned PDFs and photos during document verification.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 tradexa \
 && useradd --system --uid 10001 --gid tradexa --home-dir /app --shell /usr/sbin/nologin tradexa
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=tradexa:tradexa alembic.ini ./
COPY --chown=tradexa:tradexa alembic ./alembic
COPY --chown=tradexa:tradexa app ./app
COPY --chown=tradexa:tradexa scripts ./scripts
RUN mkdir -p /app/uploads && chown tradexa:tradexa /app/uploads
USER tradexa
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --no-access-log"]
