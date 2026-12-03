#!/usr/bin/env bash
set -euo pipefail

BACKUP_ROOT="${1:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="${BACKUP_ROOT}/${TIMESTAMP}"
mkdir -p "${DEST}"

echo "[ARH Backup] Writing backup to ${DEST}"

# 1. PostgreSQL dump via Docker Compose
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "${DEST}/arh_postgres.dump"

# 2. Archive datasets directory (downloaded documents + prepared datasets)
tar -czf "${DEST}/datasets.tar.gz" -C . datasets

# 3. Archive logs
tar -czf "${DEST}/logs.tar.gz" -C . logs

# 4. Generate SHA-256 manifest of backup artifacts
(cd "${DEST}" && shasum -a 256 arh_postgres.dump datasets.tar.gz logs.tar.gz > SHA256SUMS.txt)

echo "[ARH Backup] Completed successfully: ${DEST}"
