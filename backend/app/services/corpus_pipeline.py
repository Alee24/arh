from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import platform
import random
import re
import shutil
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.security import sanitize_path_segment
from backend.app.models.models import (
    AcademicSubmission,
    DocumentFile,
    DocumentSection,
    ExtractedExcerpt,
    HarvestingJob,
    Institution,
    Repository,
    ResearchDataset,
)
from backend.app.services.content_exclusion import (
    DEFAULT_EXCLUSION_CONFIG,
    anonymize_pii_text,
    apply_content_exclusion,
)
from backend.app.services.date_service import check_historical_cutoff, parse_academic_date
from backend.app.services.discovery_service import get_submission_dates_map
from backend.app.services.document_parser import parse_academic_document
from backend.app.services.excerpt_engine import (
    TOKENIZATION_RULE_DOC,
    extract_academic_excerpts,
)
from backend.app.services.file_organizer import build_organized_filepath
from backend.app.services.file_validator import validate_downloaded_file
from backend.app.services.quality_dedup_service import (
    DEFAULT_QUALITY_THRESHOLDS,
    compute_minhash_signature,
    compute_simhash64,
    compute_text_sha256,
    evaluate_excerpt_quality,
    find_duplicate_match,
)
from backend.app.services.research_export_service import save_excerpt_txt_file
from backend.app.services.segmentation_engine import segment_academic_document
from backend.app.services.stylometrics_service import (
    AI_PREDICTABILITY_CSV_COLUMNS,
    FEATURE_SCHEMA_VERSION,
    LINGUISTIC_CSV_COLUMNS,
    STYLOMETRIC_AI_CSV_COLUMNS,
    STYLOMETRIC_CSV_COLUMNS,
    extract_linguistic_features,
    extract_linguistic_features_batch,
    flatten_stylometric_and_ai_columns,
    is_current_feature_schema,
)

logger = logging.getLogger(__name__)

# Exact 46-column CSV schema specified in Section 13
EXCERPT_CSV_COLUMNS: List[str] = [
    "sample_id",
    "document_id",
    "document_title",
    "author",
    "institution",
    "country",
    "faculty",
    "department",
    "academic_discipline",
    "document_type",
    "publication_date",
    "accession_date",
    "availability_date",
    "date_precision",
    "date_source",
    "repository_url",
    "submission_url",
    "source_file_url",
    "source_file_sha256",
    "section_name",
    "chapter_name",
    "start_page",
    "end_page",
    "start_word_offset",
    "end_word_offset",
    "target_word_count",
    "actual_word_count",
    "excerpt_text",
    "language",
    "language_confidence",
    "extraction_strategy",
    "extraction_method",
    "extraction_seed",
    "quality_score",
    "ocr_used",
    "ocr_confidence",
    "duplicate_group_id",
    "overlap_group_id",
    "license",
    "rights_status",
    "authorship_label",
    "label_provenance",
    "verification_status",
    "extraction_date",
    "dataset_version",
    "dataset_split",
]

# Properly laid-out unified Master Dataset CSV schema (96 columns in 5 clean thematic blocks):
#   Block 1: Identification & Provenance (19 cols)
#   Block 2: Passage & Extraction Metadata (27 cols)
#   Block 3: Stylometric & Lexical Diversity Features (19 cols, stylo_*)
#   Block 4: Syntactic, Punctuation, POS & Readability Linguistic Features (19 cols, ling_*)
#   Block 5: Statistical AI Predictability & Forensics Scores (12 cols, ai_*)
FULL_DATASET_CSV_COLUMNS: List[str] = EXCERPT_CSV_COLUMNS + STYLOMETRIC_AI_CSV_COLUMNS

# Per-Document (1 row per downloaded file) Stylometrics, Linguistics & AI Predictability CSV schema
DOCUMENT_SUMMARY_CSV_COLUMNS: List[str] = [
    "document_id",
    "document_filename",
    "document_title",
    "author",
    "institution",
    "country",
    "faculty",
    "department",
    "academic_discipline",
    "document_type",
    "publication_date",
    "accession_date",
    "availability_date",
    "date_precision",
    "repository_url",
    "submission_url",
    "source_file_url",
    "source_file_sha256",
    "detected_format",
    "page_count",
    "eligible_body_word_count",
    "excerpts_count",
    "total_excerpt_words",
    "mean_quality_score",
    "language",
    "authorship_label",
    "dataset_split",
    "doc_mean_ai_predictability_score",
    "doc_min_ai_predictability_score",
    "doc_max_ai_predictability_score",
] + STYLOMETRIC_AI_CSV_COLUMNS

DEFAULT_EXTRACTION_CONFIG: Dict[str, Any] = {
    "word_lengths": [100, 250, 500, 1000],
    "excerpts_per_document": 1,
    "extraction_strategy": "middle_body",  # middle_body, random, section_specific, stratified
    "extraction_method": "exact_word_count",  # exact_word_count, sentence_preserving
    "sentence_tolerance_pct": 15.0,
    "middle_start_pct": 30.0,
    "middle_end_pct": 70.0,
    "eligible_sections": [],
    "excluded_sections": [],
    "include_abstract": False,
    "nested_mode": False,
    "allow_overlap": False,
    "random_seed": 42,
    "enable_ocr": False,
    "min_quality_score": 0.55,
    "required_language": None,
    "simhash_max_distance": 5,
    "minhash_jaccard_threshold": 0.78,
    "cutoff_date": "2021-01-01",
    "retain_original_documents": False,
    "target_excerpts": None,
    "filename_style": "doc_id",  # doc_id (YYYY-MM-DD_DOC000001_100words.txt) | with_title
    "exclusion_rules": dict(DEFAULT_EXCLUSION_CONFIG),
}


