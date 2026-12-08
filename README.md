# Academic Corpus Harvester & Research Dataset Builder (ARH)

Production-ready academic corpus collection and reproducible machine learning dataset preparation platform built for computational linguistics, stylometric analysis, and AI-generated text detection research.

## Core Capabilities

- **Four Selectable Operating Modes**
  - **Mode A — Excerpt Extraction Only (Default)**: Streams academic documents into temporary storage, extracts clean 100 / 250 / 500 / 1,000 / custom-word excerpts with full provenance, saves dataset rows to PostgreSQL, and deletes the temporary original file immediately. Includes automatic abandoned-file cleanup after failed or interrupted runs.
  - **Mode B — Full Document Download**: Permanently retains verified original documents (PDF, DOCX, DOC, TXT, RTF, ODT) organized by institution, community, collection, publication date, and title, with bulk ZIP download support.
  - **Mode C — Combined Collection**: Retains original academic documents and extracts structured research excerpts in a single pass.
  - **Mode D — Local Document Processing**: Upload local PDF/DOCX/TXT files or bulk-process a local directory under `datasets/` for excerpt extraction.
- **Repository Discovery & Built-In Directory Search**
  - Supports DSpace 5–8 (REST API + XMLUI/JSPUI HTML fallback), EPrints, InvenioRDM, Digital Commons, OAI-PMH 2.0, Custom Web (Sitemap/BS4/Scrapy/Playwright), and Direct Links.
  - Built-in Open Academic Repository Search (curated institutional directory + live OpenAlex repository lookup).
  - Respects `robots.txt`, rate limits, concurrency limits, SSRF validation, and access controls (never bypasses authentication, embargoes, or CAPTCHAs).
- **Intelligent Academic Document Segmentation & Content Exclusion**
  - Layout-aware PyMuPDF (PDF) and `python-docx` (Word) parsing with optional OCR (`ocrmypdf` / Tesseract).
  - Multi-signal section detection (front matter, title page, copyright, declaration, dedication, acknowledgments, abstract, TOC, lists of figures/tables/abbreviations, introduction, background, literature review, methodology, results, discussion, conclusions, recommendations, references, bibliography, appendix) with per-section confidence scores.
  - Configurable exclusion of tables, equations, programming code, captions, footnotes, repeating headers/footers, page numbers, watermarks, questionnaires, block quotes, corrupted OCR, boilerplate, and optional PII while preserving authentic original spelling, punctuation, capitalization, and grammar verbatim.
- **Reproducible Excerpt Extraction, Quality Validation & Deduplication**
  - Configurable 100, 250, 500, 1,000, and custom word counts with documented deterministic tokenization.
  - **Exact Word Count** and **Sentence-Preserving** modes; **Middle Body (30–70% of eligible body)**, **Seeded Random**, **Section-Specific**, and **Stratified** strategies; non-overlapping default and optional controlled **Nested Mode** (`overlap_group_id`).
  - 12-metric text quality validator + local `langid` language detection; exact SHA-256 + SimHash + MinHash duplicate clustering. Never uses AI-detection scores to filter `candidate_human` historical samples.
- **46-Column Research Dataset Export, Leak-Free ML Splits & 20 Stylometric Features**
  - Exports exact `datasets/<name>/human_candidates/{100,250,500,1000}_words.csv`, `combined_dataset.{csv,jsonl,parquet}`, `linguistic_features.csv`, `manifests/{dataset_manifest,collection_methodology,processing_configuration}.json`, `reports/{rejected_samples,duplicate_samples,extraction_errors,quality_report}.csv`, and optional `original_documents/`.
  - Union-Find leak-free splitting (70% train / 15% val / 15% test default) keeping documents, duplicate clusters, overlap groups, and optional authors/institutions strictly inside one split, with external university holdout support.
  - Optional anonymized export excluding author names and detected PII.

## Architecture

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, PostgreSQL 16, Celery + Redis 7
- **Parsing & NLP**: PyMuPDF (`fitz`), `python-docx`, `ocrmypdf` / Tesseract, `spaCy`, `langid`, `pandas`, `pyarrow`
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS (Light & Dark themes, zero emojis)
- **Deployment**: Docker Compose (`arh-postgres`, `arh-redis`, `arh-backend`, `arh-worker`, `arh-beat`, `arh-frontend`) behind Apache HTTPS reverse proxy.

## Quick Start (Docker Compose)

```bash
cp .env.example .env
# Edit POSTGRES_PASSWORD, ARH_JWT_SECRET, and ARH_API_PORT / ARH_WEB_PORT
docker compose build
docker compose up -d
```

Database migrations (`alembic -c backend/alembic.ini upgrade head`) run automatically on container startup.

## Running Automated Tests

```bash
PYTHONPATH=. pytest -v tests/
```

## Epistemic & Ethical Safeguards

- Historical documents predating the configured cutoff (e.g. `2021-01-01` preset) are provisionally labeled `candidate_human` with full date precision and provenance — never automatically classified as ground-truth `verified_human`.
- Missing dates are never fabricated; publication dates are stored independently from repository upload/accession dates.
- Extracting text from remote PDFs requires transferring file bytes over HTTP; Mode A minimizes permanent disk usage by streaming into temporary storage and deleting the source file immediately upon extraction completion.

## Known Limitations

- Scanned image-only PDFs require enabling the OCR toggle (`enable_ocr=true`), which increases per-document processing latency.
- Certain repositories without structured heading typography fall back to heuristic front/back-matter detection with reduced section confidence scores.
- Dependency-tree features (`mean_dependency_distance`) require the `en_core_web_sm` spaCy model; when absent, the stylometric extractor falls back cleanly to deterministic rule-based POS and clause-complexity estimation and records the exact fallback version in metadata.
