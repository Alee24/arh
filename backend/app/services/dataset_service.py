from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import random
import re
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ALREADY_COMPRESSED_EXTS = {".pdf", ".parquet", ".zip", ".gz", ".bz2", ".xz", ".png", ".jpg", ".jpeg", ".webp", ".docx"}
BUNDLE_ZIP_NAME = "_dataset_bundle.zip"


def ensure_dataset_bundle_zip(export_root: Path, *, force_rebuild: bool = False) -> Path:
    """Build (or return cached) dataset ZIP archive on disk so downloads stream directly
    via FileResponse with zero RAM buffering and sub-second start latency."""
    export_root = export_root.resolve()
    zip_path = export_root / BUNDLE_ZIP_NAME
    if not force_rebuild and zip_path.is_file() and zip_path.stat().st_size > 22:
        # Check if core manifest/dataset file is newer than cached zip
        zip_mtime = zip_path.stat().st_mtime
        newest_src = 0.0
        for probe in (
            export_root / "manifest.json",
            export_root / "human_candidates" / "combined_dataset.csv",
            export_root / "research_dataset" / "exports" / "dataset_manifest.json",
        ):
            if probe.is_file():
                newest_src = max(newest_src, probe.stat().st_mtime)
        if zip_mtime >= newest_src:
            return zip_path

    tmp_zip = export_root / f".bundle_tmp_{uuid.uuid4().hex[:10]}.zip"
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as zf:
            for file_path in sorted(export_root.rglob("*")):
                if not file_path.is_file():
                    continue
                if file_path.name == BUNDLE_ZIP_NAME or file_path.name.startswith(".bundle_tmp_"):
                    continue
                arcname = file_path.relative_to(export_root).as_posix()
                comp = zipfile.ZIP_STORED if file_path.suffix.lower() in ALREADY_COMPRESSED_EXTS else zipfile.ZIP_DEFLATED
                zf.write(file_path, arcname=arcname, compress_type=comp)
        os.replace(tmp_zip, zip_path)
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass
    return zip_path

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.security import safe_resolve_within, sanitize_path_segment
from backend.app.db.session import SessionLocal
from backend.app.models.models import (
    AcademicSubmission,
    DatasetLabel,
    DatasetMembership,
    DocumentFile,
    ExtractedExcerpt,
    ProcessingJob,
    ResearchDataset,
)
from backend.app.services.corpus_pipeline import (
    export_excerpts_dataset_bundle,
    process_local_file_for_excerpts,
)
from backend.app.services.research_export_service import export_research_dataset_bundle
from backend.app.services.date_service import check_historical_cutoff, evaluate_date_filter
from backend.app.services.discovery_service import get_submission_dates_map

logger = logging.getLogger(__name__)


def extract_text_from_document(
    file_path: Path,
    detected_format: str,
    *,
    enable_ocr: bool = False,
) -> Tuple[List[str], bool, Optional[str]]:
    """Extract text per page from PDF, DOCX, or TXT. Returns (pages_text, used_ocr, error_message)."""
    fmt = (detected_format or file_path.suffix.lstrip(".")).lower()
    used_ocr = False

    if not file_path.exists():
        return [], False, f"File not found on disk: {file_path}"

    try:
        if fmt == "pdf":
            import fitz  # PyMuPDF

            pages: List[str] = []
            with fitz.open(str(file_path)) as doc:
                for page in doc:
                    txt = page.get_text("text") or ""
                    if enable_ocr and len(txt.strip()) < 40:
                        try:
                            import pytesseract
                            from PIL import Image
                            import io

                            settings = get_settings()
                            pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
                            pix = page.get_pixmap(dpi=200)
                            img = Image.open(io.BytesIO(pix.tobytes("png")))
                            ocr_txt = pytesseract.image_to_string(img) or ""
                            if len(ocr_txt.strip()) > len(txt.strip()):
                                txt = ocr_txt
                                used_ocr = True
                        except Exception as ocr_exc:
                            logger.debug("OCR fallback skipped on %s: %s", file_path.name, ocr_exc)
                    pages.append(txt)
            return pages, used_ocr, None

        if fmt == "docx":
            import docx

            d = docx.Document(str(file_path))
            paras = [p.text for p in d.paragraphs if p.text and p.text.strip()]
            return ["\n\n".join(paras)], False, None

        if fmt in {"txt", "rtf"}:
            content = file_path.read_text(encoding="utf-8", errors="replace")
            return [content], False, None

        return [], False, f"Text extraction not supported for format '{fmt}'."
    except Exception as exc:
        return [], used_ocr, f"Extraction error ({type(exc).__name__}): {exc}"


def assess_extraction_quality(text: str, page_count: int = 1) -> float:
    """Return a quality score in [0.0, 1.0] measuring readability and extraction fidelity."""
    if not text or not text.strip():
        return 0.0
    total_chars = len(text)
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\n\t\r")
    alnum = sum(1 for ch in text if ch.isalnum())
    replacement = text.count("\ufffd")
    words = re.findall(r"\b\w+\b", text)
    avg_words_per_page = len(words) / max(page_count, 1)

    printable_ratio = printable / max(total_chars, 1)
    alnum_ratio = min(alnum / max(total_chars, 1) / 0.72, 1.0)
    repl_penalty = min(replacement / max(total_chars, 1) * 10.0, 0.5)
    density_score = min(avg_words_per_page / 120.0, 1.0)

    score = (0.35 * printable_ratio + 0.30 * alnum_ratio + 0.35 * density_score) - repl_penalty
    return round(max(0.0, min(1.0, score)), 4)