def has_existing_valid_extraction(
    db: Session,
    document_file_id: int,
    extraction_config: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return True if valid accepted excerpts already exist for this document under the
    same word-length / strategy / nested / seed configuration (Section 17 idempotency)."""
    cfg = dict(DEFAULT_EXTRACTION_CONFIG)
    if extraction_config:
        cfg.update(extraction_config)
    req_lengths = sorted({int(L) for L in (cfg.get("word_lengths") or [100, 250, 500, 1000]) if int(L) > 0})
    req_strategy = str(cfg.get("extraction_strategy", "middle_body"))
    req_nested = bool(cfg.get("nested_mode", False))
    req_seed = int(cfg.get("random_seed", 42))

    rows = (
        db.query(ExtractedExcerpt.target_word_count)
        .filter(
            ExtractedExcerpt.document_file_id == document_file_id,
            ExtractedExcerpt.validation_status == "accepted",
            ExtractedExcerpt.extraction_strategy == req_strategy,
            ExtractedExcerpt.is_nested == req_nested,
            ExtractedExcerpt.extraction_seed == req_seed,
        )
        .all()
    )
    if not rows:
        return False
    existing_lens = {int(r[0]) for r in rows}
    return all(L in existing_lens for L in req_lengths) or len(existing_lens) >= len(req_lengths)


def get_temp_root(base_dir: Optional[Path] = None) -> Path:
    root = (base_dir or get_settings().data_dir) / ".arh_temp"
    root.mkdir(parents=True, exist_ok=True)
    return root


def cleanup_abandoned_temp_files(
    base_dir: Optional[Path] = None,
    *,
    max_age_seconds: int = 3600,
    force_all: bool = False,
) -> Dict[str, Any]:
    """Remove abandoned temporary files left behind by interrupted, failed, or crashed jobs."""
    data_root = base_dir or get_settings().data_dir
    now = time.time()
    removed_files = 0
    freed_bytes = 0

    for sub in (".arh_temp", ".arh_in_progress"):
        target = data_root / sub
        if not target.exists():
            continue
        for item in list(target.rglob("*")):
            if item.is_file():
                try:
                    st = item.stat()
                    if force_all or (now - st.st_mtime) >= max_age_seconds:
                        freed_bytes += st.st_size
                        item.unlink(missing_ok=True)
                        removed_files += 1
                except OSError:
                    pass
        # Remove empty subdirectories
        for d in sorted([p for p in target.rglob("*") if p.is_dir()], reverse=True):
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    return {"removed_files": removed_files, "freed_bytes": freed_bytes}


def _determine_historical_authorship_label(
    sub: AcademicSubmission,
    cutoff_date: Optional[str] = "2021-01-01",
) -> Tuple[str, str]:
    """Assign conservative authorship label with transparent provenance.
    Historical documents before cutoff are ALWAYS labeled 'candidate_human', never automatically 'verified_human'."""
    dates_map = get_submission_dates_map(sub)
    if not cutoff_date:
        return "unlabelled", "no_historical_cutoff_configured"

    is_before, evidence = check_historical_cutoff(dates_map, cutoff_date)
    if is_before:
        roles = evidence.get("qualifying_roles") or []
        first_role = roles[0] if roles else "historical"
        rec = next((r for r in (evidence.get("date_records") or []) if r.get("role") == first_role), None)
        if rec:
            return (
                "candidate_human",
                f"{first_role}_date ({rec.get('normalized_iso')}, precision={rec.get('precision')}, source={rec.get('source_field') or 'metadata'}) < {cutoff_date}",
            )
        return "candidate_human", f"historical_date ({','.join(roles)}) < {cutoff_date}"

    if evidence.get("date_records"):
        rec = evidence["date_records"][0]
        return (
            "uncertain",
            f"{rec.get('role')}_date ({rec.get('normalized_iso')}) not strictly before {cutoff_date}",
        )
    return "uncertain", "missing_or_ambiguous_date_metadata"


def infer_discipline(sub: AcademicSubmission) -> Optional[str]:
    if sub.academic_discipline:
        return sub.academic_discipline
    if sub.department:
        return sub.department
    if sub.collection and sub.collection.name:
        return sub.collection.name
    if sub.community and sub.community.name:
        return sub.community.name
    return None


def infer_faculty(sub: AcademicSubmission) -> Optional[str]:
    if sub.faculty:
        return sub.faculty
    if sub.community and sub.community.name:
        return sub.community.name
    return None


def process_local_file_for_excerpts(
    db: Session,
    *,
    file_path: Path,
    doc_file: DocumentFile,
    submission: AcademicSubmission,
    repository: Optional[Repository] = None,
    harvesting_job_id: Optional[int] = None,
    dataset_id: Optional[int] = None,
    dataset_version: Optional[str] = None,
    extraction_config: Optional[Dict[str, Any]] = None,
    output_base_dir: Optional[Path] = None,
    delete_source_after: bool = False,
) -> Dict[str, Any]:
    """Core document-to-excerpts pipeline:
    1. Parse PDF/DOCX/TXT with layout coordinates & optional OCR
    2. Segment document into academic sections with confidence scores (saved to document_sections)
    3. Apply configurable content exclusion (tables, refs, equations, code, front/back matter, etc.)
    4. Extract requested word-length excerpts (exact or sentence-preserving, middle/random/section/stratified)
    5. Run 12-metric quality validation & exact/near duplicate detection (SHA-256 + SimHash + MinHash)
    6. Persist ExtractedExcerpt rows with candidate_human provenance
    7. Automatically delete temporary file in finally block when delete_source_after=True (Mode A).
    """
    cfg = dict(DEFAULT_EXTRACTION_CONFIG)
    if extraction_config:
        cfg.update(extraction_config)

    excl_rules = dict(DEFAULT_EXCLUSION_CONFIG)
    if isinstance(cfg.get("exclusion_rules"), dict):
        excl_rules.update(cfg["exclusion_rules"])
    include_abstract = bool(cfg.get("include_abstract", False)) or not bool(excl_rules.get("exclude_abstract", True))

    created_excerpts: List[ExtractedExcerpt] = []
    accepted_count = 0
    rejected_count = 0
    duplicate_count = 0
    words_collected = 0
    failures_out: List[Dict[str, Any]] = []

    try:
        parsed = parse_academic_document(
            file_path,
            detected_format=doc_file.detected_format,
            enable_ocr=bool(cfg.get("enable_ocr", False)),
        )
        doc_file.page_count = parsed.page_count
        doc_file.used_ocr = parsed.ocr_used

        sections = segment_academic_document(
            parsed,
            include_abstract=include_abstract,
            eligible_sections=cfg.get("eligible_sections") or None,
            excluded_sections=cfg.get("excluded_sections") or None,
        )

        # Replace previous section analysis for this document_file idempotently
        db.query(DocumentSection).filter(DocumentSection.document_file_id == doc_file.id).delete(synchronize_session=False)
        char_cursor = 0
        for sec in sections:
            sec_len = sum(len(b.text) for b in sec.blocks)
            db.add(
                DocumentSection(
                    document_file_id=doc_file.id,
                    section_name=sec.section_name,
                    section_category=sec.section_category,
                    chapter_name=sec.chapter_name,
                    heading_text=sec.heading_text,
                    start_page=sec.start_page,
                    end_page=sec.end_page,
                    start_char=char_cursor,
                    end_char=char_cursor + sec_len,
                    word_count=sec.word_count,
                    confidence_score=sec.confidence_score,
                    is_eligible_body=sec.is_eligible_body,
                    exclusion_reason=sec.exclusion_reason,
                    detection_signals=sec.detection_signals,
                )
            )
            char_cursor += sec_len

        excl_res = apply_content_exclusion(sections, exclusion_config=excl_rules)

        outcome = extract_academic_excerpts(
            excl_res.segments,
            word_lengths=cfg.get("word_lengths") or [100, 250, 500, 1000],
            excerpts_per_length=int(cfg.get("excerpts_per_document", 1)),
            strategy=str(cfg.get("extraction_strategy", "middle_body")),
            extraction_method=str(cfg.get("extraction_method", "exact_word_count")),
            sentence_tolerance_pct=float(cfg.get("sentence_tolerance_pct", 15.0)),
            middle_start_pct=float(cfg.get("middle_start_pct", 30.0)),
            middle_end_pct=float(cfg.get("middle_end_pct", 70.0)),
            selected_sections=cfg.get("eligible_sections") or None,
            nested_mode=bool(cfg.get("nested_mode", False)),
            allow_overlap=bool(cfg.get("allow_overlap", False)),
            seed=int(cfg.get("random_seed", 42)),
            document_key=f"doc_{doc_file.id}_{doc_file.sha256_checksum or doc_file.original_filename}",
        )

        doc_file.word_count = outcome.total_eligible_words
        failures_out = [
            {
                "document_file_id": doc_file.id,
                "submission_id": submission.id,
                "document_title": submission.title,
                "target_word_count": f.target_word_count,
                "strategy": f.strategy,
                "section_name": f.section_name,
                "reason": f.reason,
                "available_words": f.available_words,
            }
            for f in outcome.failures
        ]

        # Preload lightweight signatures of existing excerpts for exact + near-duplicate detection
        existing_rows = (
            db.query(
                ExtractedExcerpt.id,
                ExtractedExcerpt.text_sha256,
                ExtractedExcerpt.simhash64,
                ExtractedExcerpt.minhash_signature,
                ExtractedExcerpt.duplicate_group_id,
            )
            .filter(ExtractedExcerpt.document_file_id != doc_file.id)
            .order_by(ExtractedExcerpt.id.desc())
            .limit(5000)
            .all()
        )
        existing_pool: List[Tuple[int, str, Optional[str], Optional[List[int]], Optional[str]]] = [
            (r[0], r[1], r[2], r[3], r[4]) for r in existing_rows
        ]

        authorship_label, label_provenance = _determine_historical_authorship_label(
            submission, cutoff_date=cfg.get("cutoff_date", "2021-01-01")
        )

        q_thresholds = dict(DEFAULT_QUALITY_THRESHOLDS)
        q_thresholds["min_quality_score"] = float(cfg.get("min_quality_score", 0.55))
        q_thresholds["required_language"] = cfg.get("required_language")
        simhash_max_d = int(cfg.get("simhash_max_distance", 5))
        minhash_thr = float(cfg.get("minhash_jaccard_threshold", 0.78))

        # Compute stylometric, linguistic & AI predictability features in ONE batched spaCy pass per document
        batch_ling_feats = extract_linguistic_features_batch([c.excerpt_text for c in outcome.excerpts]) if outcome.excerpts else []

        for cand, ling_feats in zip(outcome.excerpts, batch_ling_feats):
            qres = evaluate_excerpt_quality(
                cand.excerpt_text,
                ocr_used=parsed.ocr_used,
                ocr_confidence=parsed.ocr_confidence,
                thresholds=q_thresholds,
            )
            t_sha = compute_text_sha256(cand.excerpt_text)
            t_sim = compute_simhash64(cand.excerpt_text)
            t_mh = compute_minhash_signature(cand.excerpt_text)

            is_dup, dup_gid, dup_reason = find_duplicate_match(
                text_sha256=t_sha,
                simhash64=t_sim,
                minhash_sig=t_mh,
                existing_candidates=existing_pool,
                simhash_max_distance=simhash_max_d,
                minhash_jaccard_threshold=minhash_thr,
            )

            val_status = qres.validation_status
            rej_reasons = list(qres.rejection_reasons)
            contam_flags = list(qres.contamination_flags)
            if is_dup:
                duplicate_count += 1
                contam_flags.append(f"duplicate:{dup_reason}")
                if not dup_gid:
                    dup_gid = f"DUP-{t_sha[:12].upper()}"

            if val_status == "accepted":
                accepted_count += 1
                words_collected += cand.actual_word_count
            else:
                rejected_count += 1

            date_flag = "verified_pre_cutoff" if authorship_label == "candidate_human" else (
                "missing_date" if "missing_or_ambiguous" in label_provenance else "uncertain_date_review"
            )
            sample_id = f"ARH-{uuid.uuid4().hex[:12].upper()}"
            ex_row = ExtractedExcerpt(
                sample_id=sample_id,
                document_file_id=doc_file.id,
                submission_id=submission.id,
                repository_id=repository.id if repository else doc_file.repository_id,
                harvesting_job_id=harvesting_job_id,
                dataset_id=dataset_id,
                section_name=cand.section_name,
                chapter_name=cand.chapter_name,
                start_page=cand.start_page,
                end_page=cand.end_page,
                start_word_offset=cand.start_word_offset,
                end_word_offset=cand.end_word_offset,
                target_word_count=cand.target_word_count,
                actual_word_count=cand.actual_word_count,
                excerpt_text=cand.excerpt_text,
                original_excerpt_text=cand.excerpt_text,
                anonymized_text=cand.anonymized_text,
                language=qres.language,
                language_confidence=qres.language_confidence,
                extraction_strategy=cand.extraction_strategy,
                extraction_method=cand.extraction_method,
                extraction_seed=cand.extraction_seed,
                is_nested=cand.is_nested,
                parent_passage_id=cand.parent_passage_id,
                overlap_group_id=cand.overlap_group_id,
                date_flag=date_flag,
                quality_score=qres.quality_score,
                validation_status=val_status,
                rejection_reasons=rej_reasons,
                contamination_flags=contam_flags,
                quality_metrics=qres.metrics,
                ocr_used=parsed.ocr_used,
                ocr_confidence=parsed.ocr_confidence,
                text_sha256=t_sha,
                simhash64=t_sim,
                minhash_signature=t_mh,
                duplicate_group_id=dup_gid,
                is_duplicate=is_dup,
                pii_detected=cand.pii_detected,
                pii_types=cand.pii_types,
                authorship_label=authorship_label,
                label_provenance=label_provenance,
                verification_status="unreviewed",
                dataset_version=dataset_version,
                linguistic_features=ling_feats,
                extraction_date=datetime.now(timezone.utc),
            )
            db.add(ex_row)
            db.flush()
            # Section 9 & 10: Save individual pure-prose UTF-8 .txt file on disk for every accepted excerpt
            if val_status == "accepted":
                try:
                    txt_root = output_base_dir or get_settings().data_dir
                    saved_txt = save_excerpt_txt_file(
                        txt_root,
                        ex_row,
                        filename_style=str(cfg.get("filename_style", "doc_id")),
                    )
                    try:
                        ex_row.text_file_path = saved_txt.relative_to(txt_root).as_posix()
                    except ValueError:
                        ex_row.text_file_path = str(saved_txt)
                except Exception as txt_exc:
                    logger.warning("Could not write individual TXT file for %s: %s", sample_id, txt_exc)
            created_excerpts.append(ex_row)
            existing_pool.append((ex_row.id, t_sha, t_sim, t_mh, dup_gid))

        if created_excerpts:
            doc_file.extraction_quality_score = round(
                sum(e.quality_score for e in created_excerpts) / len(created_excerpts), 4
            )
            doc_file.detected_language = created_excerpts[0].language
        db.commit()

        return {
            "document_file_id": doc_file.id,
            "sections_detected": len(sections),
            "eligible_words": outcome.total_eligible_words,
            "excerpts_created": len(created_excerpts),
            "excerpts_accepted": accepted_count,
            "excerpts_rejected": rejected_count,
            "duplicates_detected": duplicate_count,
            "words_collected": words_collected,
            "excluded_counts": excl_res.excluded_counts,
            "failures": failures_out,
            "sample_ids": [e.sample_id for e in created_excerpts],
        }
    finally:
        if delete_source_after and file_path.exists():
            try:
                file_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Failed deleting temporary file %s: %s", file_path, exc)


def serialize_excerpt_to_csv_row(
    ex: ExtractedExcerpt,
    *,
    anonymize: bool = False,
    dataset_version_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Serialize an ExtractedExcerpt ORM row into the exact 46-column Section 13 schema."""
    sub: Optional[AcademicSubmission] = ex.submission
    df: Optional[DocumentFile] = ex.document_file
    repo: Optional[Repository] = ex.repository or (sub.repository if sub else None)
    inst: Optional[Institution] = repo.institution if repo else None

    dates_map = get_submission_dates_map(sub) if sub else {}
    pub_d = dates_map.get("publication")
    acc_d = dates_map.get("accession") or dates_map.get("submission")
    avail_d = dates_map.get("availability")
    primary_date = pub_d or acc_d or avail_d

    authors = []
    if sub and not anonymize:
        authors = [
            sa.author.full_name
            for sa in sorted(sub.submission_authors, key=lambda x: x.position)
            if sa.role == "author" and sa.author
        ]

    rights_status = "unknown"
    if sub:
        if sub.rights_compatible_ml is True:
            rights_status = "open_ml_compatible"
        elif sub.rights_compatible_ml is False:
            rights_status = "restricted"

    text_val = (ex.anonymized_text or anonymize_pii_text(ex.excerpt_text)) if anonymize else ex.excerpt_text

    return {
        "sample_id": ex.sample_id,
        "document_id": ex.document_file_id,
        "document_title": sub.title if sub else "",
        "author": "[ANONYMIZED]" if anonymize else "; ".join(authors),
        "institution": inst.name if inst else (repo.name if repo else "Local Upload"),
        "country": inst.country if inst and inst.country else "",
        "faculty": infer_faculty(sub) if sub else "",
        "department": sub.department if sub and sub.department else "",
        "academic_discipline": infer_discipline(sub) if sub else "",
        "document_type": sub.document_type if sub and sub.document_type else "",
        "publication_date": pub_d.normalized_iso if pub_d and pub_d.normalized_iso else "",
        "accession_date": acc_d.normalized_iso if acc_d and acc_d.normalized_iso else "",
        "availability_date": avail_d.normalized_iso if avail_d and avail_d.normalized_iso else "",
        "date_precision": primary_date.precision if primary_date else "unknown",
        "date_source": primary_date.source_field if primary_date and primary_date.source_field else "",
        "repository_url": repo.entry_url if repo else "",
        "submission_url": sub.submission_url if sub else "",
        "source_file_url": df.download_url if df else "",
        "source_file_sha256": df.sha256_checksum if df and df.sha256_checksum else "",
        "section_name": ex.section_name,
        "chapter_name": ex.chapter_name or "",
        "start_page": ex.start_page if ex.start_page is not None else "",
        "end_page": ex.end_page if ex.end_page is not None else "",
        "start_word_offset": ex.start_word_offset,
        "end_word_offset": ex.end_word_offset,
        "target_word_count": ex.target_word_count,
        "actual_word_count": ex.actual_word_count,
        "excerpt_text": text_val,
        "language": ex.language,
        "language_confidence": ex.language_confidence,
        "extraction_strategy": ex.extraction_strategy,
        "extraction_method": ex.extraction_method,
        "extraction_seed": ex.extraction_seed,
        "quality_score": ex.quality_score,
        "ocr_used": ex.ocr_used,
        "ocr_confidence": ex.ocr_confidence if ex.ocr_confidence is not None else "",
        "duplicate_group_id": ex.duplicate_group_id or "",
        "overlap_group_id": ex.overlap_group_id or "",
        "license": sub.license_name if sub and sub.license_name else "",
        "rights_status": rights_status,
        "authorship_label": ex.authorship_label,
        "label_provenance": ex.label_provenance,
        "verification_status": ex.verification_status,
        "extraction_date": ex.extraction_date.isoformat() if ex.extraction_date else "",
        "dataset_version": dataset_version_override or ex.dataset_version or "",
        "dataset_split": ex.dataset_split or "",
    }


class _UnionFind:
    def __init__(self) -> None:
        self.parent: Dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def assign_leak_free_excerpt_splits(
    excerpts: List[ExtractedExcerpt],
    *,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    group_by: str = "document",  # document, author, institution
    holdout_institutions: Optional[List[str]] = None,
    seed: int = 42,
) -> Dict[int, str]:
    """Leak-free ML split assignment (Section 15):
    - All excerpts from the same source document stay in the same split
    - All duplicate excerpts (duplicate_group_id) & overlapping/nested excerpts (overlap_group_id) stay in the same split
    - Supports author-grouped and institution-grouped splitting
    - Supports holding out entire universities exclusively to the test split
    - Stratifies across excerpt length / discipline / year / authorship label with fixed random seed.
    """
    if not excerpts:
        return {}

    total_ratio = max(train_ratio + val_ratio + test_ratio, 1e-6)
    tr_r = train_ratio / total_ratio
    va_r = val_ratio / total_ratio

    holdout_set = {h.strip().lower() for h in (holdout_institutions or []) if h and h.strip()}
    uf = _UnionFind()
    ex_keys: Dict[int, str] = {}
    inst_by_ex: Dict[int, str] = {}

    for ex in excerpts:
        ek = f"ex:{ex.id}"
        ex_keys[ex.id] = ek
        uf.union(ek, f"doc:{ex.document_file_id}")
        if ex.duplicate_group_id:
            uf.union(ek, f"dup:{ex.duplicate_group_id}")
        if ex.overlap_group_id:
            uf.union(ek, f"ovl:{ex.overlap_group_id}")

        sub = ex.submission
        repo = ex.repository or (sub.repository if sub else None)
        inst_name = (repo.institution.name if repo and repo.institution else (repo.name if repo else "local")).strip().lower()
        inst_by_ex[ex.id] = inst_name

        if group_by == "institution":
            uf.union(ek, f"inst:{inst_name}")
        elif group_by == "author" and sub:
            authors = [
                sa.author.normalized_name
                for sa in sub.submission_authors
                if sa.role == "author" and sa.author
            ]
            if authors:
                uf.union(ek, f"author:{authors[0]}")

    clusters: Dict[str, List[ExtractedExcerpt]] = defaultdict(list)
    for ex in excerpts:
        clusters[uf.find(ex_keys[ex.id])].append(ex)

    # Separate external university holdout clusters straight into test
    assignments: Dict[int, str] = {}
    remaining_clusters: List[Tuple[str, List[ExtractedExcerpt]]] = []
    for root, members in sorted(clusters.items(), key=lambda kv: kv[0]):
        if holdout_set and any(inst_by_ex[m.id] in holdout_set for m in members):
            for m in members:
                assignments[m.id] = "test"
        else:
            remaining_clusters.append((root, members))

    # Stratify remaining clusters by dominant (authorship_label, discipline, length_bucket)
    rng = random.Random(seed)
    strata: Dict[str, List[Tuple[str, List[ExtractedExcerpt]]]] = defaultdict(list)
    for root, members in remaining_clusters:
        dom_label = Counter(m.authorship_label for m in members).most_common(1)[0][0]
        dom_disc = Counter((infer_discipline(m.submission) or "general") if m.submission else "general" for m in members).most_common(1)[0][0]
        strata[f"{dom_label}|{dom_disc}"].append((root, members))

    split_totals = {"train": 0, "validation": 0, "test": len(assignments)}
    total_target = len(excerpts)
    target_counts = {
        "train": total_target * tr_r,
        "validation": total_target * va_r,
        "test": total_target * (1.0 - tr_r - va_r),
    }

    for stratum_key in sorted(strata.keys()):
        bucket = strata[stratum_key]
        rng.shuffle(bucket)
        # Sort larger clusters first inside each stratum for tighter ratio balance
        bucket.sort(key=lambda kv: len(kv[1]), reverse=True)
        for _root, members in bucket:
            # Pick split with greatest remaining deficit
            best_split = max(
                ("train", "validation", "test"),
                key=lambda sp: (target_counts[sp] - split_totals[sp]),
            )
            for m in members:
                assignments[m.id] = best_split
            split_totals[best_split] += len(members)

    return assignments


def _write_csv_utf8(path: Path, columns: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)


def _write_jsonl_utf8(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _write_parquet(path: Path, columns: List[str], rows: List[Dict[str, Any]]) -> bool:
    try:
        import pandas as pd

        path.parent.mkdir(parents=True, exist_ok=True)
        df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
        # Coerce mixed optional numeric columns cleanly for Arrow serialization
        optional_numeric_cols = (
            "start_page",
            "end_page",
            "ocr_confidence",
            "ling_mean_dependency_distance",
            "page_count",
            "eligible_body_word_count",
        ) + tuple(
            c
            for c in STYLOMETRIC_AI_CSV_COLUMNS
            if c not in {"ai_predictability_band", "ai_scoring_method"}
        )
        for col in optional_numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df.to_parquet(path, index=False, engine="pyarrow")
        return True
    except Exception as exc:
        logger.warning("Parquet export skipped (%s)", exc)
        return False


def export_excerpts_dataset_bundle(
    db: Session,
    *,
    export_dir: Path,
    dataset_name: str,
    dataset_version: str,
    excerpts: List[ExtractedExcerpt],
    rejected_excerpts: Optional[List[ExtractedExcerpt]] = None,
    extraction_errors: Optional[List[Dict[str, Any]]] = None,
    processing_config: Optional[Dict[str, Any]] = None,
    split_config: Optional[Dict[str, Any]] = None,
    anonymize: bool = False,
    include_linguistic_features: bool = True,
    include_document_summary: bool = True,
    retain_original_documents: bool = False,
    group_by_export: Optional[str] = None,  # institution, year, discipline, document_type, length, section
    random_seed: int = 42,
) -> Dict[str, Any]:
    """Export the full Section 13–16 research dataset directory tree:
      human_candidates/ (100_words.csv, 250_words.csv, 500_words.csv, 1000_words.csv, combined_dataset.{csv,jsonl,parquet}, linguistic_features.csv)
      manifests/ (dataset_manifest.json, collection_methodology.json, processing_configuration.json)
      reports/ (rejected_samples.csv, duplicate_samples.csv, extraction_errors.csv, quality_report.csv)
      original_documents/ (ONLY when retain_original_documents=True)
    """
    hc_dir = export_dir / "human_candidates"
    man_dir = export_dir / "manifests"
    rep_dir = export_dir / "reports"
    hc_dir.mkdir(parents=True, exist_ok=True)
    man_dir.mkdir(parents=True, exist_ok=True)
    rep_dir.mkdir(parents=True, exist_ok=True)

    # Leak-free ML split assignment
    scfg = split_config or {}
    split_map = assign_leak_free_excerpt_splits(
        excerpts,
        train_ratio=float(scfg.get("train_ratio", 0.70)),
        val_ratio=float(scfg.get("val_ratio", 0.15)),
        test_ratio=float(scfg.get("test_ratio", 0.15)),
        group_by=str(scfg.get("group_by", "document")),
        holdout_institutions=scfg.get("holdout_institutions") or [],
        seed=random_seed,
    )
    for ex in excerpts:
        ex.dataset_split = split_map.get(ex.id, "train")
        ex.dataset_version = dataset_version

    # Ensure all excerpts have current v2.0 stylometric, linguistic & AI predictability features
    # using a single fast batched spaCy pass ONLY for uncached/outdated rows, then persist to DB.
    if include_linguistic_features and excerpts:
        stale_excerpts = [ex for ex in excerpts if not is_current_feature_schema(ex.linguistic_features)]
        if stale_excerpts:
            batch_feats = extract_linguistic_features_batch([ex.excerpt_text for ex in stale_excerpts])
            for ex, feats in zip(stale_excerpts, batch_feats):
                ex.linguistic_features = feats

    active_columns = FULL_DATASET_CSV_COLUMNS if include_linguistic_features else EXCERPT_CSV_COLUMNS

    combined_rows: List[Dict[str, Any]] = []
    by_length: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    dup_rows: List[Dict[str, Any]] = []
    quality_rows: List[Dict[str, Any]] = []
    feature_rows: List[Dict[str, Any]] = []
    excerpts_by_doc: Dict[int, List[ExtractedExcerpt]] = defaultdict(list)

    for ex in excerpts:
        excerpts_by_doc[ex.document_file_id].append(ex)
        row = serialize_excerpt_to_csv_row(ex, anonymize=anonymize, dataset_version_override=dataset_version)
        feats: Optional[Dict[str, Any]] = ex.linguistic_features if include_linguistic_features else None
        if include_linguistic_features:
            if not is_current_feature_schema(feats):
                feats = extract_linguistic_features(ex.excerpt_text)
                ex.linguistic_features = feats
            flat_cols = flatten_stylometric_and_ai_columns(feats)
            row = {**row, **flat_cols}
            flat_feat = {
                "sample_id": ex.sample_id,
                "document_id": ex.document_file_id,
                "document_title": row.get("document_title", ""),
                "institution": row.get("institution", ""),
                "publication_date": row.get("publication_date", ""),
                "section_name": ex.section_name,
                "target_word_count": ex.target_word_count,
                "actual_word_count": ex.actual_word_count,
                "authorship_label": ex.authorship_label,
                "dataset_split": ex.dataset_split or "",
                **flat_cols,
                "pos_distribution_json": json.dumps(feats.get("pos_distribution", {})),
                "dependency_distribution_json": json.dumps(feats.get("dependency_distribution", {})),
                "top_bigrams_json": json.dumps((feats.get("ngram_distributions") or {}).get("top_bigrams", {})),
                "top_trigrams_json": json.dumps((feats.get("ngram_distributions") or {}).get("top_trigrams", {})),
                "extractor_library": (feats.get("extractor_metadata") or {}).get("library", ""),
                "spacy_version": (feats.get("extractor_metadata") or {}).get("spacy_version", ""),
                "spacy_model": (feats.get("extractor_metadata") or {}).get("model_name", ""),
                "feature_schema_version": feats.get("feature_schema_version", FEATURE_SCHEMA_VERSION),
            }
            feature_rows.append(flat_feat)

        combined_rows.append(row)
        by_length[int(ex.target_word_count)].append(row)
        if ex.is_duplicate:
            dup_rows.append(row)
        ai_info = (feats or {}).get("ai_predictability") or {}
        quality_rows.append(
            {
                "sample_id": ex.sample_id,
                "document_id": ex.document_file_id,
                "target_word_count": ex.target_word_count,
                "actual_word_count": ex.actual_word_count,
                "section_name": ex.section_name,
                "language": ex.language,
                "language_confidence": ex.language_confidence,
                "quality_score": ex.quality_score,
                "ai_predictability_score": ai_info.get("ai_predictability_score", ""),
                "ai_predictability_band": ai_info.get("ai_predictability_band", ""),
                "validation_status": ex.validation_status,
                "contamination_flags": ";".join(ex.contamination_flags or []),
                "rejection_reasons": ";".join(ex.rejection_reasons or []),
                "dataset_split": ex.dataset_split or "",
            }
        )

    # Write per-length CSVs (always create the 4 standard files + any custom lengths)
    written_files: List[str] = []
    standard_lengths = {100, 250, 500, 1000} | set(by_length.keys())
    for length in sorted(standard_lengths):
        p = hc_dir / f"{length}_words.csv"
        _write_csv_utf8(p, active_columns, by_length.get(length, []))
        written_files.append(str(p.relative_to(export_dir)))

    # Write combined CSV, JSONL, Parquet
    comb_csv = hc_dir / "combined_dataset.csv"
    comb_jsonl = hc_dir / "combined_dataset.jsonl"
    comb_parquet = hc_dir / "combined_dataset.parquet"
    _write_csv_utf8(comb_csv, active_columns, combined_rows)
    _write_jsonl_utf8(comb_jsonl, combined_rows)
    parquet_ok = _write_parquet(comb_parquet, active_columns, combined_rows)
    written_files.extend(["human_candidates/combined_dataset.csv", "human_candidates/combined_dataset.jsonl"])
    if parquet_ok:
        written_files.append("human_candidates/combined_dataset.parquet")

    # Optional grouped exports
    if group_by_export:
        grp_dir = hc_dir / f"grouped_by_{sanitize_path_segment(group_by_export)}"
        groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        col_map = {
            "institution": "institution",
            "year": "publication_date",
            "discipline": "academic_discipline",
            "document_type": "document_type",
            "length": "target_word_count",
            "section": "section_name",
        }
        key_col = col_map.get(group_by_export, "institution")
        for r in combined_rows:
            val = str(r.get(key_col) or "unknown")
            if group_by_export == "year" and len(val) >= 4:
                val = val[:4]
            groups[sanitize_path_segment(val) or "unknown"].append(r)
        for gname, grows in groups.items():
            gp = grp_dir / f"{gname}.csv"
            _write_csv_utf8(gp, active_columns, grows)
            written_files.append(str(gp.relative_to(export_dir)))

    # Dedicated linguistic features matrix & Per-Document (1-row-per-file) Stylometrics + AI Summary CSV
    doc_summary_rows: List[Dict[str, Any]] = []
    if include_linguistic_features and feature_rows:
        feat_csv = hc_dir / "linguistic_features.csv"
        _write_csv_utf8(feat_csv, list(feature_rows[0].keys()), feature_rows)
        written_files.append("human_candidates/linguistic_features.csv")

        if include_document_summary:
            # Build 1-row-per-document summary combining each file's extracted prose.
            # Computes exact document-level lexical diversity, readability & AI predictability directly
            # on the full combined prose, and blends word-weighted spaCy POS/dependency metrics from
            # the document's already-cached spaCy excerpt analyses so 200+ files export in ~1-2 seconds!
            doc_ids_ordered = sorted(excerpts_by_doc.keys())
            doc_combined_texts: List[str] = []
            for did in doc_ids_ordered:
                doc_exs = sorted(excerpts_by_doc[did], key=lambda e: (e.start_word_offset, e.target_word_count))
                non_nested = [e for e in doc_exs if not e.is_nested] or doc_exs
                doc_combined_texts.append("\n\n".join(e.excerpt_text for e in non_nested if e.excerpt_text))

            doc_feats_batch = extract_linguistic_features_batch(doc_combined_texts, use_spacy=False)
            for did, doc_feats in zip(doc_ids_ordered, doc_feats_batch):
                doc_exs = excerpts_by_doc[did]
                rep_ex = doc_exs[0]
                base_row = serialize_excerpt_to_csv_row(rep_ex, anonymize=anonymize, dataset_version_override=dataset_version)
                df_obj = rep_ex.document_file

                # Blend cached spaCy POS ratios & dependency/parse-tree metrics weighted by excerpt word count
                pos_keys = (
                    "noun", "propn", "verb", "aux", "adj", "adv", "pron", "adp",
                    "det", "cconj", "sconj", "num", "pos_entropy", "pos_bigram_entropy",
                )
                syn_avg_keys = (
                    "mean_dependency_distance", "dependency_distance_std",
                    "mean_parse_tree_depth", "relative_clause_per_sentence",
                    "adv_clause_per_sentence", "prep_phrase_per_sentence",
                    "passive_voice_ratio", "noun_chunk_avg_length", "left_branching_ratio",
                )
                total_w = 0.0
                weighted_pos: Dict[str, float] = {k: 0.0 for k in pos_keys}
                syn_num: Dict[str, float] = {k: 0.0 for k in syn_avg_keys}
                syn_den: Dict[str, float] = {k: 0.0 for k in syn_avg_keys}
                max_dd = 0
                max_td = 0
                for e in doc_exs:
                    ef = e.linguistic_features if isinstance(e.linguistic_features, dict) else {}
                    w = float(e.actual_word_count or ef.get("word_count") or 0)
                    if w <= 0:
                        continue
                    epos = ef.get("pos_ratios")
                    if isinstance(epos, dict):
                        total_w += w
                        for pk in pos_keys:
                            weighted_pos[pk] += w * float(epos.get(pk, 0.0) or 0.0)
                    esyn = ef.get("syntactic_complexity") or {}
                    for sk in syn_avg_keys:
                        val = esyn.get(sk)
                        if val is not None and val != "":
                            syn_num[sk] += w * float(val)
                            syn_den[sk] += w
                    max_dd = max(max_dd, int(esyn.get("max_dependency_distance") or 0))
                    max_td = max(max_td, int(esyn.get("max_parse_tree_depth") or 0))
                if total_w > 0:
                    doc_feats["pos_ratios"] = {pk: round(val / total_w, 4) for pk, val in weighted_pos.items()}
                    doc_feats["lexical_density"] = round(
                        (weighted_pos["noun"] + weighted_pos["verb"] + weighted_pos["adj"] + weighted_pos["adv"]) / total_w,
                        4,
                    )
                for sk in syn_avg_keys:
                    if syn_den[sk] > 0:
                        doc_feats["syntactic_complexity"][sk] = round(syn_num[sk] / syn_den[sk], 4)
                if max_dd > 0:
                    doc_feats["syntactic_complexity"]["max_dependency_distance"] = max_dd
                if max_td > 0:
                    doc_feats["syntactic_complexity"]["max_parse_tree_depth"] = max_td

                ex_ai_scores = [
                    float(((e.linguistic_features or {}).get("ai_predictability") or {}).get("ai_predictability_score", 0.0))
                    for e in doc_exs
                    if isinstance(e.linguistic_features, dict) and isinstance(e.linguistic_features.get("ai_predictability"), dict)
                ]
                mean_ai = round(sum(ex_ai_scores) / len(ex_ai_scores), 4) if ex_ai_scores else doc_feats["ai_predictability"]["ai_predictability_score"]
                min_ai = round(min(ex_ai_scores), 4) if ex_ai_scores else mean_ai
                max_ai = round(max(ex_ai_scores), 4) if ex_ai_scores else mean_ai
                mean_q = round(sum(float(e.quality_score or 0.0) for e in doc_exs) / len(doc_exs), 4)
                doc_summary_rows.append(
                    {
                        "document_id": did,
                        "document_filename": df_obj.original_filename if df_obj else "",
                        "document_title": base_row["document_title"],
                        "author": base_row["author"],
                        "institution": base_row["institution"],
                        "country": base_row["country"],
                        "faculty": base_row["faculty"],
                        "department": base_row["department"],
                        "academic_discipline": base_row["academic_discipline"],
                        "document_type": base_row["document_type"],
                        "publication_date": base_row["publication_date"],
                        "accession_date": base_row["accession_date"],
                        "availability_date": base_row["availability_date"],
                        "date_precision": base_row["date_precision"],
                        "repository_url": base_row["repository_url"],
                        "submission_url": base_row["submission_url"],
                        "source_file_url": base_row["source_file_url"],
                        "source_file_sha256": base_row["source_file_sha256"],
                        "detected_format": df_obj.detected_format if df_obj and df_obj.detected_format else "",
                        "page_count": df_obj.page_count if df_obj and df_obj.page_count is not None else "",
                        "eligible_body_word_count": df_obj.word_count if df_obj and df_obj.word_count is not None else "",
                        "excerpts_count": len(doc_exs),
                        "total_excerpt_words": sum(int(e.actual_word_count or 0) for e in doc_exs),
                        "mean_quality_score": mean_q,
                        "language": rep_ex.language,
                        "authorship_label": rep_ex.authorship_label,
                        "dataset_split": rep_ex.dataset_split or "",
                        "doc_mean_ai_predictability_score": mean_ai,
                        "doc_min_ai_predictability_score": min_ai,
                        "doc_max_ai_predictability_score": max_ai,
                        **flatten_stylometric_and_ai_columns(doc_feats),
                    }
                )
            doc_sum_csv = hc_dir / "document_level_stylometrics_ai.csv"
            _write_csv_utf8(doc_sum_csv, DOCUMENT_SUMMARY_CSV_COLUMNS, doc_summary_rows)
            written_files.append("human_candidates/document_level_stylometrics_ai.csv")

    # Reports
    rej_rows = [
        {
            **serialize_excerpt_to_csv_row(rx, anonymize=anonymize, dataset_version_override=dataset_version),
            "rejection_reasons": "; ".join(rx.rejection_reasons or []),
        }
        for rx in (rejected_excerpts or [])
    ]
    _write_csv_utf8(rep_dir / "rejected_samples.csv", EXCERPT_CSV_COLUMNS + ["rejection_reasons"], rej_rows)
    _write_csv_utf8(rep_dir / "duplicate_samples.csv", EXCERPT_CSV_COLUMNS, dup_rows)
    _write_csv_utf8(
        rep_dir / "extraction_errors.csv",
        ["document_file_id", "submission_id", "document_title", "target_word_count", "strategy", "section_name", "reason", "available_words"],
        extraction_errors or [],
    )
    _write_csv_utf8(
        rep_dir / "quality_report.csv",
        [
            "sample_id", "document_id", "target_word_count", "actual_word_count", "section_name",
            "language", "language_confidence", "quality_score", "ai_predictability_score", "ai_predictability_band",
            "validation_status", "contamination_flags", "rejection_reasons", "dataset_split",
        ],
        quality_rows,
    )

    # Original documents folder — ONLY populated when full-document retention is enabled
    copied_originals = 0
    if retain_original_documents:
        orig_root = export_dir / "original_documents"
        seen_doc_ids: set[int] = set()
        for ex in excerpts:
            if ex.document_file_id in seen_doc_ids:
                continue
            seen_doc_ids.add(ex.document_file_id)
            df = ex.document_file
            sub = ex.submission
            if not df or not df.local_path:
                continue
            src = Path(df.local_path)
            if not src.is_file():
                continue
            repo = ex.repository or (sub.repository if sub else None)
            inst_name = sanitize_path_segment(repo.institution.name if repo and repo.institution else (repo.name if repo else "Institution"))
            dates_map = get_submission_dates_map(sub) if sub else {}
            pub = dates_map.get("publication")
            year_dir = str(pub.year) if pub and pub.year else "Unknown_Year"
            date_prefix = pub.normalized_iso if pub and pub.normalized_iso else "Undated"
            title_slug = sanitize_path_segment(sub.title if sub else src.stem, max_len=90)
            dest = orig_root / inst_name / year_dir / f"{date_prefix}_{title_slug}{src.suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.copy2(src, dest)
                copied_originals += 1

    # Compute SHA-256 checksums for reproducibility manifest
    checksums: Dict[str, str] = {}
    for rel in written_files:
        fp = export_dir / rel
        if fp.is_file():
            h = hashlib.sha256()
            with fp.open("rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            checksums[rel] = h.hexdigest()

    split_dist = dict(Counter(r["dataset_split"] for r in combined_rows))
    length_dist = dict(Counter(str(r["target_word_count"]) for r in combined_rows))
    section_dist = dict(Counter(r["section_name"] for r in combined_rows))
    inst_dist = dict(Counter(r["institution"] for r in combined_rows))
    total_words = sum(int(r["actual_word_count"]) for r in combined_rows)
    doc_checksums: Dict[str, str] = {}
    for ex in excerpts:
        if ex.document_file and ex.document_file.sha256_checksum:
            doc_checksums[str(ex.document_file_id)] = ex.document_file.sha256_checksum

    manifest_obj = {
        "dataset_name": dataset_name,
        "dataset_version": dataset_version,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "software_version": get_settings().app_version,
        "python_version": platform.python_version(),
        "tokenization_rule": TOKENIZATION_RULE_DOC,
        "random_seed": random_seed,
        "anonymized": anonymize,
        "retain_original_documents": retain_original_documents,
        "original_documents_exported": copied_originals,
        "counts": {
            "total_excerpts": len(combined_rows),
            "total_words": total_words,
            "unique_documents": len({ex.document_file_id for ex in excerpts}),
            "rejected_samples": len(rej_rows),
            "duplicate_samples": len(dup_rows),
            "extraction_errors": len(extraction_errors or []),
        },
        "distributions": {
            "by_split": split_dist,
            "by_word_length": length_dist,
            "by_section": section_dist,
            "by_institution": inst_dist,
        },
        "document_checksums": doc_checksums,
        "file_checksums_sha256": checksums,
    }

    methodology_obj = {
        "title": f"Academic Corpus Collection Methodology — {dataset_name} v{dataset_version}",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "collection_procedure": (
            "Documents were retrieved from publicly accessible university digital repositories "
            "via official APIs (DSpace REST, OAI-PMH, InvenioRDM, EPrints) or permitted crawling "
            "respecting robots.txt and rate limits. Where excerpt-only mode was selected, temporary "
            "source files were streamed for layout analysis and immediately deleted after extraction."
        ),
        "segmentation_and_exclusion": (
            "Each document was parsed with typography and bounding-box layout awareness, segmented into "
            "front matter, eligible academic body sections, and back matter with per-section confidence "
            "scores, and filtered to remove tables, equations, code, captions, footnotes, headers/footers, "
            "page numbers, watermarks, questionnaires, references, appendices, and boilerplate while "
            "preserving original spelling, punctuation, capitalization, and grammatical structure verbatim."
        ),
        "authorship_labeling_policy": (
            "Historical documents dated prior to the configured cutoff are provisionally labeled "
            "'candidate_human' with explicit date provenance and precision. Missing dates are never fabricated "
            "and publication dates are stored separately from repository accession/upload dates. "
            "AI-detection scores are never used to filter historical candidate_human samples."
        ),
        "leakage_prevention": (
            "Dataset splits were computed using Union-Find grouping so all excerpts from the same source "
            "document, exact/near-duplicate cluster, and nested/overlapping passage group remain within a "
            "single split. External university holdout is supported for out-of-domain evaluation."
        ),
        "tokenization_rule": TOKENIZATION_RULE_DOC,
        "summary_counts": manifest_obj["counts"],
        "split_distribution": split_dist,
    }

    proc_cfg_obj = {
        "processing_configuration": processing_config or DEFAULT_EXTRACTION_CONFIG,
        "split_configuration": scfg,
        "anonymize": anonymize,
        "include_linguistic_features": include_linguistic_features,
        "retain_original_documents": retain_original_documents,
        "random_seed": random_seed,
    }

    (man_dir / "dataset_manifest.json").write_text(json.dumps(manifest_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    (man_dir / "collection_methodology.json").write_text(json.dumps(methodology_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    (man_dir / "processing_configuration.json").write_text(json.dumps(proc_cfg_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    db.commit()

    return {
        "export_dir": str(export_dir),
        "manifest_path": str(man_dir / "dataset_manifest.json"),
        "methodology_path": str(man_dir / "collection_methodology.json"),
        "config_path": str(man_dir / "processing_configuration.json"),
        "total_excerpts": len(combined_rows),
        "total_words": total_words,
        "unique_documents": manifest_obj["counts"]["unique_documents"],
        "split_distribution": split_dist,
        "written_files": written_files,
    }
