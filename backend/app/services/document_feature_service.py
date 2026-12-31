from __future__ import annotations

import csv
import gc
import io
import json
import logging
import math
import re
import statistics
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.app.api.routes.documents import _apply_document_only_filter
from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DocumentFile,
    HarvestCampaign,
    Repository,
)
from backend.app.services.commercial_architectures import COMMERCIAL_REPLICATION_CSV_COLUMNS
from backend.app.services.stylometrics_service import (
    FEATURE_DIMENSIONS,
    FEATURE_SCHEMA_VERSION,
    NON_NUMERIC_FEATURE_COLUMNS,
    STYLOMETRIC_AI_CSV_COLUMNS,
    compute_false_positive_feature_comparison,
    extract_linguistic_features,
    flatten_stylometric_and_ai_columns,
    is_current_feature_schema,
)
from backend.app.services.thesis_guardrails import resolve_canonical_institution
from backend.app.services.view_a_processor import (
    normalize_view_a_text_nondestructive,
    process_pdf_to_view_a,
    save_immutable_view_files,
)

FEATURE_ATTRIBUTION_CSV_COLUMNS: List[str] = [
    "attr_internal_neural_perplexity",
    "attr_internal_perplexity_burstiness_cv",
    "attr_internal_fast_detectgpt_curvature",
    "attr_internal_binoculars_ratio",
    "attr_internal_detect_lrr_score",
    "attr_internal_gltr_top10_pct",
    "attr_ling_burstiness_cv",
    "attr_ling_burstiness_fano_factor",
    "attr_stylo_avg_sentence_length",
    "attr_stylo_mtld",
    "attr_stylo_mattr",
    "attr_stylo_yules_k",
    "attr_ling_punctuation_entropy",
    "attr_stylo_heylighen_formality_f",
    "attr_ling_passive_voice_ratio",
    "attr_ling_mean_dependency_distance",
    "attr_ling_mean_parse_tree_depth",
    "attr_ling_discourse_markers_per_1k",
    "attr_stylo_nominalization_ratio",
    "attr_ling_hedge_density_per_1k",
    "attr_ai_ngram_repetition_rate",
    "attr_ling_adjacent_sent_lexical_overlap",
    "attr_ke_formulaic_thesis_phrases_per_1k",
    "attr_ke_british_spelling_per_1k",
    "attr_ling_flesch_kincaid_grade",
]

INTERNAL_AI_CSV_COLUMNS: List[str] = [
    "internal_ai_score_pct",
    "internal_ai_band",
    "internal_ai_fp_flag",
    "internal_chunks_analyzed",
    "internal_score_explanation_summary",
    "internal_roberta_ai_pct",
    "internal_roberta_max_chunk_pct",
    "internal_roberta_min_chunk_pct",
    "internal_roberta_chunk_sd",
    "internal_roberta_flagged_chunks_pct",
    "internal_roberta_ai_flag",
    "internal_roberta_ai_why",
    "internal_roberta_openai_pct",
    "internal_roberta_openai_max_chunk_pct",
    "internal_roberta_openai_flagged_chunks_pct",
    "internal_roberta_openai_flag",
    "internal_roberta_openai_why",
    "internal_roberta_academic_pct",
    "internal_roberta_academic_max_chunk_pct",
    "internal_roberta_academic_flagged_chunks_pct",
    "internal_roberta_academic_flag",
    "internal_roberta_academic_why",
    "internal_fast_detectgpt_ai_pct",
    "internal_fast_detectgpt_curvature",
    "internal_fast_detectgpt_flag",
    "internal_fast_detectgpt_why",
    "internal_binoculars_ai_pct",
    "internal_binoculars_ratio",
    "internal_observer_perplexity",
    "internal_binoculars_flag",
    "internal_binoculars_why",
    "internal_detect_lrr_ai_pct",
    "internal_detect_lrr_score",
    "internal_detect_lrr_flag",
    "internal_detect_lrr_why",
    "internal_neural_perplexity",
    "internal_perplexity_min",
    "internal_perplexity_max",
    "internal_perplexity_sd",
    "internal_perplexity_burstiness_cv",
    "internal_gltr_top10_pct",
    "internal_gltr_top100_pct",
    "internal_gltr_top1000_pct",
    "internal_gltr_gt1000_pct",
    "internal_stylometric_ai_pct",
    "internal_stylometric_flag",
    "internal_stylometric_why",
    "explain_perplexity_level",
    "explain_burstiness_level",
    "explain_lexical_diversity_level",
    "explain_formality_level",
    "explain_syntactic_complexity_level",
    "explain_kenyan_framing_level",
    "explain_top_ai_pushing_features",
    "explain_top_human_pulling_features",
    "explain_attribution_source",
    "explain_oof_fp_prob_pct",
    "internal_scanner_engine",
] + list(COMMERCIAL_REPLICATION_CSV_COLUMNS) + list(FEATURE_ATTRIBUTION_CSV_COLUMNS)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Exact Thesis CSV Columns (Metadata + 134 Thesis Features + 5 AI Detectors)
# ---------------------------------------------------------------------------

THESIS_METADATA_COLUMNS: List[str] = [
    "doc_id",
    "file_name",
    "document_title",
    "university",
    "repository_name",
    "date_published",
    "year_published",
    "date_source",
    "discipline",
    "doc_type",
    "author_id",
    "language",
    "eligibility_status",
    "provenance_status",
    "extraction_quality",
    "page_count",
    "file_size_bytes",
    "text_source",
    "text_length_bucket",
    "source_url",
    "sha256_checksum",
]

# Five AI Detector Columns explicitly configured for thesis empirical analysis:
# Drillbit, Turnitin, GPTZero (ChatGPT Zero), QuillBot, and Copyleaks
AI_DETECTOR_SPECS: List[Dict[str, str]] = [
    {"key": "drillbit", "label": "Drillbit", "pct_col": "drillbit_ai_pct", "flag_col": "drillbit_flag"},
    {"key": "turnitin", "label": "Turnitin", "pct_col": "turnitin_ai_pct", "flag_col": "turnitin_flag"},
    {"key": "gptzero", "label": "GPTZero (ChatGPT Zero)", "pct_col": "gptzero_ai_pct", "flag_col": "gptzero_flag"},
    {"key": "quillbot", "label": "QuillBot", "pct_col": "quillbot_ai_pct", "flag_col": "quillbot_flag"},
    {"key": "copyleaks", "label": "Copyleaks", "pct_col": "copyleaks_ai_pct", "flag_col": "copyleaks_flag"},
]

