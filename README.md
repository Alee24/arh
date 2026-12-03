# Academic Repository Harvester (ARH)

**Academic Repository Harvester (ARH)** is a production-ready research application for ethically discovering, filtering, downloading, organizing, and preparing publicly accessible university repository documents into reproducible machine learning datasets (with specialized provenance and leakage-prevention controls for human-vs-AI academic text research).

## Core Capabilities

- **Multi-Platform Repository Compatibility**: Modular adapters with automatic platform detection and priority discovery (`REST API -> OAI-PMH -> Structured Metadata & Sitemap -> HTML Crawling -> Playwright Browser Automation`) supporting:
  - DSpace 7 & 8 (HAL REST API)
  - DSpace 5 & 6 (Legacy REST API)
  - EPrints
  - InvenioRDM
  - Digital Commons (bepress)
  - OAI-PMH 2.0 repositories
  - Custom institutional repositories (BeautifulSoup, Scrapy, Playwright)
  - Direct academic document links
- **Precision Date Filtering & Provenance**: Independently tracks publication, submission, accession, availability, modification, and download dates. Never fabricates missing date components or substitutes download dates for publication dates.
- **Structured Research File Organization**: Organizes files cleanly into `datasets/<Institution>/<Community>/<Collection>/<YYYY>/<MM>/<YYYY-MM-DD>_<Document_Title>.<ext>` (with `YYYY`, `YYYY-MM`, and `Unknown_Date` handling and collision-safe stable hashes).
- **Resilient Background Download Engine (Celery + Redis)**: Concurrent per-repository rate-limited downloads, HTTP Range `.part` interrupted-download recovery, exponential backoff retries, pause/resume/cancel, SHA-256 duplicate detection, disk space monitoring, and magic-byte + PyMuPDF content validation (catching HTML error pages masquerading as PDFs).
- **Reproducible ML Dataset Builder**: PyMuPDF / python-docx / TXT extraction, optional Tesseract OCR, language & extraction quality scoring, optional removal of references/appendices/headers, exact & SimHash near-duplicate detection, provisional `candidate_human` historical cutoff labeling with provenance & manual review, leakage-free group-aware (`document`, `author`, `institution`) train/val/test splits, document- and paragraph-level JSONL/CSV exports, `manifest.json`, and `methodology_summary.md`.
- **Security & Responsible Harvesting**: SSRF protection, redirect validation, path traversal prevention, robots.txt compliance, conservative rate limits, bcrypt + JWT authentication, role-based access control (`admin`, `researcher`, `viewer`), and audit logging.

## Quick Start (Docker Compose)

1. Copy the environment template and set strong credentials:

```bash
cp .env.example .env
# Edit .env and replace ARH_SECRET_KEY and POSTGRES_PASSWORD
# Tip: openssl rand -hex 32
```

2. Build and launch the entire stack (PostgreSQL, Redis, FastAPI backend, Celery worker, Celery beat, React/Nginx frontend):

```bash
docker compose up -d --build
```

3. Verify service health:

```bash
docker compose ps
curl -f http://localhost:8000/api/health
```

4. Access the application:

- **Web Interface**: `http://localhost:8080`
- **API & Interactive OpenAPI Docs**: `http://localhost:8000/docs`

5. **Initial Account Setup**:
   - No default production credentials are hardcoded.
   - Open `http://localhost:8080` in your browser; when no users exist, ARH automatically displays the **Initial Administrator Account Setup** screen.
   - Alternatively, set `ARH_INIT_ADMIN_EMAIL` and `ARH_INIT_ADMIN_PASSWORD` in `.env` before first startup so `scripts/init_db.py` creates the initial admin automatically.

## Troubleshooting Commands

```bash
# View real-time logs across all services
docker compose logs -f backend worker frontend

# Run database migrations manually
docker compose exec backend alembic -c backend/alembic.ini upgrade head

# Check Celery worker connectivity
docker compose exec worker celery -A workers.celery_app:celery_app inspect ping

# Check PostgreSQL health
docker compose exec postgres pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"
```

## Running Automated Tests

```bash
pytest tests/unit tests/integration -v
```

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/BACKUP_AND_RESTORE.md](docs/BACKUP_AND_RESTORE.md), and [docs/RESPONSIBLE_HARVESTING.md](docs/RESPONSIBLE_HARVESTING.md) for complete operational guides.
