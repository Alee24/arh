FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

# Install system dependencies for PostgreSQL, PyMuPDF, Tesseract/OCRmyPDF, and Playwright
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    libpq-dev \
    libxml2-dev \
    libxslt1-dev \
    tesseract-ocr \
    tesseract-ocr-eng \
    ghostscript \
    qpdf \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --upgrade pip && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu && \
    pip install -r /app/backend/requirements.txt && \
    python -m spacy download en_core_web_sm || true

# Install Playwright Chromium browser for JS-rendered repository fallback (best-effort)
RUN playwright install chromium && playwright install-deps chromium || true

COPY backend /app/backend
COPY repository_adapters /app/repository_adapters
COPY workers /app/workers
COPY scripts /app/scripts

RUN mkdir -p /app/datasets /app/logs && chmod +x /app/scripts/*.sh || true

EXPOSE 8000

CMD ["sh", "-c", "alembic -c backend/alembic.ini upgrade head && python scripts/init_db.py && uvicorn backend.app.main:app --host 0.0.0.0 --port 8000"]