THESIS_AI_DETECTOR_COLUMNS: List[str] = [
    "drillbit_ai_pct",
    "drillbit_flag",
    "turnitin_ai_pct",
    "turnitin_flag",
    "gptzero_ai_pct",
    "gptzero_flag",
    "quillbot_ai_pct",
    "quillbot_flag",
    "copyleaks_ai_pct",
    "copyleaks_flag",
    "consensus_ai_pct",
    "any_detector_false_positive",
    "detector_notes",
]

THESIS_DOCUMENT_FEATURES_CSV_COLUMNS: List[str] = (
    THESIS_METADATA_COLUMNS + STYLOMETRIC_AI_CSV_COLUMNS + THESIS_AI_DETECTOR_COLUMNS
)

THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS: List[str] = (
    THESIS_METADATA_COLUMNS + STYLOMETRIC_AI_CSV_COLUMNS + INTERNAL_AI_CSV_COLUMNS + THESIS_AI_DETECTOR_COLUMNS
)

# Progress tracking store (Redis-backed with process-local & PostgreSQL fallback)
_LOCAL_JOB_PROGRESS: Dict[str, Dict[str, Any]] = {}
_LOCAL_FEAT_CANCEL: set[str] = set()


def _get_redis():
    try:
        import redis

        r = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, socket_timeout=2, decode_responses=True)
        r.ping()
        return r
    except Exception:
        return None


def _is_feature_job_cancelled(job_id: str) -> bool:
    if "__ALL__" in _LOCAL_FEAT_CANCEL or job_id in _LOCAL_FEAT_CANCEL:
        return True
    r = _get_redis()
    if r is not None:
        try:
            if r.get("arh:doc_feat_cancel:__ALL__") or r.get(f"arh:doc_feat_cancel:{job_id}"):
                return True
        except Exception:
            pass
    return False


def _clear_feature_job_cancel(job_id: str) -> None:
    _LOCAL_FEAT_CANCEL.discard(job_id)
    _LOCAL_FEAT_CANCEL.discard("__ALL__")
    r = _get_redis()
    if r is not None:
        try:
            r.delete(f"arh:doc_feat_cancel:{job_id}", "arh:doc_feat_cancel:__ALL__")
        except Exception:
            pass


def request_cancel_feature_extraction(job_id: Optional[str] = None) -> Dict[str, Any]:
    """Stop an active background feature extraction job cleanly after the current document."""
    from backend.app.services.background_pipeline_service import mark_stage_desired

    latest = get_feature_job_progress(job_id)
    target_id = job_id or (latest.get("job_id") if latest else None)
    _LOCAL_FEAT_CANCEL.add("__ALL__")
    if target_id:
        _LOCAL_FEAT_CANCEL.add(target_id)
    r = _get_redis()
    if r is not None:
        try:
            r.setex("arh:doc_feat_cancel:__ALL__", 600, "1")
            if target_id:
                r.setex(f"arh:doc_feat_cancel:{target_id}", 600, "1")
        except Exception:
            pass
    # Also turn off desired_running & auto_feature_extraction so Beat watchdog respects Stop
    mark_stage_desired("feature", desired_running=False, disable_auto=True)
    if latest and latest.get("status") in {"running", "queued"}:
        latest["status"] = "stopping"
        latest["current_file"] = "Stopping cleanly after current document (completed features preserved)..."
        latest["updated_at"] = datetime.now(timezone.utc).isoformat()
        if target_id:
            _save_job_progress(target_id, latest)
    return {
        "status": "stopping",
        "job_id": target_id,
        "processed_so_far": (latest or {}).get("processed", 0),
        "message": "Feature extraction stop requested. Already extracted documents remain saved, and auto-background extraction has been paused until you click Start or re-enable it.",
    }


def _save_job_progress(job_id: str, state: Dict[str, Any], *, persist_db: bool = True) -> None:
    _LOCAL_JOB_PROGRESS[job_id] = dict(state)
    r = _get_redis()
    if r is not None:
        try:
            r.setex(f"arh:doc_feat_job:{job_id}", 86400, json.dumps(state))
            r.setex("arh:doc_feat_job:latest", 86400, job_id)
        except Exception:
            pass
    if persist_db:
        from backend.app.services.background_pipeline_service import save_persistent_stage_state

        save_persistent_stage_state("feature", state)