_LANG_STOPWORDS: Dict[str, Set[str]] = {
    "en": {"the", "and", "of", "to", "in", "is", "for", "that", "with", "this", "from", "are", "was", "study", "research"},
    "fr": {"le", "la", "les", "de", "des", "du", "et", "dans", "pour", "est", "une", "que", "qui", "sur", "avec"},
    "es": {"el", "la", "los", "las", "de", "del", "en", "que", "por", "para", "con", "una", "como", "estudio", "investigacion"},
    "de": {"der", "die", "das", "und", "in", "von", "zu", "den", "mit", "ist", "eine", "auf", "fur", "des", "im"},
    "pt": {"de", "da", "do", "em", "para", "com", "uma", "que", "por", "dos", "das", "como", "mais", "estudo", "pesquisa"},
    "sw": {"na", "ya", "wa", "kwa", "katika", "ni", "la", "za", "au", "kama", "hivyo", "kutoka", "utafiti", "chuo"},
    "it": {"il", "la", "di", "che", "per", "con", "una", "del", "della", "sono", "nel", "nella", "degli", "studio"},
    "nl": {"de", "het", "een", "van", "en", "in", "op", "voor", "met", "zijn", "dat", "wordt", "onderzoek"},
}


def detect_language_safe(text: str) -> str:
    sample = (text or "").strip()[:4000]
    if len(sample) < 30:
        return "unknown"
    try:
        from langdetect import DetectorFactory, detect

        DetectorFactory.seed = 0
        return str(detect(sample))
    except Exception:
        pass

    # Script-based detection for non-Latin academic scripts
    if any("\u0600" <= ch <= "\u06ff" for ch in sample):
        return "ar"
    if any("\u0400" <= ch <= "\u04ff" for ch in sample):
        return "ru"
    if any("\u4e00" <= ch <= "\u9fff" for ch in sample):
        return "zh"
    if any("\u0900" <= ch <= "\u097f" for ch in sample):
        return "hi"

    tokens = re.findall(r"[a-z]+", sample.lower())
    if not tokens:
        return "unknown"
    token_counts = Counter(tokens)
    best_lang = "unknown"
    best_score = 0
    for lang, stops in _LANG_STOPWORDS.items():
        score = sum(token_counts[w] for w in stops if w in token_counts)
        if score > best_score:
            best_score = score
            best_lang = lang
    if best_score >= 2:
        return best_lang
    ascii_ratio = sum(1 for c in sample if ord(c) < 128) / max(len(sample), 1)
    return "en" if ascii_ratio > 0.92 else "unknown"


def clean_academic_text(
    pages: List[str],
    *,
    remove_repetitive_headers: bool = True,
    remove_references: bool = True,
    remove_appendices: bool = True,
) -> str:
    """Clean extracted academic pages while preserving original extracted text separately."""
    cleaned_pages = list(pages)

    # 1. Remove repetitive running headers/footers appearing on >= 40% of pages (when >= 3 pages)
    if remove_repetitive_headers and len(cleaned_pages) >= 3:
        first_lines = Counter()
        last_lines = Counter()
        split_pages = []
        for p in cleaned_pages:
            lines = [ln.strip() for ln in p.splitlines() if ln.strip()]
            split_pages.append(lines)
            if lines:
                first_lines[lines[0]] += 1
                last_lines[lines[-1]] += 1
        threshold = max(2, int(len(cleaned_pages) * 0.4))
        rep_headers = {ln for ln, cnt in first_lines.items() if cnt >= threshold and len(ln) <= 140}
        rep_footers = {ln for ln, cnt in last_lines.items() if cnt >= threshold and len(ln) <= 140}
        rebuilt: List[str] = []
        for lines in split_pages:
            if lines and lines[0] in rep_headers:
                lines = lines[1:]
            if lines and lines[-1] in rep_footers:
                lines = lines[:-1]
            # Strip standalone page numbers
            lines = [ln for ln in lines if not re.match(r"^(?:page\s*)?\d{1,4}$", ln, re.IGNORECASE)]
            rebuilt.append("\n".join(lines))
        cleaned_pages = rebuilt

    full_text = "\n\n".join(cleaned_pages)
    # Normalize whitespace & hyphenated linebreaks
    full_text = re.sub(r"(\w)-\n(\w)", r"\1\2", full_text)
    full_text = re.sub(r"\r\n?", "\n", full_text)

    # 2. Optionally remove References / Bibliography section (when appearing in latter half)
    if remove_references:
        ref_matches = list(
            re.finditer(
                r"(?im)^\s*(?:\d+\.?\s+)?(references|bibliography|works\s+cited|literature\s+cited)\s*$",
                full_text,
            )
        )
        if ref_matches:
            last_match = ref_matches[-1]
            if last_match.start() >= len(full_text) * 0.45:
                full_text = full_text[: last_match.start()].rstrip()

    # 3. Optionally remove Appendices (when appearing in latter half)
    if remove_appendices:
        app_matches = list(
            re.finditer(
                r"(?im)^\s*(appendix(?:\s+[a-z0-9]+)?|appendices)\b.*$",
                full_text,
            )
        )
        if app_matches:
            for m in app_matches:
                if m.start() >= len(full_text) * 0.50:
                    full_text = full_text[: m.start()].rstrip()
                    break

    full_text = re.sub(r"\n{3,}", "\n\n", full_text).strip()
    return full_text


