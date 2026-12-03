# Deployment Guide

## Prerequisites

- Docker Engine 24+ and Docker Compose v2 (`docker compose`)
- Works identically on Windows (WSL2 / Docker Desktop), macOS, and Linux
- At least 4 GB RAM and sufficient storage mounted at `./datasets`

## Environment Configuration

1. Copy `.env.example` to `.env`.
2. Generate strong secrets:
   - `ARH_SECRET_KEY`: `openssl rand -hex 32`
   - `POSTGRES_PASSWORD`: `openssl rand -hex 24`
3. Set `ARH_ALLOWED_ORIGINS` to the exact origin(s) serving the frontend (e.g., `http://localhost:8080` or `https://arh.university.edu`).
4. Set `ARH_USER_AGENT` with your institutional research contact email so university repository administrators can reach you if needed.

## Starting the Stack

```bash
docker compose up -d --build
```

The `backend` container automatically runs `alembic -c backend/alembic.ini upgrade head` and `python scripts/init_db.py` before starting Uvicorn.

## Persistent Volumes

- `arh_postgres_data`: PostgreSQL 16 database files
- `arh_redis_data`: Redis 7 AOF persistence for Celery queues
- `./datasets:/app/datasets`: Downloaded academic documents and exported research datasets
- `./logs:/app/logs`: Structured JSONL application logs

## Local Development (Without Docker)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
alembic -c backend/alembic.ini upgrade head
uvicorn backend.app.main:app --reload --port 8000

# In a second terminal:
cd frontend
npm install
npm run dev
```