def get_feature_job_progress(job_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    r = _get_redis()
    target_id = job_id
    if r is not None:
        try:
            if not target_id:
                target_id = r.get("arh:doc_feat_job:latest")
            if target_id:
                raw = r.get(f"arh:doc_feat_job:{target_id}")
                if raw:
                    return json.loads(raw)
        except Exception:
            pass
    if target_id and target_id in _LOCAL_JOB_PROGRESS:
        return dict(_LOCAL_JOB_PROGRESS[target_id])
    if not target_id and _LOCAL_JOB_PROGRESS:
        latest_key = list(_LOCAL_JOB_PROGRESS.keys())[-1]
        return dict(_LOCAL_JOB_PROGRESS[latest_key])
    # Fallback to durable PostgreSQL checkpoint if Redis expired or restarted
    try:
        from backend.app.services.background_pipeline_service import load_pipeline_config

        with SessionLocal() as db:
            cfg = load_pipeline_config(db)
            st = cfg.get("feature_last_state")
            if isinstance(st, dict) and (not job_id or st.get("job_id") == job_id):
                return dict(st)
    except Exception:
        pass
    return None


def _text_length_bucket(word_count: int) -> str:
    if word_count <= 0:
        return "empty"
    if word_count < 1000:
        return "<1k_words"
    if word_count < 3000:
        return "1k_to_3k_words"
    if word_count < 6000:
        return "3k_to_6k_words"
    if word_count < 10000:
        return "6k_to_10k_words"
    return ">10k_words"


def _resolve_publication_date(sub: Optional[AcademicSubmission]) -> Tuple[str, Optional[int], str]:
    if not sub:
        return "", None, ""
    # Prefer DateMetadata publication row when present, else verified/repo year
    pub_dm: Optional[DateMetadata] = None
    for dm in (sub.dates or []):
        if dm.date_role == "publication" and (dm.normalized_iso or dm.year):
            pub_dm = dm
            break
    if pub_dm:
        iso = pub_dm.normalized_iso or (str(pub_dm.year) if pub_dm.year else "")
        yr = sub.year_verified or pub_dm.year or sub.repo_year
        src = pub_dm.source_field or "date_metadata.publication"
        return iso, yr, src
    yr = sub.year_verified or sub.repo_year or sub.internal_pdf_year
    if yr:
        src = "verified_dual_date" if sub.year_verified else ("repo_year" if sub.repo_year else "internal_pdf_year")
        return str(yr), int(yr), src
    return "", None, ""


def _resolve_university(doc: DocumentFile, sub: Optional[AcademicSubmission], db: Session) -> Tuple[str, str]:
    repo = (sub.repository if sub else None) or (db.get(Repository, doc.repository_id) if doc.repository_id else None)
    repo_name = repo.name if repo else ""
    univ = (
        (repo.institution_canonical if repo and repo.institution_canonical else None)
        or resolve_canonical_institution(
            base_url=repo.base_url if repo else None,
            handle=sub.handle if sub else None,
            fallback_name=repo.institution.name if repo and repo.institution else repo_name,
        )
    )
    return univ, repo_name


_JUNK_DOC_KEYWORDS: Tuple[str, ...] = (
    "fee structure",
    "fees structure",
    "tuition fee",
    "tender",
    "procurement",
    "vacancy",
    "vacancies",
    "kuccps",
    "service charter",
    "timetable",
    "prospectus",
    "brochure",
    "application form",
    "admission form",
    "clearance form",
    "memo",
    "circular",
    "notice",
    "call for papers",
    "advert",
    "job description",
)


def _query_downloaded_documents(
    db: Session,
    *,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[List[int]] = None,
    included_only: bool = False,
    extracted_only: bool = False,
    min_internal_ai_pct: Optional[float] = None,
    search: Optional[str] = None,
    min_size_kb: Optional[float] = None,
    max_size_kb: Optional[float] = None,
    min_words: Optional[int] = None,
    max_words: Optional[int] = None,
    min_year: Optional[int] = None,
    max_year: Optional[int] = None,
    missing_or_post_cutoff_date: bool = False,
    non_academic_only: bool = False,
    university: Optional[str] = None,
):
    q = (
        _apply_document_only_filter(db.query(DocumentFile))
        .join(AcademicSubmission, AcademicSubmission.id == DocumentFile.submission_id)
        .outerjoin(Repository, Repository.id == DocumentFile.repository_id)
        .filter(
            DocumentFile.download_status == "completed",
            DocumentFile.local_path.isnot(None),
        )
    )
    if document_ids:
        q = q.filter(DocumentFile.id.in_(document_ids))
    if repository_id:
        q = q.filter(DocumentFile.repository_id == repository_id)
    if campaign_id:
        camp = db.get(HarvestCampaign, campaign_id)
        if camp and camp.repository_ids:
            q = q.filter(DocumentFile.repository_id.in_(list(camp.repository_ids)))
    if included_only:
        q = q.filter(DocumentFile.eligibility_status == "INCLUDED")
    if extracted_only:
        q = q.filter(DocumentFile.stylometric_features.isnot(None))
    if min_internal_ai_pct is not None:
        q = q.filter(
            DocumentFile.internal_ai_score_pct.isnot(None),
            DocumentFile.internal_ai_score_pct >= float(min_internal_ai_pct),
        )
    if min_size_kb is not None:
        q = q.filter(func.coalesce(DocumentFile.file_size_bytes, 0) >= int(round(float(min_size_kb) * 1024)))
    if max_size_kb is not None:
        q = q.filter(func.coalesce(DocumentFile.file_size_bytes, 0) <= int(round(float(max_size_kb) * 1024)))

    wc_expr = func.coalesce(DocumentFile.view_a_word_count, DocumentFile.word_count, 0)
    if min_words is not None:
        q = q.filter(wc_expr >= int(min_words))
    if max_words is not None:
        q = q.filter(wc_expr <= int(max_words))

    yr_expr = func.coalesce(
        AcademicSubmission.year_verified,
        AcademicSubmission.repo_year,
        AcademicSubmission.internal_pdf_year,
    )
    if min_year is not None:
        q = q.filter(yr_expr.isnot(None), yr_expr >= int(min_year))
    if max_year is not None:
        q = q.filter(yr_expr.isnot(None), yr_expr <= int(max_year))
    if missing_or_post_cutoff_date:
        q = q.filter(or_(yr_expr.is_(None), yr_expr > 2020))

    if non_academic_only:
        kw_clauses = [AcademicSubmission.is_academic_scholarly == False]  # noqa: E712
        for kw in _JUNK_DOC_KEYWORDS:
            pat = f"%{kw}%"
            kw_clauses.append(AcademicSubmission.title.ilike(pat))
            kw_clauses.append(DocumentFile.original_filename.ilike(pat))
            kw_clauses.append(AcademicSubmission.submission_url.ilike(pat))
        q = q.filter(or_(*kw_clauses))

    if university and university.strip():
        u_pat = f"%{university.strip()}%"
        q = q.filter(
            or_(
                Repository.institution_canonical.ilike(u_pat),
                Repository.name.ilike(u_pat),
            )
        )

    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.filter(
            AcademicSubmission.title.ilike(term)
            | DocumentFile.original_filename.ilike(term)
            | AcademicSubmission.discipline_stratum.ilike(term)
            | Repository.institution_canonical.ilike(term)
            | Repository.name.ilike(term)
        )
    return q


def extract_features_for_document(
    db: Session,
    doc: DocumentFile,
    *,
    force_reextract: bool = False,
    use_spacy: bool = True,
) -> Tuple[bool, str]:
    """Extract & persist v4.0 thesis stylometric/linguistic features for one downloaded DocumentFile.
    Reuses existing View A clean body text when available (<1ms), or parses the PDF cleanly
    using View A non-destructive body segmentation and caches the clean text for future runs.
    Returns (extracted_or_cached_ok, status_code)."""
    if not force_reextract and is_current_feature_schema(doc.stylometric_features):
        return True, "cached"

    settings = get_settings()
    clean_text = ""
    text_source = "unknown"

    # 1. Fast path: reuse existing non-destructive View A clean academic prose
    if doc.view_a_path and Path(doc.view_a_path).is_file():
        clean_text = Path(doc.view_a_path).read_text(encoding="utf-8", errors="replace").strip()
        text_source = "view_a_clean_body"

    # 2. Second path: reuse extracted_text_path if substantive
    if len(clean_text) < 200 and doc.extracted_text_path and Path(doc.extracted_text_path).is_file():
        raw_t = Path(doc.extracted_text_path).read_text(encoding="utf-8", errors="replace")
        clean_text = normalize_view_a_text_nondestructive(raw_t)
        text_source = "extracted_text_cleaned"

    # 3. Full parse path: parse original PDF/DOCX cleanly into View A & cache it
    if len(clean_text) < 200:
        if not doc.local_path or not Path(doc.local_path).is_file():
            doc.feature_extraction_error = "FILE_NOT_FOUND_ON_DISK"
            return False, "missing_file"
        try:
            sub = doc.submission
            author_names = [
                sa.author.full_name
                for sa in (getattr(sub, "submission_authors", None) or [])
                if sa.author and sa.author.full_name
            ] if sub else []
            va_res = process_pdf_to_view_a(
                Path(doc.local_path),
                detected_format=(doc.detected_format or "pdf").lower(),
                author_names=author_names,
                enable_ocr=False,
            )
            clean_text = va_res.view_a_text
            text_source = "parsed_pdf_view_a"
            effective_wc = va_res.word_count
            # Fallback for single-chapter uploads, articles, or plain .txt files without cover/Chapter-1 headers
            if len((clean_text or "").strip()) < 80 and len((va_res.raw_full_text or "").strip()) >= 80:
                from backend.app.services.view_a_processor import scrub_pii_dpa2019

                norm_raw = normalize_view_a_text_nondestructive(va_res.raw_full_text)
                clean_text, _pii_log = scrub_pii_dpa2019(norm_raw, author_names=author_names)
                text_source = "parsed_raw_fallback_nondestructive"
                effective_wc = len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", clean_text))

            if effective_wc > 0:
                feat_corpus_root = settings.data_dir / "thesis_features"
                raw_p, va_p = save_immutable_view_files(
                    feat_corpus_root,
                    f"DOC_{doc.id:06d}",
                    raw_full_text=va_res.raw_full_text,
                    view_a_text=clean_text,
                )
                if not doc.extracted_text_path:
                    doc.extracted_text_path = str(raw_p)
                doc.view_a_path = str(va_p)
                doc.view_a_word_count = effective_wc
                doc.view_a_sentence_count = va_res.sentence_count or max(1, len(re.findall(r"[.!?]+", clean_text)))
                doc.word_count = effective_wc
                doc.page_count = doc.page_count or va_res.page_count
                doc.extraction_quality_score = va_res.extraction_quality
                doc.detected_language = doc.detected_language or va_res.language
        except Exception as exc:
            doc.feature_extraction_error = f"PARSE_ERROR: {str(exc)[:300]}"
            return False, "parse_error"

    if len(clean_text.strip()) < 80:
        doc.feature_extraction_error = "INSUFFICIENT_EXTRACTABLE_TEXT_OR_IMAGE_SCAN"
        return False, "empty_text"

    try:
        feats = extract_linguistic_features(clean_text, use_spacy=use_spacy, spacy_char_cap=60000)
        feats["text_source"] = text_source
        feats["text_length_bucket"] = _text_length_bucket(int(feats.get("word_count") or 0))
        doc.stylometric_features = feats
        doc.feature_schema_version = FEATURE_SCHEMA_VERSION
        doc.features_extracted_at = datetime.now(timezone.utc)
        doc.feature_extraction_error = None
        if not doc.word_count:
            doc.word_count = int(feats.get("word_count") or 0)
        if not doc.char_count:
            doc.char_count = int(feats.get("char_count") or 0)
        return True, "extracted"
    except Exception as exc:
        doc.feature_extraction_error = f"FEATURE_ERROR: {str(exc)[:300]}"
        return False, "feature_error"


def run_bulk_document_feature_extraction(
    *,
    job_id: Optional[str] = None,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[List[int]] = None,
    included_only: bool = False,
    force_reextract: bool = False,
    use_spacy: bool = True,
    batch_size: int = 100,
    auto_chain: bool = True,
) -> Dict[str, Any]:
    """Self-healing, chunked background Celery feature extraction across matching downloaded
    documents. Processes safe batches (default 100 docs), commits durably, releases memory,
    and automatically chains the next batch until 100% of pending documents finish."""
    from backend.app.services.background_pipeline_service import (
        acquire_stage_lock,
        load_pipeline_config,
        mark_stage_desired,
        refresh_stage_lock,
        release_stage_lock,
    )

    jid = job_id or f"feat_{uuid.uuid4().hex[:12]}"
    lock_owner = f"{jid}:{uuid.uuid4().hex[:6]}"
    if not acquire_stage_lock("feature", lock_owner, ttl_seconds=600):
        existing = get_feature_job_progress()
        return existing or {"job_id": jid, "status": "running", "note": "Another feature extraction worker is already active."}

    _clear_feature_job_cancel(jid)
    t0 = time.monotonic()
    started_iso = datetime.now(timezone.utc).isoformat()
    settings = get_settings()
    should_chain_next = False
    should_trigger_ai = False
    final_state: Dict[str, Any] = {}

    try:
        with SessionLocal() as db:
            base_q = _query_downloaded_documents(
                db,
                repository_id=repository_id,
                campaign_id=campaign_id,
                document_ids=document_ids,
                included_only=included_only,
            )
            total_corpus = base_q.count()
            already_done = base_q.filter(DocumentFile.feature_schema_version == FEATURE_SCHEMA_VERSION).count()

            if force_reextract:
                target_q = base_q
            else:
                target_q = base_q.filter(
                    or_(
                        DocumentFile.feature_schema_version.is_(None),
                        DocumentFile.feature_schema_version != FEATURE_SCHEMA_VERSION,
                    ),
                    DocumentFile.feature_extraction_error.is_(None),
                )

            effective_batch = max(1, batch_size) if (auto_chain and not settings.celery_task_always_eager and not force_reextract) else max(total_corpus, 1)
            doc_ids = [
                row[0]
                for row in target_q.with_entities(DocumentFile.id).order_by(DocumentFile.id.asc()).limit(effective_batch).all()
            ]

            prev_state = get_feature_job_progress(jid) or {}
            prev_extracted = int(prev_state.get("extracted", 0)) if prev_state.get("job_id") == jid else 0
            prev_failed = int(prev_state.get("failed", 0)) if prev_state.get("job_id") == jid else 0
            base_processed = 0 if force_reextract else already_done

            state: Dict[str, Any] = {
                "job_id": jid,
                "status": "running",
                "total": total_corpus,
                "processed": base_processed,
                "extracted": prev_extracted,
                "skipped_cached": 0 if force_reextract else already_done,
                "failed": prev_failed,
                "current_file": "Initializing spaCy & View A background worker..." if doc_ids else "",
                "started_at": prev_state.get("started_at") or started_iso,
                "updated_at": started_iso,
                "completed_at": None,
                "elapsed_seconds": 0.0,
                "background_persistent": True,
                "scope": {
                    "repository_id": repository_id,
                    "campaign_id": campaign_id,
                    "included_only": included_only,
                    "force_reextract": force_reextract,
                },
            }
            _save_job_progress(jid, state, persist_db=True)

            was_cancelled = False
            for idx, did in enumerate(doc_ids, start=1):
                if _is_feature_job_cancelled(jid):
                    was_cancelled = True
                    break
                doc = db.get(DocumentFile, did)
                if not doc:
                    continue
                state["current_file"] = doc.original_filename or f"DOC_{did:06d}"
                refresh_stage_lock("feature", lock_owner, ttl_seconds=600)
                ok, code = extract_features_for_document(
                    db,
                    doc,
                    force_reextract=force_reextract,
                    use_spacy=use_spacy,
                )
                if ok and code == "cached":
                    state["skipped_cached"] += 1
                elif ok:
                    state["extracted"] += 1
                else:
                    state["failed"] += 1

                state["processed"] = min(total_corpus, base_processed + idx)
                state["elapsed_seconds"] = round(time.monotonic() - t0, 2)
                state["updated_at"] = datetime.now(timezone.utc).isoformat()

                if idx % 5 == 0 or idx == len(doc_ids):
                    db.commit()
                    _save_job_progress(jid, state, persist_db=(idx % 20 == 0 or idx == len(doc_ids)))
                    gc.collect()

            db.commit()

            # Check how many pending documents still remain in scope
            remaining_pending = (
                0
                if force_reextract
                else base_q.filter(
                    or_(
                        DocumentFile.feature_schema_version.is_(None),
                        DocumentFile.feature_schema_version != FEATURE_SCHEMA_VERSION,
                    ),
                    DocumentFile.feature_extraction_error.is_(None),
                ).count()
            )

            cfg = load_pipeline_config(db)
            if was_cancelled:
                state["status"] = "stopped"
                state["current_file"] = ""
                state["completed_at"] = datetime.now(timezone.utc).isoformat()
                mark_stage_desired("feature", desired_running=False, disable_auto=True)
            elif remaining_pending > 0 and auto_chain and not settings.celery_task_always_eager:
                state["status"] = "running"
                state["current_file"] = f"Continuing background extraction ({remaining_pending} remaining)..."
                should_chain_next = True
            else:
                state["status"] = "completed"
                state["processed"] = total_corpus
                state["current_file"] = ""
                state["completed_at"] = datetime.now(timezone.utc).isoformat()
                mark_stage_desired("feature", desired_running=False)
                if cfg.get("chain_ai_after_features", True) and cfg.get("auto_ai_scan", True):
                    should_trigger_ai = True

            state["elapsed_seconds"] = round(time.monotonic() - t0, 2)
            state["updated_at"] = datetime.now(timezone.utc).isoformat()
            _save_job_progress(jid, state, persist_db=True)
            final_state = dict(state)
    finally:
        release_stage_lock("feature", lock_owner)
        gc.collect()

    if should_chain_next:
        from workers.tasks import dispatch_document_feature_extraction

        dispatch_document_feature_extraction(
            job_id=jid,
            repository_id=repository_id,
            campaign_id=campaign_id,
            document_ids=document_ids,
            included_only=included_only,
            force_reextract=False,
            use_spacy=use_spacy,
        )
    elif should_trigger_ai and not settings.celery_task_always_eager:
        from backend.app.services.background_pipeline_service import run_background_pipeline_watchdog

        try:
            run_background_pipeline_watchdog(allow_dispatch=True)
        except Exception:
            pass

    return final_state


def _compute_detector_summary(det_scores: Optional[Dict[str, Any]], threshold_pct: float = 20.0) -> Dict[str, Any]:
    ds = det_scores if isinstance(det_scores, dict) else {}
    out: Dict[str, Any] = {}
    pcts: List[float] = []
    any_fp = False
    for spec in AI_DETECTOR_SPECS:
        pcol = spec["pct_col"]
        fcol = spec["flag_col"]
        pval = ds.get(pcol)
        fval = ds.get(fcol)
        if pval is not None and pval != "":
            try:
                fnum = round(float(pval), 2)
                out[pcol] = fnum
                pcts.append(fnum)
                if fnum >= threshold_pct:
                    any_fp = True
            except (TypeError, ValueError):
                out[pcol] = ""
        else:
            out[pcol] = ""

        if fval is not None and fval != "":
            out[fcol] = fval
            if str(fval).strip().lower() in {"1", "true", "yes", "ai", "flagged", "false_positive"}:
                any_fp = True
        else:
            out[fcol] = ""

    out["consensus_ai_pct"] = round(statistics.fmean(pcts), 2) if pcts else ""
    out["any_detector_false_positive"] = (1 if any_fp else 0) if pcts else ""
    out["detector_notes"] = ds.get("detector_notes", "") or ""
    return out


def _flatten_doc_internal_ai(
    doc: DocumentFile,
    *,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Delegate directly to ai_scanner_service.flatten_internal_ai_columns so EVERY single
    detector score, sub-feature, commercial-style replication pillar, per-model explanation,
    and all 25 per-document signed feature attributions are 100% populated in every CSV row."""
    from backend.app.services.ai_scanner_service import flatten_internal_ai_columns

    return flatten_internal_ai_columns(doc, corpus_baselines=corpus_baselines)


def build_document_feature_csv_row(
    db: Session,
    doc: DocumentFile,
    *,
    include_internal_ai: bool = True,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Assemble one complete flat row (Metadata + 140 Thesis Features + ALL AI Detectors,
    Individual Detector Features, 25 Signed Attributions + 5 External Commercial Columns)."""
    sub = doc.submission
    university, repo_name = _resolve_university(doc, sub, db)
    date_pub, yr_pub, date_src = _resolve_publication_date(sub)
    feats = doc.stylometric_features if isinstance(doc.stylometric_features, dict) else None
    flat_feats = flatten_stylometric_and_ai_columns(feats)
    det_cols = _compute_detector_summary(doc.detector_scores_json)
    int_ai_cols = _flatten_doc_internal_ai(doc, corpus_baselines=corpus_baselines) if include_internal_ai else {}

    wc = int((feats or {}).get("word_count") or doc.view_a_word_count or doc.word_count or 0)
    file_name = Path(doc.local_path).name if doc.local_path else (doc.original_filename or f"DOC_{doc.id:06d}.pdf")

    meta = {
        "doc_id": f"DOC_{doc.id:06d}",
        "file_name": file_name,
        "document_title": (sub.title if sub else "") or "",
        "university": university,
        "repository_name": repo_name,
        "date_published": date_pub,
        "year_published": yr_pub if yr_pub is not None else "",
        "date_source": date_src,
        "discipline": (sub.discipline_stratum or sub.academic_discipline or "Unassigned") if sub else "Unassigned",
        "doc_type": (sub.doc_type_normalized or sub.document_type or "") if sub else "",
        "author_id": (sub.author_pseudonym_id or "") if sub else "",
        "language": doc.detected_language or (sub.language if sub else "") or "",
        "eligibility_status": doc.eligibility_status or "UNSCREENED",
        "provenance_status": (sub.provenance_status or "") if sub else "",
        "extraction_quality": round(float(doc.extraction_quality_score), 4) if doc.extraction_quality_score is not None else "",
        "page_count": doc.page_count if doc.page_count is not None else "",
        "file_size_bytes": doc.file_size_bytes if doc.file_size_bytes is not None else "",
        "text_source": (feats or {}).get("text_source", ""),
        "text_length_bucket": (feats or {}).get("text_length_bucket", _text_length_bucket(wc) if wc else ""),
        "source_url": (sub.submission_url if sub else "") or doc.download_url or "",
        "sha256_checksum": doc.sha256_checksum or "",
    }
    return {**meta, **flat_feats, **int_ai_cols, **det_cols}


def iter_thesis_features_csv(
    db: Session,
    *,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[List[int]] = None,
    included_only: bool = False,
    extracted_only: bool = False,
    include_internal_ai: bool = True,
    min_internal_ai_pct: Optional[float] = None,
) -> Iterable[bytes]:
    """Stream UTF-8-BOM CSV (Excel, Pandas, R, SPSS compatible) of all matching downloaded
    documents with file_name, university, date_published, 140 thesis features, optional
    Internal Neural AI Scanner columns, and the 5 external AI detector columns."""
    q = _query_downloaded_documents(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        document_ids=document_ids,
        included_only=included_only,
        extracted_only=extracted_only,
        min_internal_ai_pct=min_internal_ai_pct,
    )
    if min_internal_ai_pct is not None:
        q = q.order_by(DocumentFile.internal_ai_score_pct.desc().nullslast(), DocumentFile.id.asc())
    else:
        q = q.order_by(DocumentFile.id.asc())

    fieldnames = (
        THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS
        if include_internal_ai
        else THESIS_DOCUMENT_FEATURES_CSV_COLUMNS
    )

    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=fieldnames,
        extrasaction="ignore",
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writeheader()
    yield ("\ufeff" + buf.getvalue()).encode("utf-8")

    # Precompute corpus feature baselines ONCE for the entire streaming CSV so all 25
    # per-document signed attributions & qualitative levels are corpus-calibrated and ultra-fast!
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None
    if include_internal_ai:
        from backend.app.services.ai_scanner_service import _get_corpus_feature_baselines

        corpus_baselines = _get_corpus_feature_baselines(db)

    for doc in q.yield_per(100):
        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=fieldnames,
            extrasaction="ignore",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writerow(
            build_document_feature_csv_row(
                db,
                doc,
                include_internal_ai=include_internal_ai,
                corpus_baselines=corpus_baselines,
            )
        )
        yield buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------------------
# 2. Import Filled AI Detector Prediction CSV (Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks)
# ---------------------------------------------------------------------------

_DETECTOR_COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "drillbit_ai_pct": ("drillbit_ai_pct", "drillbit", "drillbit_pct", "drillbit_score", "drillbit_ai"),
    "drillbit_flag": ("drillbit_flag", "drillbit_label", "drillbit_predicted"),
    "turnitin_ai_pct": ("turnitin_ai_pct", "turnitin", "turnitin_pct", "turnitin_score", "turnitin_ai"),
    "turnitin_flag": ("turnitin_flag", "turnitin_label", "turnitin_predicted"),
    "gptzero_ai_pct": ("gptzero_ai_pct", "gptzero", "chatgpt_zero", "chatgptzero", "gptzero_ai_prob", "gptzero_pct", "chatgpt_zero_ai_pct"),
    "gptzero_flag": ("gptzero_flag", "gptzero_label", "chatgpt_zero_flag"),
    "quillbot_ai_pct": ("quillbot_ai_pct", "quillbot", "quillbot_pct", "quillbot_score", "quillbot_ai"),
    "quillbot_flag": ("quillbot_flag", "quillbot_label", "quillbot_predicted"),
    "copyleaks_ai_pct": ("copyleaks_ai_pct", "copyleaks", "copyleaks_ai_prob", "copyleaks_pct", "copyleaks_score", "other_detector_ai_pct"),
    "copyleaks_flag": ("copyleaks_flag", "copyleaks_label", "other_detector_flag"),
    "detector_notes": ("detector_notes", "notes"),
}


def _parse_pct(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip().replace("%", "").strip()
    if not s or s.lower() in {"na", "n/a", "none", "null", "-"}:
        return None
    try:
        num = float(s)
        # Auto-scale [0, 1] probabilities if someone pasted 0.85 instead of 85
        if 0.0 < num <= 1.0 and "." in s and not s.startswith("1.00") and len(s) >= 3:
            # Keep 0..1 as-is only if <=1? Actually percentages like 0.5% are rare; only scale if explicitly <= 1.0?
            # Safer: keep exact number entered so 1% stays 1.0 and 85 stays 85.0!
            pass
        return round(max(0.0, min(100.0, num)), 2)
    except ValueError:
        return None


def import_detector_predictions_csv(db: Session, csv_bytes: bytes, *, threshold_pct: float = 20.0) -> Dict[str, Any]:
    """Import researcher-supplied AI detector prediction percentages (Drillbit, Turnitin,
    GPTZero/ChatGPT Zero, QuillBot, Copyleaks) back into DocumentFile.detector_scores_json."""
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return {"rows_read": 0, "matched_updated": 0, "unmatched_rows": 0}

    # Build lowercase normalized header map
    norm_headers = {re.sub(r"[^a-z0-9]+", "_", h.strip().lower()).strip("_"): h for h in reader.fieldnames if h}

    def _pick(row: Dict[str, Any], aliases: Sequence[str]) -> Optional[str]:
        for alias in aliases:
            orig_h = norm_headers.get(alias)
            if orig_h and row.get(orig_h) is not None and str(row.get(orig_h)).strip() != "":
                return str(row.get(orig_h)).strip()
        return None

    # Pre-index DocumentFiles by filename for fast fallback matching
    all_docs = db.query(DocumentFile).filter(DocumentFile.download_status == "completed").all()
    by_id: Dict[int, DocumentFile] = {d.id: d for d in all_docs}
    by_filename: Dict[str, DocumentFile] = {}
    for d in all_docs:
        if d.local_path:
            by_filename[Path(d.local_path).name.lower()] = d
        if d.original_filename:
            by_filename.setdefault(d.original_filename.lower(), d)

    rows_read = 0
    matched = 0
    unmatched = 0

    for row in reader:
        rows_read += 1
        doc: Optional[DocumentFile] = None

        raw_doc_id = _pick(row, ("doc_id", "document_id", "document_file_id", "id"))
        if raw_doc_id:
            m_num = re.search(r"(\d+)$", raw_doc_id)
            if m_num:
                doc = by_id.get(int(m_num.group(1)))
        if not doc:
            raw_fname = _pick(row, ("file_name", "filename", "original_filename"))
            if raw_fname:
                doc = by_filename.get(Path(raw_fname).name.lower())

        if not doc:
            unmatched += 1
            continue

        scores = dict(doc.detector_scores_json or {})
        updated_any = False
        for canonical_col, aliases in _DETECTOR_COLUMN_ALIASES.items():
            raw_val = _pick(row, aliases)
            if raw_val is None:
                continue
            if canonical_col.endswith("_pct"):
                parsed = _parse_pct(raw_val)
                if parsed is not None:
                    scores[canonical_col] = parsed
                    # Auto-fill binary flag when user supplied percentage without explicit flag
                    flag_col = canonical_col.replace("_pct", "_flag")
                    if flag_col not in scores or scores.get(flag_col) in (None, ""):
                        scores[flag_col] = "AI" if parsed >= threshold_pct else "Human"
                    updated_any = True
            else:
                scores[canonical_col] = raw_val
                updated_any = True

        if updated_any:
            doc.detector_scores_json = scores
            matched += 1

    db.commit()
    return {
        "rows_read": rows_read,
        "matched_updated": matched,
        "unmatched_rows": unmatched,
        "threshold_pct": threshold_pct,
    }


# ---------------------------------------------------------------------------
# 3. Corpus Descriptive Report & Per-Detector False-Positive Analysis
# ---------------------------------------------------------------------------

def build_thesis_feature_report(
    db: Session,
    *,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    fp_threshold_pct: float = 20.0,
) -> Dict[str, Any]:
    """Compute Chapter 4 descriptive statistics across all 10 stylometric dimensions,
    per-detector False-Positive Rates (Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks),
    and ranked |Cohen's d| feature drivers comparing False Positives vs True Negatives."""
    q = _query_downloaded_documents(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
    )
    docs = q.all()
    total_downloaded = len(docs)
    extracted_docs = [d for d in docs if isinstance(d.stylometric_features, dict)]
    v4_docs = [d for d in extracted_docs if is_current_feature_schema(d.stylometric_features)]
    failed_docs = [d for d in docs if d.feature_extraction_error and not d.stylometric_features]

    flat_rows: List[Dict[str, Any]] = []
    internal_ai_scores: List[float] = []
    internal_high_cnt = 0
    internal_mod_cnt = 0
    internal_low_cnt = 0
    for d in extracted_docs:
        flat = flatten_stylometric_and_ai_columns(d.stylometric_features)
        det = _compute_detector_summary(d.detector_scores_json, threshold_pct=fp_threshold_pct)
        row = {**flat, **det}
        if det["any_detector_false_positive"] in (0, 1):
            row["is_false_positive"] = bool(det["any_detector_false_positive"])
        if d.internal_ai_score_pct is not None:
            sc = float(d.internal_ai_score_pct)
            internal_ai_scores.append(sc)
            row["internal_is_false_positive"] = sc >= 50.0
            if sc >= 50.0:
                internal_high_cnt += 1
            elif sc >= 20.0:
                internal_mod_cnt += 1
            else:
                internal_low_cnt += 1
        flat_rows.append(row)

    # Dimension-level descriptive statistics (N, mean, sd, median, min, max)
    dim_summaries: List[Dict[str, Any]] = []
    for dim in FEATURE_DIMENSIONS:
        feat_stats: List[Dict[str, Any]] = []
        for col in dim["columns"]:
            if col in NON_NUMERIC_FEATURE_COLUMNS:
                continue
            vals = [
                float(r[col])
                for r in flat_rows
                if isinstance(r.get(col), (int, float)) and not isinstance(r.get(col), bool) and math.isfinite(r[col])
            ]
            if not vals:
                continue
            vals.sort()
            feat_stats.append(
                {
                    "feature": col,
                    "n": len(vals),
                    "mean": round(statistics.fmean(vals), 4),
                    "sd": round(statistics.stdev(vals), 4) if len(vals) >= 2 else 0.0,
                    "median": round(statistics.median(vals), 4),
                    "min": round(vals[0], 4),
                    "max": round(vals[-1], 4),
                }
            )
        dim_summaries.append(
            {
                "id": dim["id"],
                "label": dim["label"],
                "hypothesis": dim["hypothesis"],
                "feature_count": len(dim["columns"]),
                "features": feat_stats,
            }
        )

    # Per-detector False-Positive Rates (FPR) across the 5 detectors
    detector_summary: List[Dict[str, Any]] = []
    docs_with_any_detector = 0
    for r in flat_rows:
        if r.get("consensus_ai_pct") != "":
            docs_with_any_detector += 1

    for spec in AI_DETECTOR_SPECS:
        pcol = spec["pct_col"]
        scores_list = [float(r[pcol]) for r in flat_rows if isinstance(r.get(pcol), (int, float))]
        fp_cnt = sum(1 for v in scores_list if v >= fp_threshold_pct)
        detector_summary.append(
            {
                "key": spec["key"],
                "label": spec["label"],
                "pct_column": pcol,
                "scored_count": len(scores_list),
                "false_positive_count": fp_cnt,
                "false_positive_rate_pct": round((fp_cnt / len(scores_list)) * 100.0, 2) if scores_list else None,
                "mean_ai_pct": round(statistics.fmean(scores_list), 2) if scores_list else None,
                "median_ai_pct": round(statistics.median(scores_list), 2) if scores_list else None,
            }
        )

    # Ranked Cohen's d feature comparison (External Detectors & Internal AI Scanner False Positives vs Human-OK)
    fp_drivers = compute_false_positive_feature_comparison(flat_rows, group_key="is_false_positive")
    internal_fp_drivers = compute_false_positive_feature_comparison(flat_rows, group_key="internal_is_false_positive")

    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "total_feature_columns": len(STYLOMETRIC_AI_CSV_COLUMNS),
        "total_csv_columns": len(THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS),
        "total_downloaded_documents": total_downloaded,
        "extracted_documents": len(extracted_docs),
        "current_v4_documents": len(v4_docs),
        "pending_extraction": max(0, total_downloaded - len(v4_docs)),
        "failed_extraction": len(failed_docs),
        "documents_with_detector_scores": docs_with_any_detector,
        "internal_ai_summary": {
            "scanned_count": len(internal_ai_scores),
            "pending_scan_count": max(0, total_downloaded - len(internal_ai_scores)),
            "high_fp_count_50": internal_high_cnt,
            "moderate_fp_count_20_49": internal_mod_cnt,
            "low_human_count": internal_low_cnt,
            "flagged_20_plus_count": internal_high_cnt + internal_mod_cnt,
            "high_fp_rate_pct": round((internal_high_cnt / len(internal_ai_scores)) * 100.0, 2) if internal_ai_scores else None,
            "mean_ai_pct": round(statistics.fmean(internal_ai_scores), 2) if internal_ai_scores else None,
            "median_ai_pct": round(statistics.median(internal_ai_scores), 2) if internal_ai_scores else None,
        },
        "fp_threshold_pct": fp_threshold_pct,
        "dimensions": dim_summaries,
        "detectors": detector_summary,
        "top_false_positive_drivers": fp_drivers[:30],
        "internal_ai_false_positive_drivers": internal_fp_drivers[:30],
    }


def generate_feature_codebook_csv() -> bytes:
    """Generate a publication-ready Chapter 3 Operationalization Codebook CSV documenting
    every column in the thesis features + AI detectors dataset."""
    buf = io.StringIO()
    cols = ["column_name", "section", "dimension", "thesis_hypothesis_or_purpose"]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()

    meta_desc = {
        "doc_id": "Unique repository document identifier (DOC_XXXXXX)",
        "file_name": "Downloaded file name on disk for exact cross-matching with detector uploads",
        "document_title": "Academic thesis/dissertation/project title",
        "university": "Canonical Kenyan university name",
        "repository_name": "Institutional repository name",
        "date_published": "Normalized publication date (strictly pre-AI historical provenance)",
        "year_published": "Verified 4-digit publication year",
        "date_source": "Origin of publication date metadata (e.g., dc.date.issued / dual-date verified)",
        "discipline": "4-stratum academic discipline confounder",
        "doc_type": "3-level degree type confounder (Undergraduate / Master's / Doctoral)",
        "author_id": "Kenya DPA 2019 salted SHA-256 author pseudonym (grouping key for CV)",
        "language": "Detected ISO language code (en)",
        "eligibility_status": "Screening admission status (INCLUDED / EXCLUDED / UNSCREENED)",
        "provenance_status": "Dual-date historical provenance verification status",
        "extraction_quality": "Alphabetic/dictionary cleanliness score [0, 1]",
        "page_count": "Original PDF page count",
        "file_size_bytes": "Original downloaded file size in bytes",
        "text_source": "Clean body text source used for feature extraction (non-destructive View A)",
        "text_length_bucket": "Document length stratum (<1k, 1k-3k, 3k-6k, 6k-10k, >10k words)",
        "source_url": "Repository handle/submission provenance URL",
        "sha256_checksum": "Cryptographic SHA-256 checksum of original file",
    }
    for c in THESIS_METADATA_COLUMNS:
        w.writerow({"column_name": c, "section": "Metadata & Provenance", "dimension": "Document Metadata", "thesis_hypothesis_or_purpose": meta_desc.get(c, "")})

    for dim in FEATURE_DIMENSIONS:
        for col in dim["columns"]:
            w.writerow({
                "column_name": col,
                "section": "Extracted Thesis Feature (v4.0)",
                "dimension": dim["label"],
                "thesis_hypothesis_or_purpose": dim["hypothesis"],
            })

    det_desc = {
        "drillbit_ai_pct": "Drillbit AI prediction percentage (0–100%) — enter observed detector output",
        "drillbit_flag": "Drillbit binary classification flag (Human / AI)",
        "turnitin_ai_pct": "Turnitin AI Writing Indicator percentage (0–100%) — enter observed detector output",
        "turnitin_flag": "Turnitin binary classification flag (Human / AI)",
        "gptzero_ai_pct": "GPTZero (ChatGPT Zero) AI probability percentage (0–100%) — enter observed detector output",
        "gptzero_flag": "GPTZero binary classification flag (Human / AI)",
        "quillbot_ai_pct": "QuillBot AI Detector prediction percentage (0–100%) — enter observed detector output",
        "quillbot_flag": "QuillBot binary classification flag (Human / AI)",
        "copyleaks_ai_pct": "Copyleaks AI Detector prediction percentage (0–100%) — 5th commercial detector",
        "copyleaks_flag": "Copyleaks binary classification flag (Human / AI)",
        "consensus_ai_pct": "Mean AI prediction percentage across all scored detectors",
        "any_detector_false_positive": "1 if any detector falsely flagged this pre-AI human thesis above threshold, else 0",
        "detector_notes": "Optional researcher notes (detector version, date tested, edge cases)",
    }
    for c in THESIS_AI_DETECTOR_COLUMNS:
        w.writerow({"column_name": c, "section": "AI Detector Outcome", "dimension": "External AI Detectors", "thesis_hypothesis_or_purpose": det_desc.get(c, "")})

    return ("\ufeff" + buf.getvalue()).encode("utf-8")