def compute_simhash(text: str, bits: int = 64) -> int:
    """Compute 64-bit SimHash over word 3-shingles for near-duplicate detection."""
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    if not tokens:
        return 0
    shingles = (
        [" ".join(tokens[i : i + 3]) for i in range(max(len(tokens) - 2, 1))]
        if len(tokens) >= 3
        else tokens
    )
    vec = [0] * bits
    for sh in shingles:
        digest = int(hashlib.md5(sh.encode("utf-8")).hexdigest()[:16], 16)
        for i in range(bits):
            if (digest >> i) & 1:
                vec[i] += 1
            else:
                vec[i] -= 1
    fingerprint = 0
    for i in range(bits):
        if vec[i] > 0:
            fingerprint |= 1 << i
    return fingerprint


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def split_into_paragraphs(text: str, min_words: int = 25) -> List[str]:
    raw_paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n+", text or "")]
    return [p for p in raw_paras if len(p.split()) >= min_words]


def assign_leakage_free_splits(
    records: List[Dict[str, Any]],
    *,
    group_by: str = "document",  # document, author, institution
    train_ratio: float = 0.8,
    val_ratio: float = 0.1,
    test_ratio: float = 0.1,
    seed: int = 42,
) -> Dict[int, Tuple[str, str]]:
    """Assign each document_file_id -> (split_name, group_key) while strictly preventing data leakage.

    Guarantees:
    - Exact & near-duplicate clusters ALWAYS stay in the same split.
    - All paragraphs from the same document inherit the document's split.
    - When group_by='author', all documents sharing any author stay in the same split (via Union-Find).
    - When group_by='institution', all documents from the same institution stay in the same split.
    """
    # Union-Find over document_file_ids
    parent: Dict[int, int] = {r["doc_id"]: r["doc_id"] for r in records}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Always union by submission_id and duplicate_cluster_id
    by_submission: Dict[int, List[int]] = defaultdict(list)
    by_cluster: Dict[str, List[int]] = defaultdict(list)
    by_author: Dict[str, List[int]] = defaultdict(list)
    by_inst: Dict[str, List[int]] = defaultdict(list)

    for r in records:
        did = r["doc_id"]
        by_submission[r["submission_id"]].append(did)
        if r.get("duplicate_cluster_id"):
            by_cluster[r["duplicate_cluster_id"]].append(did)
        if group_by == "author":
            for auth in r.get("authors") or []:
                by_author[auth.lower().strip()].append(did)
        elif group_by == "institution":
            inst = (r.get("institution") or "unknown").lower().strip()
            by_inst[inst].append(did)

    for bucket in list(by_submission.values()) + list(by_cluster.values()) + list(by_author.values()) + list(by_inst.values()):
        for idx in range(1, len(bucket)):
            union(bucket[0], bucket[idx])

    components: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        components[find(r["doc_id"])].append(r)

    comp_list = list(components.items())
    rng = random.Random(seed)
    rng.shuffle(comp_list)
    # Sort larger groups slightly first only within shuffle stability? Better: pure seeded shuffle for unbiased split
    total_docs = len(records)
    total_ratio = max(train_ratio + val_ratio + test_ratio, 0.0001)
    t_norm = train_ratio / total_ratio
    v_norm = val_ratio / total_ratio

    targets = {
        "train": total_docs * t_norm,
        "validation": total_docs * v_norm,
        "test": total_docs * (1.0 - t_norm - v_norm),
    }
    counts = {"train": 0, "validation": 0, "test": 0}
    assignments: Dict[int, Tuple[str, str]] = {}

    for root_id, members in comp_list:
        # Choose split with largest remaining deficit relative to target
        chosen = max(
            ("train", "validation", "test"),
            key=lambda s: (targets[s] - counts[s], s == "train"),
        )
        counts[chosen] += len(members)
        if group_by == "institution":
            gkey = f"inst:{members[0].get('institution') or root_id}"
        elif group_by == "author" and members[0].get("authors"):
            gkey = f"author:{members[0]['authors'][0]}"
        else:
            gkey = f"cluster:{members[0].get('duplicate_cluster_id') or root_id}"
        for m in members:
            assignments[m["doc_id"]] = (chosen, gkey)

    return assignments


