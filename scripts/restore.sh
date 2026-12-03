#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: $0 <backup_directory>"
  exit 1
fi

SRC="$1"
if [ ! -f "${SRC}/arh_postgres.dump" ]; then
  echo "Error: ${SRC}/arh_postgres.dump not found."
  exit 1
fi

echo "[ARH Restore] Verifying backup checksums..."
if [ -f "${SRC}/SHA256SUMS.txt" ]; then
  (cd "${SRC}" && shasum -a 256 -c SHA256SUMS.txt)
fi

echo "[ARH Restore] Restoring PostgreSQL database..."
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < "${SRC}/arh_postgres.dump"

if [ -f "${SRC}/datasets.tar.gz" ]; then
  echo "[ARH Restore] Restoring datasets directory..."
  tar -xzf "${SRC}/datasets.tar.gz" -C .
fi

echo "[ARH Restore] Running Alembic upgrade head to verify schema..."
docker compose exec -T backend alembic -c backend/alembic.ini upgrade head

echo "[ARH Restore] Restore complete."
