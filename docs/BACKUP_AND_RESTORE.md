# Backup and Restore Procedures

## Creating a Verified Backup

Run the included backup script from the project root while Docker Compose services are running:

```bash
chmod +x scripts/backup.sh scripts/restore.sh
./scripts/backup.sh ./backups
```

Each backup directory (`./backups/<UTC_TIMESTAMP>/`) contains:
- `arh_postgres.dump`: Custom-format PostgreSQL dump (`pg_dump --format=custom`)
- `datasets.tar.gz`: Complete archive of organized downloaded documents and prepared ML datasets
- `logs.tar.gz`: Application JSONL logs
- `SHA256SUMS.txt`: Cryptographic checksums for integrity verification

## Restoring from a Backup

```bash
./scripts/restore.sh ./backups/20261201T200000Z
```

The restore script verifies `SHA256SUMS.txt`, restores PostgreSQL with `pg_restore --clean --if-exists`, extracts `datasets.tar.gz`, and runs `alembic upgrade head`.

## Recommended Production Schedule

Schedule daily automated backups via cron or systemd timers and replicate `./backups` to off-host encrypted storage.