def build_research_dataset(dataset_id: int, processing_job_id: Optional[int] = None) -> Dict[str, Any]:
    """Execute full reproducible research dataset pipeline:
    filter -> extract text (PyMuPDF/DOCX/TXT + optional OCR) -> clean -> quality & language ->
    exact & near-duplicate clustering -> historical cutoff candidate_human labeling ->
    leakage-free group-aware train/val/test splitting -> document & paragraph exports + manifest + methodology report.
    """
    settings = get_settings()
    with SessionLocal() as db:
        ds = db.get(ResearchDataset, dataset_id)
        if not ds:
            return {"error": f"Dataset {dataset_id} not found"}
        ds.status = "building"
        ds.software_version = settings.app_version
        pjob = db.get(ProcessingJob, processing_job_id) if processing_job_id else None
        if pjob:
            pjob.status = "running"
            pjob.started_at = datetime.now(timezone.utc)
        db.commit()

        filter_cfg = dict(ds.filter_config or {})
        text_cfg = dict(ds.text_processing_config or {})
        split_cfg = dict(ds.split_config or {})
        cutoff_date = ds.cutoff_date
        random_seed = int(ds.random_seed or 42)
        ds_name_slug = sanitize_path_segment(f"{ds.name}_v{ds.version}", fallback=f"dataset_{ds.id}")

    export_dir = safe_resolve_within(settings.data_dir, "_research_datasets", ds_name_slug)
    raw_text_dir = export_dir / "raw_text"
    proc_text_dir = export_dir / "processed_text"
    export_dir.mkdir(parents=True, exist_ok=True)
    raw_text_dir.mkdir(parents=True, exist_ok=True)
    proc_text_dir.mkdir(parents=True, exist_ok=True)

    enable_ocr = bool(text_cfg.get("enable_ocr", settings.enable_ocr))
    remove_refs = bool(text_cfg.get("remove_references", True))
    remove_apps = bool(text_cfg.get("remove_appendices", True))
    remove_hdrs = bool(text_cfg.get("remove_repetitive_headers", True))
    min_quality = float(text_cfg.get("min_quality_score", 0.15))
    min_words = int(text_cfg.get("min_word_count", 20))
    paragraph_min_words = int(text_cfg.get("paragraph_min_words", 25))
    dedup_mode = str(text_cfg.get("deduplication", "near"))  # none, exact, near
    near_dup_hamming = int(text_cfg.get("near_dup_hamming_threshold", 4))
    export_paragraphs = bool(text_cfg.get("export_paragraphs", True))

    group_by = str(split_cfg.get("group_by", "document"))  # document, author, institution
    train_ratio = float(split_cfg.get("train_ratio", 0.8))
    val_ratio = float(split_cfg.get("val_ratio", 0.1))
    test_ratio = float(split_cfg.get("test_ratio", 0.1))

    errors: List[Dict[str, Any]] = []
    source_repos: Dict[int, Dict[str, Any]] = {}
    candidate_records: List[Dict[str, Any]] = []
    excluded_records: List[Dict[str, Any]] = []

    try:
        with SessionLocal() as db:
            q = db.query(DocumentFile).filter(DocumentFile.download_status == "completed")
            if filter_cfg.get("document_file_ids"):
                q = q.filter(DocumentFile.id.in_(filter_cfg["document_file_ids"]))
            if filter_cfg.get("repository_ids"):
                q = q.filter(DocumentFile.repository_id.in_(filter_cfg["repository_ids"]))
            if filter_cfg.get("formats"):
                allowed = [f.lower().lstrip(".") for f in filter_cfg["formats"]]
                q = q.filter(DocumentFile.detected_format.in_(allowed))
            doc_files = q.order_by(DocumentFile.id.asc()).all()

            if processing_job_id:
                pjob = db.get(ProcessingJob, processing_job_id)
                if pjob:
                    pjob.total_items = len(doc_files)
                    db.commit()

            # Clear previous membership/labels for clean rebuild (preserve manually reviewed labels!)
            existing_reviewed_labels = {
                lbl.document_file_id: lbl
                for lbl in db.query(DatasetLabel).filter(
                    DatasetLabel.dataset_id == dataset_id,
                    DatasetLabel.review_status != "unreviewed",
                ).all()
            }
            db.query(DatasetMembership).filter(DatasetMembership.dataset_id == dataset_id).delete()
            db.query(DatasetLabel).filter(
                DatasetLabel.dataset_id == dataset_id,
                DatasetLabel.review_status == "unreviewed",
            ).delete()
            db.commit()

            processed_count = 0
            for df in doc_files:
                sub: AcademicSubmission = df.submission
                repo = sub.repository
                inst_name = repo.institution.name if repo and repo.institution else "Unknown Institution"
                source_repos[repo.id] = {
                    "repository_id": repo.id,
                    "name": repo.name,
                    "institution": inst_name,
                    "base_url": repo.base_url,
                    "platform_type": repo.platform_type,
                }

                # License exclusion filter
                if filter_cfg.get("require_ml_compatible_license") and sub.rights_compatible_ml is not True:
                    excluded_records.append(
                        {"doc_id": df.id, "submission_id": sub.id, "reason": "license_unknown_or_incompatible"}
                    )
                    continue

                # Date filter
                dates_map = get_submission_dates_map(sub)
                date_ok, date_reason = evaluate_date_filter(dates_map, filter_cfg.get("date_filter") or {})
                if not date_ok:
                    excluded_records.append(
                        {"doc_id": df.id, "submission_id": sub.id, "reason": f"date_filter:{date_reason}"}
                    )
                    continue

                # Historical cutoff eligibility (if strict cutoff required for inclusion)
                before_cutoff = False
                cutoff_evidence: Dict[str, Any] = {}
                if cutoff_date:
                    before_cutoff, cutoff_evidence = check_historical_cutoff(dates_map, cutoff_date)
                    if filter_cfg.get("require_before_cutoff") and not before_cutoff:
                        excluded_records.append(
                            {"doc_id": df.id, "submission_id": sub.id, "reason": "not_demonstrably_before_cutoff"}
                        )
                        continue

                # Text extraction
                if not df.local_path:
                    errors.append({"doc_id": df.id, "error": "Missing local_path"})
                    continue
                pages, used_ocr, err = extract_text_from_document(
                    Path(df.local_path),
                    df.detected_format or "pdf",
                    enable_ocr=enable_ocr,
                )
                if err:
                    errors.append({"doc_id": df.id, "submission_id": sub.id, "error": err})
                    continue

                raw_text = "\n\n".join(pages).strip()
                processed_text = clean_academic_text(
                    pages,
                    remove_repetitive_headers=remove_hdrs,
                    remove_references=remove_refs,
                    remove_appendices=remove_apps,
                )
                words = re.findall(r"\b\w+\b", processed_text)
                word_count = len(words)
                char_count = len(processed_text)
                quality = assess_extraction_quality(processed_text, page_count=max(len(pages), 1))
                lang = detect_language_safe(processed_text)

                if filter_cfg.get("languages") and lang not in set(filter_cfg["languages"]):
                    excluded_records.append(
                        {"doc_id": df.id, "submission_id": sub.id, "reason": f"language:{lang}"}
                    )
                    continue

                if word_count < min_words or quality < min_quality:
                    excluded_records.append(
                        {
                            "doc_id": df.id,
                            "submission_id": sub.id,
                            "reason": f"quality_or_length(words={word_count},quality={quality})",
                        }
                    )
                    continue

                # Persist separate raw & processed text files
                raw_path = raw_text_dir / f"doc_{df.id}.txt"
                proc_path = proc_text_dir / f"doc_{df.id}.txt"
                raw_path.write_text(raw_text, encoding="utf-8")
                proc_path.write_text(processed_text, encoding="utf-8")

                simhash_val = compute_simhash(processed_text)
                text_sha = hashlib.sha256(
                    re.sub(r"\s+", " ", processed_text.lower()).encode("utf-8")
                ).hexdigest()

                df.word_count = word_count
                df.char_count = char_count
                df.detected_language = lang
                df.extracted_text_path = str(raw_path)
                df.processed_text_path = str(proc_path)
                df.extraction_quality_score = quality
                df.used_ocr = used_ocr
                df.near_dup_signature = f"{simhash_val:016x}"

                # Label provenance: NEVER auto-label verified_human!
                if df.id in existing_reviewed_labels:
                    lbl_obj = existing_reviewed_labels[df.id]
                    label_val = lbl_obj.label
                    label_prov = lbl_obj.provenance_source
                    label_evidence = lbl_obj.evidence
                else:
                    if cutoff_date and before_cutoff:
                        label_val = "candidate_human"
                        label_prov = "historical_cutoff_rule"
                        label_evidence = cutoff_evidence
                    else:
                        label_val = "unlabelled"
                        label_prov = "no_historical_cutoff_match"
                        label_evidence = cutoff_evidence or {"note": "No historical cutoff configured."}
                    db.add(
                        DatasetLabel(
                            dataset_id=dataset_id,
                            document_file_id=df.id,
                            submission_id=sub.id,
                            label=label_val,
                            provenance_source=label_prov,
                            evidence=label_evidence,
                            review_status="unreviewed",
                        )
                    )

                authors = [
                    sa.author.full_name
                    for sa in sorted(sub.submission_authors, key=lambda x: x.position)
                    if sa.role == "author"
                ]

                candidate_records.append(
                    {
                        "doc_id": df.id,
                        "submission_id": sub.id,
                        "repository_id": repo.id,
                        "institution": inst_name,
                        "title": sub.title,
                        "authors": authors,
                        "doi": sub.doi,
                        "handle": sub.handle,
                        "persistent_id": sub.persistent_id,
                        "license_name": sub.license_name,
                        "license_url": sub.license_url,
                        "sha256_checksum": df.sha256_checksum,
                        "text_sha256": text_sha,
                        "simhash": simhash_val,
                        "language": lang,
                        "word_count": word_count,
                        "char_count": char_count,
                        "quality_score": quality,
                        "used_ocr": used_ocr,
                        "publication_date": dates_map["publication"].normalized_iso if "publication" in dates_map else None,
                        "submission_date": dates_map["submission"].normalized_iso if "submission" in dates_map else None,
                        "label": label_val,
                        "label_provenance": label_prov,
                        "label_evidence": label_evidence,
                        "processed_text": processed_text,
                        "raw_text_path": str(raw_path),
                        "processed_text_path": str(proc_path),
                    }
                )
                processed_count += 1
                if processing_job_id and processed_count % 10 == 0:
                    pjob = db.get(ProcessingJob, processing_job_id)
                    if pjob:
                        pjob.processed_items = processed_count
                        pjob.failed_items = len(errors)
                        db.commit()

            # Exact & Near-Duplicate Clustering
            exact_seen: Dict[str, str] = {}
            simhash_clusters: List[Tuple[int, str]] = []  # (simhash, cluster_id)
            included_records: List[Dict[str, Any]] = []

            for rec in candidate_records:
                tsha = rec["text_sha256"]
                cluster_id: Optional[str] = None
                dup_reason: Optional[str] = None

                if tsha in exact_seen:
                    cluster_id = exact_seen[tsha]
                    if dedup_mode in {"exact", "near"}:
                        dup_reason = f"exact_text_duplicate_of_{cluster_id}"
                else:
                    if dedup_mode == "near":
                        for prev_sh, prev_cid in simhash_clusters:
                            if hamming_distance(rec["simhash"], prev_sh) <= near_dup_hamming:
                                cluster_id = prev_cid
                                dup_reason = f"near_duplicate_of_{prev_cid}"
                                break
                    if not cluster_id:
                        cluster_id = f"cl_{tsha[:12]}"
                        exact_seen[tsha] = cluster_id
                        simhash_clusters.append((rec["simhash"], cluster_id))

                rec["duplicate_cluster_id"] = cluster_id
                if dup_reason and text_cfg.get("drop_duplicates", True):
                    excluded_records.append(
                        {"doc_id": rec["doc_id"], "submission_id": rec["submission_id"], "reason": dup_reason}
                    )
                    db.add(
                        DatasetMembership(
                            dataset_id=dataset_id,
                            document_file_id=rec["doc_id"],
                            submission_id=rec["submission_id"],
                            split="excluded",
                            group_key=cluster_id,
                            unit_level="document",
                            unit_count=0,
                            duplicate_cluster_id=cluster_id,
                            included=False,
                            exclusion_reason=dup_reason,
                        )
                    )
                else:
                    included_records.append(rec)

            # Leakage-free group-aware train/val/test split
            splits = assign_leakage_free_splits(
                included_records,
                group_by=group_by,
                train_ratio=train_ratio,
                val_ratio=val_ratio,
                test_ratio=test_ratio,
                seed=random_seed,
            )

            # Export document-level & paragraph-level files per split
            split_docs: Dict[str, List[Dict[str, Any]]] = {"train": [], "validation": [], "test": []}
            split_paras: Dict[str, List[Dict[str, Any]]] = {"train": [], "validation": [], "test": []}
            total_paragraphs = 0

            for rec in included_records:
                split_name, gkey = splits[rec["doc_id"]]
                rec["split"] = split_name
                rec["group_key"] = gkey

                doc_export_row = {
                    "dataset_version": ds.version,
                    "document_file_id": rec["doc_id"],
                    "submission_id": rec["submission_id"],
                    "split": split_name,
                    "group_key": gkey,
                    "duplicate_cluster_id": rec["duplicate_cluster_id"],
                    "institution": rec["institution"],
                    "title": rec["title"],
                    "authors": rec["authors"],
                    "publication_date": rec["publication_date"],
                    "submission_date": rec["submission_date"],
                    "license_name": rec["license_name"],
                    "sha256_checksum": rec["sha256_checksum"],
                    "language": rec["language"],
                    "word_count": rec["word_count"],
                    "char_count": rec["char_count"],
                    "quality_score": rec["quality_score"],
                    "used_ocr": rec["used_ocr"],
                    "label": rec["label"],
                    "label_provenance": rec["label_provenance"],
                    "text": rec["processed_text"],
                }
                split_docs[split_name].append(doc_export_row)

                db.add(
                    DatasetMembership(
                        dataset_id=dataset_id,
                        document_file_id=rec["doc_id"],
                        submission_id=rec["submission_id"],
                        split=split_name,
                        group_key=gkey,
                        unit_level="document",
                        unit_count=1,
                        duplicate_cluster_id=rec["duplicate_cluster_id"],
                        included=True,
                    )
                )

                if export_paragraphs:
                    paras = split_into_paragraphs(rec["processed_text"], min_words=paragraph_min_words)
                    for idx, ptext in enumerate(paras):
                        split_paras[split_name].append(
                            {
                                "dataset_version": ds.version,
                                "document_file_id": rec["doc_id"],
                                "submission_id": rec["submission_id"],
                                "paragraph_index": idx,
                                "split": split_name,
                                "group_key": gkey,
                                "institution": rec["institution"],
                                "publication_date": rec["publication_date"],
                                "label": rec["label"],
                                "label_provenance": rec["label_provenance"],
                                "word_count": len(ptext.split()),
                                "text": ptext,
                            }
                        )
                    total_paragraphs += len(paras)
                    db.add(
                        DatasetMembership(
                            dataset_id=dataset_id,
                            document_file_id=rec["doc_id"],
                            submission_id=rec["submission_id"],
                            split=split_name,
                            group_key=gkey,
                            unit_level="paragraph",
                            unit_count=len(paras),
                            duplicate_cluster_id=rec["duplicate_cluster_id"],
                            included=True,
                        )
                    )

            # Write JSONL + CSV export artifacts
            for split_name in ("train", "validation", "test"):
                doc_jsonl = export_dir / f"documents_{split_name}.jsonl"
                with doc_jsonl.open("w", encoding="utf-8") as f:
                    for row in split_docs[split_name]:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                if export_paragraphs:
                    para_jsonl = export_dir / f"paragraphs_{split_name}.jsonl"
                    with para_jsonl.open("w", encoding="utf-8") as f:
                        for row in split_paras[split_name]:
                            f.write(json.dumps(row, ensure_ascii=False) + "\n")

            # Summary CSV of document membership
            csv_path = export_dir / "documents_index.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as cf:
                fieldnames = [
                    "document_file_id", "submission_id", "split", "group_key",
                    "duplicate_cluster_id", "institution", "title", "publication_date",
                    "license_name", "sha256_checksum", "language", "word_count",
                    "quality_score", "label", "label_provenance",
                ]
                writer = csv.DictWriter(cf, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                for split_name in ("train", "validation", "test"):
                    for row in split_docs[split_name]:
                        writer.writerow(row)

            # Write Error Report
            error_report_path = export_dir / "error_report.json"
            error_payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "processing_errors": errors,
                "excluded_documents": excluded_records,
            }
            error_report_path.write_text(json.dumps(error_payload, indent=2, ensure_ascii=False), encoding="utf-8")

            # Write Reproducibility Manifest (Section 14)
            manifest_path = export_dir / "manifest.json"
            manifest = {
                "dataset_name": ds.name,
                "dataset_version": ds.version,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "software_version": settings.app_version,
                "random_seed": random_seed,
                "source_repositories": list(source_repos.values()),
                "source_submission_identifiers": [
                    {
                        "submission_id": r["submission_id"],
                        "document_file_id": r["doc_id"],
                        "persistent_id": r["persistent_id"],
                        "doi": r["doi"],
                        "handle": r["handle"],
                    }
                    for r in included_records
                ],
                "date_filtering_criteria": filter_cfg.get("date_filter") or {},
                "historical_cutoff_date": cutoff_date,
                "inclusion_and_exclusion_criteria": filter_cfg,
                "licensing_summary": Counter(r["license_name"] or "Unknown" for r in included_records),
                "document_checksums": {str(r["doc_id"]): r["sha256_checksum"] for r in included_records},
                "text_processing_configuration": text_cfg,
                "label_provenance_summary": Counter(
                    f"{r['label']}:{r['label_provenance']}" for r in included_records
                ),
                "dataset_split_configuration": {
                    "group_by": group_by,
                    "train_ratio": train_ratio,
                    "val_ratio": val_ratio,
                    "test_ratio": test_ratio,
                    "split_document_counts": {k: len(v) for k, v in split_docs.items()},
                    "split_paragraph_counts": {k: len(v) for k, v in split_paras.items()},
                },
                "error_report_summary": {
                    "processing_errors": len(errors),
                    "excluded_documents": len(excluded_records),
                },
            }
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

            # Write Research Methodology Summary (Section 14)
            methodology_path = export_dir / "methodology_summary.md"
            methodology_md = f"""# Research Dataset Methodology Summary

## Dataset Overview
- **Name**: {ds.name}
- **Version**: {ds.version}
- **Generated At (UTC)**: {manifest['created_at']}
- **Software Version**: Academic Repository Harvester (ARH) v{settings.app_version}
- **Random Seed**: `{random_seed}`

## Source Repositories
{chr(10).join(f"- {r['name']} ({r['institution']}) — {r['base_url']} [{r['platform_type']}]" for r in source_repos.values()) or "- None"}

## Inclusion, Date Filtering & Licensing Criteria
- **Date Filtering Criteria**: `{json.dumps(filter_cfg.get('date_filter') or {})}`
- **Historical Cutoff Date**: `{cutoff_date or 'Not set'}`
- **ML-Compatible License Required**: `{bool(filter_cfg.get('require_ml_compatible_license', False))}`
- **Included Documents**: {len(included_records)}
- **Included Paragraphs**: {total_paragraphs}
- **Excluded Documents**: {len(excluded_records)}
- **Processing Errors**: {len(errors)}

## Label Provenance & Epistemic Safeguards
Documents with an unambiguous publication or repository deposit date strictly predating `{cutoff_date or 'N/A'}` are assigned the provisional label **`candidate_human`** rather than verified ground-truth human authorship. All supporting date provenance evidence is preserved in the database (`dataset_labels`) and requires manual researcher review prior to ground-truth claims.

## Text Processing & Deduplication
- **OCR Enabled**: `{enable_ocr}`
- **Remove Repetitive Headers/Footers**: `{remove_hdrs}`
- **Remove References Section**: `{remove_refs}`
- **Remove Appendices**: `{remove_apps}`
- **Deduplication Mode**: `{dedup_mode}` (SimHash Hamming threshold: `{near_dup_hamming}`)
- Original downloaded documents and raw extracted text are stored separately from processed text.

## Data Leakage Prevention & Split Configuration
- **Grouping Strategy**: `{group_by}` (plus mandatory grouping by submission ID and exact/near-duplicate cluster)
- **Ratios (train / validation / test)**: `{train_ratio} / {val_ratio} / {test_ratio}`
- **Split Document Counts**: Train={len(split_docs['train'])}, Validation={len(split_docs['validation'])}, Test={len(split_docs['test'])}
- **Split Paragraph Counts**: Train={len(split_paras['train'])}, Validation={len(split_paras['validation'])}, Test={len(split_paras['test'])}
- All paragraphs originating from the same document and all documents within the same duplicate cluster or grouping key are strictly confined to a single split.
"""
            methodology_path.write_text(methodology_md, encoding="utf-8")

            # Export Section 13–16 Academic Excerpt Dataset (human_candidates/, manifests/, reports/, optional original_documents/)
            repo_ids_filter = filter_cfg.get("repository_ids") or []
            ex_q = db.query(ExtractedExcerpt)
            if repo_ids_filter:
                ex_q = ex_q.filter(ExtractedExcerpt.repository_id.in_(repo_ids_filter))
            existing_excerpts = ex_q.order_by(ExtractedExcerpt.id.asc()).all()
            existing_doc_ids = {e.document_file_id for e in existing_excerpts}

            # If included retained documents do not have excerpts yet, extract them on-the-fly
            extraction_errors_list: List[Dict[str, Any]] = []
            for rec in included_records:
                if rec["doc_id"] in existing_doc_ids:
                    continue
                df_obj = db.get(DocumentFile, rec["doc_id"])
                if df_obj and df_obj.local_path and Path(df_obj.local_path).is_file():
                    try:
                        ex_out = process_local_file_for_excerpts(
                            db,
                            file_path=Path(df_obj.local_path),
                            doc_file=df_obj,
                            submission=df_obj.submission,
                            repository=df_obj.submission.repository if df_obj.submission else None,
                            dataset_id=ds.id,
                            dataset_version=ds.version,
                            extraction_config={
                                "word_lengths": text_cfg.get("word_lengths") or [100, 250, 500, 1000],
                                "excerpts_per_document": int(text_cfg.get("excerpts_per_document", 1)),
                                "extraction_strategy": text_cfg.get("extraction_strategy", "middle_body"),
                                "extraction_method": text_cfg.get("extraction_method", "exact_word_count"),
                                "sentence_tolerance_pct": float(text_cfg.get("sentence_tolerance_pct", 15.0)),
                                "nested_mode": bool(text_cfg.get("nested_mode", False)),
                                "random_seed": random_seed,
                                "enable_ocr": enable_ocr,
                                "min_quality_score": float(text_cfg.get("min_quality_score", 0.55)),
                                "cutoff_date": cutoff_date,
                            },
                            delete_source_after=False,
                        )
                        extraction_errors_list.extend(ex_out.get("failures") or [])
                    except Exception as ex_exc:
                        extraction_errors_list.append({"document_file_id": rec["doc_id"], "reason": str(ex_exc)})

            # Reload excerpts matching dataset scope (supports Mode A excerpt-only documents too!)
            ex_q2 = db.query(ExtractedExcerpt)
            if repo_ids_filter:
                ex_q2 = ex_q2.filter(ExtractedExcerpt.repository_id.in_(repo_ids_filter))
            all_excerpts = ex_q2.order_by(ExtractedExcerpt.id.asc()).all()
            accepted_excerpts = [e for e in all_excerpts if e.validation_status == "accepted"]
            rejected_excerpts = [e for e in all_excerpts if e.validation_status == "rejected"]

            bundle_summary = export_excerpts_dataset_bundle(
                db,
                export_dir=export_dir,
                dataset_name=ds.name,
                dataset_version=ds.version,
                excerpts=accepted_excerpts,
                rejected_excerpts=rejected_excerpts,
                extraction_errors=extraction_errors_list,
                processing_config=text_cfg,
                split_config=split_cfg,
                anonymize=bool(text_cfg.get("anonymize", False)),
                include_linguistic_features=bool(text_cfg.get("include_linguistic_features", True)),
                retain_original_documents=bool(text_cfg.get("retain_original_documents", False)),
                group_by_export=text_cfg.get("group_by_export"),
                random_seed=random_seed,
            )

            # Also include pure-prose .txt files + detector_testing_dataset.csv inside export_dir/research_dataset/
            try:
                export_research_dataset_bundle(
                    db,
                    export_root=export_dir,
                    dataset_name=ds.name,
                    dataset_version=ds.version,
                    excerpts=accepted_excerpts,
                    rejected_excerpts=rejected_excerpts,
                    extraction_errors=extraction_errors_list,
                    processing_config=text_cfg,
                    filename_style=str(text_cfg.get("filename_style", "doc_id")),
                    retain_original_documents=False,
                    historical_cutoff_date=cutoff_date,
                    include_linguistic_features=False,
                )
            except Exception as rd_exc:
                logger.warning("research_dataset sub-bundle skipped for dataset %s: %s", dataset_id, rd_exc)

            # Pre-build cached ZIP bundle on disk so ZIP download starts instantaneously via FileResponse
            ensure_dataset_bundle_zip(export_dir, force_rebuild=True)

            ds_row = db.get(ResearchDataset, dataset_id)
            if ds_row:
                ds_row.status = "ready"
                ds_row.total_documents = max(len(included_records), bundle_summary["unique_documents"])
                ds_row.total_paragraphs = total_paragraphs
                ds_row.total_excerpts = bundle_summary["total_excerpts"]
                ds_row.total_words = bundle_summary["total_words"]
                ds_row.export_dir = str(export_dir)
                ds_row.manifest_path = str(manifest_path) if included_records else bundle_summary["manifest_path"]
                ds_row.methodology_path = str(methodology_path)
                ds_row.error_report_path = str(error_report_path)
            if processing_job_id:
                pjob = db.get(ProcessingJob, processing_job_id)
                if pjob:
                    pjob.status = "completed"
                    pjob.processed_items = len(doc_files)
                    pjob.failed_items = len(errors)
                    pjob.error_report = errors
                    pjob.completed_at = datetime.now(timezone.utc)
            db.commit()

            return {
                "status": "ready",
                "dataset_id": dataset_id,
                "total_documents": max(len(included_records), bundle_summary["unique_documents"]),
                "total_paragraphs": total_paragraphs,
                "total_excerpts": bundle_summary["total_excerpts"],
                "total_words": bundle_summary["total_words"],
                "export_dir": str(export_dir),
                "manifest_path": bundle_summary["manifest_path"],
            }
    except Exception as exc:
        logger.exception("Dataset build failed for dataset %s: %s", dataset_id, exc)
        with SessionLocal() as db:
            ds_row = db.get(ResearchDataset, dataset_id)
            if ds_row:
                ds_row.status = "failed"
            if processing_job_id:
                pjob = db.get(ProcessingJob, processing_job_id)
                if pjob:
                    pjob.status = "failed"
                    pjob.error_report = [{"error": str(exc)}]
                    pjob.completed_at = datetime.now(timezone.utc)
            db.commit()
        return {"status": "failed", "error": str(exc)}
