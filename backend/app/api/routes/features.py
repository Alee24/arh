from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import jwt
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DatasetMembership,
    DateMetadata,
    DetectorResult,
    DocumentFile,
    DocumentSection,
    DownloadAttempt,
    ExcerptRevision,
    ExtractedExcerpt,
    Institution,
    ProvenanceAudit,
    Repository,
    User,
)
from backend.app.services.ai_scanner_service import (
    AI_SCANNER_VERSION,
    INTERNAL_AI_CSV_COLUMNS,
    enrich_scan_with_live_explainability,
    get_ai_scan_job_progress,
    list_saved_scan_snapshots,
    request_cancel_ai_scan,
    save_scan_snapshot_csv,
    scan_document_internal_ai,
)
from backend.app.services.background_pipeline_service import (
    get_background_runner_status,
    mark_stage_desired,
    run_background_pipeline_watchdog,
    save_pipeline_config,
)
from backend.app.services.document_feature_service import (
    AI_DETECTOR_SPECS,
    THESIS_AI_DETECTOR_COLUMNS,
    THESIS_DOCUMENT_FEATURES_CSV_COLUMNS,
    THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS,
    THESIS_METADATA_COLUMNS,
    _compute_detector_summary,
    _query_downloaded_documents,
    _resolve_publication_date,
    _resolve_university,
    build_thesis_feature_report,
    extract_features_for_document,
    generate_feature_codebook_csv,
    get_feature_job_progress,
    import_detector_predictions_csv,
    iter_thesis_features_csv,
    request_cancel_feature_extraction,
)
from backend.app.services.streaming_zip import StreamingZip64Builder, store_download_ticket
from backend.app.services.stylometrics_service import (
    FEATURE_DIMENSIONS,
    FEATURE_SCHEMA_VERSION,
    STYLOMETRIC_AI_CSV_COLUMNS,
    flatten_stylometric_and_ai_columns,
    is_current_feature_schema,
)
from backend.app.services.thesis_guardrails import (
    classify_discipline_stratum,
    classify_doc_type,
    get_or_create_author_pseudonym,
    resolve_canonical_institution,
)
from workers.tasks import dispatch_document_feature_extraction, dispatch_internal_ai_scan

router = APIRouter(prefix="/api/features", tags=["thesis-features"])


class ExtractFeaturesRequest(BaseModel):
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    document_ids: Optional[List[int]] = None
    included_only: bool = False
    force_reextract: bool = False
    use_spacy: bool = True


class BackgroundRunnerUpdateRequest(BaseModel):
    auto_feature_extraction: Optional[bool] = None
    auto_ai_scan: Optional[bool] = None
    chain_ai_after_features: Optional[bool] = None
    kick_now: bool = True


class AiScanRequest(BaseModel):
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    document_ids: Optional[List[int]] = None
    included_only: bool = False
    force_rescan: bool = False
    use_neural: bool = True


class BulkDeleteDocumentsRequest(BaseModel):
    document_ids: Optional[List[int]] = None
    delete_all_matching: bool = False
    delete_disk_files: bool = True
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    included_only: bool = False
    extracted_only: bool = False
    min_internal_ai_pct: Optional[float] = None
    search: Optional[str] = None
    min_size_kb: Optional[float] = None
    max_size_kb: Optional[float] = None
    min_words: Optional[int] = None
    max_words: Optional[int] = None
    min_year: Optional[int] = None
    max_year: Optional[int] = None
    missing_or_post_cutoff_date: bool = False
    non_academic_only: bool = False
    university: Optional[str] = None


class UpdateDocumentMetadataRequest(BaseModel):
    document_title: Optional[str] = None
    original_filename: Optional[str] = None
    university: Optional[str] = None
    date_published: Optional[str] = None
    discipline: Optional[str] = None
    doc_type: Optional[str] = None
    eligibility_status: Optional[str] = None


class UpdateDetectorScoresRequest(BaseModel):
    drillbit_ai_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    drillbit_flag: Optional[str] = None
    turnitin_ai_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    turnitin_flag: Optional[str] = None
    gptzero_ai_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    gptzero_flag: Optional[str] = None
    quillbot_ai_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    quillbot_flag: Optional[str] = None
    copyleaks_ai_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    copyleaks_flag: Optional[str] = None
    detector_notes: Optional[str] = None


class ExportCsvLinkRequest(BaseModel):
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    included_only: bool = False
    extracted_only: bool = False
    include_internal_ai: bool = True
    min_internal_ai_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)


class HighAiPdfsTicketRequest(BaseModel):
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    included_only: bool = False
    min_internal_ai_pct: float = Field(default=50.0, ge=0.0, le=100.0)


def _create_features_dl_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "scope": "thesis_features_csv_download",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def _authorize_features_dl(request: Request, dl_token: Optional[str], db: Session) -> User:
    token_str = dl_token.strip() if dl_token else None
    is_dl = bool(dl_token)
    if not token_str:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token_str = auth[7:].strip()
    if not token_str:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    try:
        payload = decode_access_token(token_str)
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    if is_dl and payload.get("scope") != "thesis_features_csv_download":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid download token scope.")
    user = db.get(User, int(payload.get("sub", 0)))
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user.")
    return user


def _slug(val: Optional[str], fallback: str, max_len: int = 50) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", (val or "").strip()).strip("_")
    return s[:max_len] or fallback


@router.get("/schema")
def get_feature_schema(_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "ai_scanner_version": AI_SCANNER_VERSION,
        "metadata_columns": THESIS_METADATA_COLUMNS,
        "feature_columns": STYLOMETRIC_AI_CSV_COLUMNS,
        "internal_ai_columns": INTERNAL_AI_CSV_COLUMNS,
        "detector_columns": THESIS_AI_DETECTOR_COLUMNS,
        "detectors": AI_DETECTOR_SPECS,
        "dimensions": FEATURE_DIMENSIONS,
        "total_csv_columns": len(THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS),
    }


@router.get("/documents")
def list_document_features(
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    extracted_only: bool = False,
    min_internal_ai_pct: Optional[float] = Query(default=None, ge=0.0, le=100.0),
    min_size_kb: Optional[float] = Query(default=None, ge=0.0),
    max_size_kb: Optional[float] = Query(default=None, ge=0.0),
    min_words: Optional[int] = Query(default=None, ge=0),
    max_words: Optional[int] = Query(default=None, ge=0),
    min_year: Optional[int] = Query(default=None, ge=1900, le=2030),
    max_year: Optional[int] = Query(default=None, ge=1900, le=2030),
    missing_or_post_cutoff_date: bool = False,
    non_academic_only: bool = False,
    university: Optional[str] = None,
    sort_by: str = Query(default="recent"),  # recent | ai_score | ai_score_desc | ai_score_asc | file_size | word_count | date_published | university | file_name
    sort_dir: str = Query(default="desc"),  # asc | desc
    search: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    q = _query_downloaded_documents(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
        extracted_only=extracted_only,
        min_internal_ai_pct=min_internal_ai_pct,
        search=search,
        min_size_kb=min_size_kb,
        max_size_kb=max_size_kb,
        min_words=min_words,
        max_words=max_words,
        min_year=min_year,
        max_year=max_year,
        missing_or_post_cutoff_date=missing_or_post_cutoff_date,
        non_academic_only=non_academic_only,
        university=university,
    )
    total = q.count()

    is_asc = (sort_dir or "desc").lower() == "asc"
    wc_expr = func.coalesce(DocumentFile.view_a_word_count, DocumentFile.word_count, 0)
    yr_expr = func.coalesce(
        AcademicSubmission.year_verified,
        AcademicSubmission.repo_year,
        AcademicSubmission.internal_pdf_year,
    )
    if sort_by == "ai_score_desc" or (sort_by == "ai_score" and not is_asc):
        q_ord = q.order_by(DocumentFile.internal_ai_score_pct.desc().nullslast(), DocumentFile.id.desc())
    elif sort_by == "ai_score_asc" or (sort_by == "ai_score" and is_asc):
        q_ord = q.order_by(DocumentFile.internal_ai_score_pct.asc().nullslast(), DocumentFile.id.desc())
    elif sort_by == "file_size":
        col = func.coalesce(DocumentFile.file_size_bytes, 0)
        q_ord = q.order_by(col.asc() if is_asc else col.desc(), DocumentFile.id.desc())
    elif sort_by == "word_count":
        q_ord = q.order_by(wc_expr.asc() if is_asc else wc_expr.desc(), DocumentFile.id.desc())
    elif sort_by == "date_published":
        q_ord = q.order_by(
            (yr_expr.asc().nullslast() if is_asc else yr_expr.desc().nullslast()),
            DocumentFile.id.desc(),
        )
    elif sort_by == "university":
        u_col = func.coalesce(Repository.institution_canonical, Repository.name, "")
        q_ord = q.order_by(u_col.asc() if is_asc else u_col.desc(), DocumentFile.id.desc())
    elif sort_by == "file_name":
        f_col = func.coalesce(DocumentFile.original_filename, AcademicSubmission.title, "")
        q_ord = q.order_by(f_col.asc() if is_asc else f_col.desc(), DocumentFile.id.desc())
    else:
        q_ord = q.order_by(
            DocumentFile.internal_ai_scanned_at.desc().nullslast(),
            DocumentFile.features_extracted_at.desc().nullslast(),
            DocumentFile.id.desc(),
        )
    items_db = q_ord.offset((page - 1) * page_size).limit(page_size).all()

    from backend.app.services.ai_scanner_service import (
        _get_corpus_feature_baselines,
        enrich_scan_with_live_explainability,
    )

    corpus_baselines = _get_corpus_feature_baselines(db)

    items: List[Dict[str, Any]] = []
    for doc in items_db:
        sub = doc.submission
        university, repo_name = _resolve_university(doc, sub, db)
        date_pub, yr_pub, _date_src = _resolve_publication_date(sub)
        feats = doc.stylometric_features if isinstance(doc.stylometric_features, dict) else None
        flat = flatten_stylometric_and_ai_columns(feats)
        det = _compute_detector_summary(doc.detector_scores_json)
        raw_scan = doc.internal_ai_scan_json if isinstance(doc.internal_ai_scan_json, dict) else None
        scan = (
            enrich_scan_with_live_explainability(db, doc, raw_scan, corpus_baselines=corpus_baselines)
            if raw_scan
            else None
        )
        fname = Path(doc.local_path).name if doc.local_path else (doc.original_filename or f"DOC_{doc.id:06d}.pdf")
        top_up = (scan.get("top_ai_pushing") or [])[:2] if scan else []
        top_dn = (scan.get("top_human_pulling") or [])[:1] if scan else []
        items.append(
            {
                "document_file_id": doc.id,
                "doc_id": f"DOC_{doc.id:06d}",
                "file_name": fname,
                "file_size_bytes": int(doc.file_size_bytes or 0),
                "word_count": int(
                    doc.view_a_word_count
                    or doc.word_count
                    or (flat.get("stylo_word_count") if isinstance(flat.get("stylo_word_count"), (int, float)) else 0)
                    or 0
                ),
                "page_count": doc.page_count,
                "document_title": (sub.title if sub else "") or "",
                "university": university,
                "repository_name": repo_name,
                "date_published": date_pub,
                "year_published": yr_pub,
                "discipline": (sub.discipline_stratum or sub.academic_discipline or "Unassigned") if sub else "Unassigned",
                "doc_type": (sub.doc_type_normalized or sub.document_type or "") if sub else "",
                "eligibility_status": doc.eligibility_status or "UNSCREENED",
                "feature_schema_version": doc.feature_schema_version,
                "has_current_features": is_current_feature_schema(feats),
                "features_extracted_at": doc.features_extracted_at.isoformat() if doc.features_extracted_at else None,
                "feature_extraction_error": doc.feature_extraction_error,
                "internal_ai_score_pct": doc.internal_ai_score_pct,
                "internal_ai_band": doc.internal_ai_band,
                "internal_ai_scanned_at": doc.internal_ai_scanned_at.isoformat() if doc.internal_ai_scanned_at else None,
                "internal_ai_summary": {
                    "roberta_ai_pct": scan.get("roberta_ai_pct") if scan else None,
                    "roberta_openai_pct": scan.get("roberta_openai_pct") if scan else None,
                    "roberta_academic_pct": scan.get("roberta_academic_pct") if scan else None,
                    "fast_detectgpt_ai_pct": scan.get("fast_detectgpt_ai_pct") if scan else None,
                    "binoculars_ai_pct": scan.get("binoculars_ai_pct") if scan else None,
                    "detect_lrr_ai_pct": scan.get("detect_lrr_ai_pct") if scan else None,
                    "stylometric_ai_pct": scan.get("stylometric_ai_pct") if scan else None,
                    "neural_perplexity": scan.get("neural_perplexity") if scan else None,
                    "perplexity_burstiness_cv": scan.get("perplexity_burstiness_cv") if scan else None,
                    "fast_detectgpt_curvature": scan.get("fast_detectgpt_curvature") if scan else None,
                    "binoculars_ratio": scan.get("binoculars_ratio") if scan else None,
                    "detect_lrr_score": scan.get("detect_lrr_score") if scan else None,
                    "gltr_top10_pct": scan.get("gltr_top10_pct") if scan else None,
                    "turnitin_style_coverage_pct": scan.get("turnitin_style_coverage_pct") if scan else None,
                    "turnitin_style_flag": scan.get("turnitin_style_flag") if scan else None,
                    "turnitin_style_status": scan.get("turnitin_style_status") if scan else None,
                    "drillbit_style_ai_pct": scan.get("drillbit_style_ai_pct") if scan else None,
                    "gptzero_style_ai_pct": scan.get("gptzero_style_ai_pct") if scan else None,
                    "gptzero_style_class": scan.get("gptzero_style_class") if scan else None,
                    "quillbot_style_ai_pct": scan.get("quillbot_style_ai_pct") if scan else None,
                    "desklib_deberta_ai_pct": scan.get("desklib_deberta_ai_pct") if scan else None,
                    "top_ai_causes": [
                        {"label": c["label"], "value": c["formatted_value"], "level": c["level"]}
                        for c in top_up
                    ],
                    "top_human_anchors": [
                        {"label": c["label"], "value": c["formatted_value"], "level": c["level"]}
                        for c in top_dn
                    ],
                    "scanner_engine": scan.get("scanner_engine") if scan else None,
                },
                "is_ai_reference": bool(doc.is_ai_reference),
                "summary_features": {
                    "word_count": flat.get("stylo_word_count"),
                    "sentence_count": flat.get("stylo_sentence_count"),
                    "avg_sentence_length": flat.get("stylo_avg_sentence_length"),
                    "burstiness_cv": flat.get("ling_burstiness_cv"),
                    "burstiness_fano": flat.get("ling_burstiness_fano_factor"),
                    "burstiness_index": flat.get("ling_burstiness_index"),
                    "mtld": flat.get("stylo_mtld"),
                    "mattr": flat.get("stylo_mattr"),
                    "heylighen_formality_f": flat.get("stylo_heylighen_formality_f"),
                    "flesch_kincaid_grade": flat.get("ling_flesch_kincaid_grade"),
                    "passive_voice_ratio": flat.get("ling_passive_voice_ratio"),
                    "local_perplexity_proxy": flat.get("ai_local_perplexity_proxy"),
                    "ai_predictability_pct": flat.get("ai_predictability_pct"),
                    "ke_british_spelling_per_1k": flat.get("ke_british_spelling_per_1k"),
                    "ke_formulaic_thesis_phrases_per_1k": flat.get("ke_formulaic_thesis_phrases_per_1k"),
                },
                "detector_scores": det,
            }
        )

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max((total + page_size - 1) // page_size, 1),
        "items": items,
    }


@router.post("/documents/bulk-delete")
def bulk_delete_documents(
    payload: BulkDeleteDocumentsRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Permanently delete selected documents (or ALL documents matching active cleaning filters
    such as <100 KB, <500 words, fee structures/tenders, or post-2020/undated) from the database
    and disk so low-quality/junk records never contaminate AI scanning or thesis analytics."""
    if payload.delete_all_matching:
        q = _query_downloaded_documents(
            db,
            repository_id=payload.repository_id,
            campaign_id=payload.campaign_id,
            included_only=payload.included_only,
            extracted_only=payload.extracted_only,
            min_internal_ai_pct=payload.min_internal_ai_pct,
            search=payload.search,
            min_size_kb=payload.min_size_kb,
            max_size_kb=payload.max_size_kb,
            min_words=payload.min_words,
            max_words=payload.max_words,
            min_year=payload.min_year,
            max_year=payload.max_year,
            missing_or_post_cutoff_date=payload.missing_or_post_cutoff_date,
            non_academic_only=payload.non_academic_only,
            university=payload.university,
        )
        target_docs = q.all()
    else:
        ids = [int(x) for x in (payload.document_ids or []) if x]
        if not ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide document_ids or set delete_all_matching=true.",
            )
        target_docs = db.query(DocumentFile).filter(DocumentFile.id.in_(ids)).all()

    if not target_docs:
        return {"deleted_documents": 0, "deleted_submissions": 0, "deleted_disk_files": 0, "freed_bytes": 0}

    settings = get_settings()
    data_root = settings.data_dir.resolve()
    doc_ids = [d.id for d in target_docs]
    sub_ids = sorted({d.submission_id for d in target_docs if d.submission_id})

    # Collect local paths to unlink safely after DB commit
    paths_to_unlink: List[Path] = []
    if payload.delete_disk_files:
        for d in target_docs:
            for raw_p in (d.local_path, d.view_a_path, d.extracted_text_path):
                if not raw_p:
                    continue
                try:
                    p = Path(raw_p).resolve()
                    p.relative_to(data_root)
                    if p.is_file():
                        paths_to_unlink.append(p)
                except Exception:
                    continue

    # Delete dependent rows in strict FK order so SQLite & PostgreSQL never fail
    excerpt_ids = [
        row[0]
        for row in db.query(ExtractedExcerpt.id)
        .filter(ExtractedExcerpt.document_file_id.in_(doc_ids))
        .all()
    ]
    if excerpt_ids:
        db.query(DetectorResult).filter(DetectorResult.excerpt_id.in_(excerpt_ids)).delete(synchronize_session=False)
        db.query(ExcerptRevision).filter(ExcerptRevision.excerpt_id.in_(excerpt_ids)).delete(synchronize_session=False)
        db.query(DatasetMembership).filter(DatasetMembership.excerpt_id.in_(excerpt_ids)).delete(synchronize_session=False)
        db.query(ExtractedExcerpt).filter(ExtractedExcerpt.id.in_(excerpt_ids)).delete(synchronize_session=False)

    db.query(DatasetMembership).filter(DatasetMembership.document_file_id.in_(doc_ids)).delete(synchronize_session=False)
    db.query(DocumentSection).filter(DocumentSection.document_file_id.in_(doc_ids)).delete(synchronize_session=False)
    db.query(DownloadAttempt).filter(DownloadAttempt.document_file_id.in_(doc_ids)).delete(synchronize_session=False)
    db.query(ProvenanceAudit).filter(ProvenanceAudit.document_file_id.in_(doc_ids)).delete(synchronize_session=False)
    db.query(DocumentFile).filter(DocumentFile.id.in_(doc_ids)).delete(synchronize_session=False)
    db.flush()

    # Clean up orphaned AcademicSubmissions that have zero remaining DocumentFiles
    deleted_subs = 0
    for sid in sub_ids:
        rem = db.query(func.count(DocumentFile.id)).filter(DocumentFile.submission_id == sid).scalar() or 0
        if rem == 0:
            db.query(ProvenanceAudit).filter(ProvenanceAudit.submission_id == sid).delete(synchronize_session=False)
            db.query(DatasetMembership).filter(DatasetMembership.submission_id == sid).delete(synchronize_session=False)
            sub_obj = db.get(AcademicSubmission, sid)
            if sub_obj is not None:
                db.delete(sub_obj)
                deleted_subs += 1

    record_audit_log(
        db,
        user_id=user.id,
        action="features.documents_bulk_deleted",
        resource_type="document_file",
        request=request,
        details={
            "deleted_documents": len(doc_ids),
            "deleted_submissions": deleted_subs,
            "delete_all_matching": payload.delete_all_matching,
            "max_size_kb": payload.max_size_kb,
            "max_words": payload.max_words,
        },
    )
    db.commit()

    freed_bytes = 0
    deleted_files = 0
    for p in set(paths_to_unlink):
        try:
            sz = p.stat().st_size if p.is_file() else 0
            p.unlink(missing_ok=True)
            freed_bytes += sz
            deleted_files += 1
        except Exception:
            continue

    return {
        "deleted_documents": len(doc_ids),
        "deleted_submissions": deleted_subs,
        "deleted_disk_files": deleted_files,
        "freed_bytes": freed_bytes,
    }


@router.patch("/documents/{doc_id}/metadata")
def update_document_metadata(
    doc_id: int,
    payload: UpdateDocumentMetadataRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Edit document metadata (title, filename, university, publication date/year, discipline,
    degree level, or eligibility) directly from the Thesis Feature Extractor page."""
    doc = db.get(DocumentFile, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    sub = doc.submission

    if payload.original_filename is not None and payload.original_filename.strip():
        doc.original_filename = payload.original_filename.strip()[:255]
    if payload.eligibility_status is not None and payload.eligibility_status.strip():
        doc.eligibility_status = payload.eligibility_status.strip().upper()[:32]

    if sub is not None:
        if payload.document_title is not None and payload.document_title.strip():
            sub.title = payload.document_title.strip()[:512]
        if payload.discipline is not None:
            sub.discipline_stratum = payload.discipline.strip() or None
            sub.academic_discipline = payload.discipline.strip() or sub.academic_discipline
        if payload.doc_type is not None:
            sub.doc_type_normalized = payload.doc_type.strip() or None
            sub.document_type = payload.doc_type.strip() or sub.document_type
        if payload.date_published is not None:
            raw_d = payload.date_published.strip()
            m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", raw_d)
            yr_val = int(m_yr.group(1)) if m_yr else None
            sub.year_verified = yr_val
            if yr_val is not None:
                sub.repo_year = yr_val
                sub.provenance_status = "VERIFIED_PRE_CUTOFF" if yr_val <= 2020 else "POST_CUTOFF_YEAR"
            pub_dm = next((d for d in (sub.dates or []) if d.date_role == "publication"), None)
            if raw_d:
                if pub_dm:
                    pub_dm.raw_value = raw_d
                    pub_dm.normalized_iso = raw_d
                    pub_dm.year = yr_val
                    pub_dm.source_field = "manual_editor"
                else:
                    db.add(
                        DateMetadata(
                            submission_id=sub.id,
                            date_role="publication",
                            raw_value=raw_d,
                            normalized_iso=raw_d,
                            year=yr_val,
                            precision="day" if len(raw_d) >= 10 else "year",
                            source_field="manual_editor",
                        )
                    )
        if payload.university is not None and payload.university.strip() and sub.repository:
            sub.repository.institution_canonical = payload.university.strip()[:255]

    record_audit_log(
        db,
        user_id=user.id,
        action="features.document_metadata_updated",
        resource_type="document_file",
        resource_id=str(doc.id),
        request=request,
        details=payload.model_dump(exclude_none=True),
    )
    db.commit()
    db.refresh(doc)
    univ, repo_name = _resolve_university(doc, doc.submission, db)
    date_pub, yr_pub, _ = _resolve_publication_date(doc.submission)
    return {
        "document_file_id": doc.id,
        "file_name": doc.original_filename,
        "document_title": doc.submission.title if doc.submission else "",
        "university": univ,
        "repository_name": repo_name,
        "date_published": date_pub,
        "year_published": yr_pub,
        "discipline": (doc.submission.discipline_stratum or "") if doc.submission else "",
        "doc_type": (doc.submission.doc_type_normalized or "") if doc.submission else "",
        "eligibility_status": doc.eligibility_status,
    }


@router.get("/documents/{doc_id}")
def get_document_features_detail(
    doc_id: int,
    auto_extract: bool = False,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    doc = db.get(DocumentFile, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    if auto_extract and not is_current_feature_schema(doc.stylometric_features):
        extract_features_for_document(db, doc, force_reextract=False, use_spacy=True)
        db.commit()
        db.refresh(doc)

    sub = doc.submission
    university, repo_name = _resolve_university(doc, sub, db)
    date_pub, yr_pub, date_src = _resolve_publication_date(sub)
    feats = doc.stylometric_features if isinstance(doc.stylometric_features, dict) else None
    flat = flatten_stylometric_and_ai_columns(feats)
    det = _compute_detector_summary(doc.detector_scores_json)
    fname = Path(doc.local_path).name if doc.local_path else (doc.original_filename or f"DOC_{doc.id:06d}.pdf")
    return {
        "document_file_id": doc.id,
        "doc_id": f"DOC_{doc.id:06d}",
        "file_name": fname,
        "document_title": (sub.title if sub else "") or "",
        "university": university,
        "repository_name": repo_name,
        "date_published": date_pub,
        "year_published": yr_pub,
        "date_source": date_src,
        "discipline": (sub.discipline_stratum or sub.academic_discipline or "Unassigned") if sub else "Unassigned",
        "doc_type": (sub.doc_type_normalized or sub.document_type or "") if sub else "",
        "feature_schema_version": doc.feature_schema_version,
        "features_extracted_at": doc.features_extracted_at.isoformat() if doc.features_extracted_at else None,
        "feature_extraction_error": doc.feature_extraction_error,
        "internal_ai_score_pct": doc.internal_ai_score_pct,
        "internal_ai_band": doc.internal_ai_band,
        "internal_ai_scan": (
            enrich_scan_with_live_explainability(db, doc, doc.internal_ai_scan_json)
            if isinstance(doc.internal_ai_scan_json, dict)
            else None
        ),
        "internal_ai_scanned_at": doc.internal_ai_scanned_at.isoformat() if doc.internal_ai_scanned_at else None,
        "is_ai_reference": bool(doc.is_ai_reference),
        "flat_features": flat,
        "raw_features": feats,
        "detector_scores": det,
        "dimensions": FEATURE_DIMENSIONS,
    }


@router.post("/documents/{doc_id}/ai-scan")
def scan_single_document_ai_score(
    doc_id: int,
    force_rescan: bool = False,
    use_neural: bool = True,
    include_desklib: bool = False,
    request: Request = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Run (or return cached) 6-Model Internal Neural AI Scanner + 4 Commercial-Style Architectural
    Replications (Turnitin-Style, DrillBit-Style, GPTZero-Style, QuillBot-Style) + optional on-demand
    SOTA Desklib DeBERTa-v3-Large immediately for one document."""
    doc = db.get(DocumentFile, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    ok, code, res = scan_document_internal_ai(
        db,
        doc,
        force_rescan=force_rescan,
        use_neural=use_neural,
        include_desklib=include_desklib,
    )
    if not ok or not res:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unable to scan document ({code}): {doc.feature_extraction_error or 'no readable text layer.'}",
        )

    record_audit_log(
        db,
        user_id=user.id,
        action="features.internal_ai_single_scanned",
        resource_type="document_file",
        resource_id=str(doc.id),
        request=request,
        details={"score_pct": res["internal_ai_score_pct"], "band": res["internal_ai_band"], "status": code},
    )
    db.commit()
    sub = doc.submission
    university, _repo_name = _resolve_university(doc, sub, db)
    date_pub, _yr_pub, _src = _resolve_publication_date(sub)
    fname = Path(doc.local_path).name if doc.local_path else (doc.original_filename or f"DOC_{doc.id:06d}.pdf")
    return {
        "document_file_id": doc.id,
        "doc_id": f"DOC_{doc.id:06d}",
        "file_name": fname,
        "document_title": (sub.title if sub else "") or "",
        "university": university,
        "date_published": date_pub,
        "status": code,
        "internal_ai_score_pct": doc.internal_ai_score_pct,
        "internal_ai_band": doc.internal_ai_band,
        "internal_ai_scanned_at": doc.internal_ai_scanned_at.isoformat() if doc.internal_ai_scanned_at else None,
        "scan": res,
    }


@router.post("/ai-scan")
def trigger_bulk_internal_ai_scan(
    payload: AiScanRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Launch background Celery Internal Neural Ensemble AI Scanner across all matching downloaded documents."""
    q = _query_downloaded_documents(
        db,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        document_ids=payload.document_ids,
        included_only=payload.included_only,
    )
    total_matching = q.count()
    if total_matching == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded documents match the selected scope.",
        )

    job_id = f"aiscan_{uuid.uuid4().hex[:12]}"
    mark_stage_desired(
        "ai",
        desired_running=True,
        scope={
            "repository_id": payload.repository_id,
            "campaign_id": payload.campaign_id,
            "included_only": payload.included_only,
        },
    )
    task_id = dispatch_internal_ai_scan(
        job_id=job_id,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        document_ids=payload.document_ids,
        included_only=payload.included_only,
        force_rescan=payload.force_rescan,
        use_neural=payload.use_neural,
    )
    record_audit_log(
        db,
        user_id=user.id,
        action="features.internal_ai_bulk_started",
        resource_type="document_file",
        request=request,
        details={"job_id": job_id, "task_id": task_id, "total_matching": total_matching, **payload.model_dump()},
    )
    db.commit()
    return {
        "job_id": job_id,
        "task_id": task_id,
        "status": "queued",
        "total_matching": total_matching,
    }


@router.get("/ai-scan/status")
def get_internal_ai_scan_status(
    job_id: Optional[str] = None,
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    prog = get_ai_scan_job_progress(job_id)
    return prog or {"status": "idle", "total": 0, "processed": 0}


@router.post("/ai-scan/stop")
def stop_internal_ai_scan(
    request: Request,
    job_id: Optional[str] = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Cleanly stop an active bulk Internal AI Scan after the current document finishes,
    saving all already-scanned documents and persisting a CSV snapshot."""
    res = request_cancel_ai_scan(job_id)
    record_audit_log(
        db,
        user_id=user.id,
        action="features.internal_ai_scan_stopped",
        resource_type="ai_scan_job",
        resource_id=str(res.get("job_id") or "latest"),
        request=request,
        details=res,
    )
    db.commit()
    return res


@router.get("/ai-scan/snapshots")
def list_scan_snapshots(
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """List durable timestamped 289-column CSV scan snapshots saved on server storage."""
    snaps = list_saved_scan_snapshots(limit=30)
    tok = _create_features_dl_token(user)
    for s in snaps:
        s["download_url"] = f"/api/features/ai-scan/snapshots/{s['filename']}/download?dl_token={tok}"
    return {"snapshots": snaps}


@router.post("/ai-scan/snapshots/save-now")
def save_scan_snapshot_now(
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    label: Optional[str] = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Manually save a durable timestamped 289-column Master CSV snapshot to server storage."""
    meta = save_scan_snapshot_csv(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
        label=label or "manual_snapshot",
    )
    tok = _create_features_dl_token(user)
    meta["download_url"] = f"/api/features/ai-scan/snapshots/{meta['filename']}/download?dl_token={tok}"
    return meta


@router.get("/ai-scan/snapshots/{filename}/download")
def download_scan_snapshot(
    filename: str,
    request: Request,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    _authorize_features_dl(request, dl_token, db)
    safe_name = Path(filename).name
    if not safe_name.endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid snapshot filename.")
    snap_path = (get_settings().data_dir / "saved_scans" / safe_name).resolve()
    snap_root = (get_settings().data_dir / "saved_scans").resolve()
    try:
        snap_path.relative_to(snap_root)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid path.")
    if not snap_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved scan snapshot not found.")
    return FileResponse(
        path=str(snap_path),
        media_type="text/csv; charset=utf-8",
        filename=safe_name,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/upload-document")
async def upload_document_to_feature_extractor(
    request: Request,
    files: List[UploadFile] = File(...),
    university: str = Form(default="Uploaded Thesis Corpus"),
    date_published: Optional[str] = Form(default=None),
    discipline: Optional[str] = Form(default=None),
    doc_type: Optional[str] = Form(default=None),
    run_ai_scan: bool = Form(default=True),
    use_neural: bool = Form(default=True),
    is_ai_reference: bool = Form(default=False),
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Upload one or more PDF/DOCX/TXT documents directly on the Thesis Feature Extractor page,
    register them into the permanent corpus, extract all 140 v4.0 features, and immediately run
    the Internal Neural Ensemble AI Scanner."""
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please select at least one PDF, DOCX, or TXT file.")

    allowed_exts = {".pdf", ".docx", ".doc", ".txt"}
    settings = get_settings()
    upload_dir = settings.data_dir / "uploaded_thesis_documents"
    upload_dir.mkdir(parents=True, exist_ok=True)

    univ_canon = resolve_canonical_institution(fallback_name=university.strip() or "Uploaded Thesis Corpus")
    inst = db.query(Institution).filter(Institution.name == univ_canon).first()
    if not inst:
        inst = Institution(name=univ_canon, canonical_name=univ_canon, country="Kenya")
        db.add(inst)
        db.flush()

    repo_url = f"local://uploaded-thesis-corpus/{_slug(univ_canon, 'uploaded', 40).lower()}"
    repo = db.query(Repository).filter(Repository.base_url == repo_url).first()
    if not repo:
        repo = Repository(
            institution_id=inst.id,
            institution_canonical=univ_canon,
            name=f"{univ_canon} (Uploaded Documents)",
            entry_url=repo_url,
            base_url=repo_url,
            normalized_base_url=repo_url,
            platform_type="local_upload",
            discovery_strategy="manual_upload",
            status="active",
        )
        db.add(repo)
        db.flush()

    parsed_yr: Optional[int] = None
    if date_published:
        m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", date_published)
        if m_yr:
            parsed_yr = int(m_yr.group(1))

    uploaded_results: List[Dict[str, Any]] = []
    for up in files:
        orig_name = Path(up.filename or f"uploaded_{uuid.uuid4().hex[:8]}.pdf").name
        ext = Path(orig_name).suffix.lower()
        if ext not in allowed_exts:
            uploaded_results.append({"file_name": orig_name, "status": "rejected", "error": f"Unsupported format {ext}. Use PDF, DOCX, or TXT."})
            continue

        raw_bytes = await up.read()
        if not raw_bytes:
            uploaded_results.append({"file_name": orig_name, "status": "rejected", "error": "Uploaded file is empty."})
            continue

        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        safe_stem = _slug(Path(orig_name).stem, "thesis_doc", 80)
        dest_path = upload_dir / f"{safe_stem}_{sha256[:8]}{ext}"
        dest_path.write_bytes(raw_bytes)

        clean_title = Path(orig_name).stem.replace("_", " ").replace("-", " ").strip() or orig_name
        auto_disc, auto_conf = classify_discipline_stratum(title=clean_title)
        chosen_disc = discipline.strip() if (discipline and discipline.strip()) else auto_disc
        chosen_type = doc_type.strip() if (doc_type and doc_type.strip()) else classify_doc_type(title=clean_title)

        sub = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"upload-{sha256[:16]}-{uuid.uuid4().hex[:6]}",
            title=clean_title,
            academic_discipline=chosen_disc if chosen_disc != "Unassigned" else None,
            discipline_stratum=chosen_disc,
            discipline_confidence=1.0 if discipline else auto_conf,
            document_type=chosen_type,
            doc_type_normalized=chosen_type,
            repo_year=parsed_yr,
            year_verified=parsed_yr,
            provenance_status="VERIFIED_PRE_CUTOFF" if (parsed_yr and parsed_yr <= 2020) else "MANUAL_UPLOAD",
            is_academic_scholarly=True,
            language="en",
            submission_url=f"local://upload/{dest_path.name}",
            harvest_timestamp_utc=datetime.now(timezone.utc),
        )
        db.add(sub)
        db.flush()
        sub.author_pseudonym_id = get_or_create_author_pseudonym(db, None, doc_id_fallback=f"UPL{sub.id}")

        if date_published and date_published.strip():
            db.add(
                DateMetadata(
                    submission_id=sub.id,
                    date_role="publication",
                    raw_value=date_published.strip(),
                    normalized_iso=date_published.strip(),
                    year=parsed_yr,
                    precision="day" if len(date_published.strip()) >= 10 else "year",
                    source_field="manual_upload",
                )
            )

        mime = (
            "application/pdf" if ext == ".pdf"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document" if ext == ".docx"
            else "text/plain"
        )
        df = DocumentFile(
            submission_id=sub.id,
            repository_id=repo.id,
            original_filename=orig_name,
            download_url=f"local://upload/{dest_path.name}",
            mime_type=mime,
            detected_format=ext.lstrip("."),
            file_size_bytes=len(raw_bytes),
            sha256_checksum=sha256,
            local_path=str(dest_path),
            download_status="completed",
            validation_status="valid",
            downloaded_at=datetime.now(timezone.utc),
            eligibility_status="INCLUDED",
            is_ai_reference=bool(is_ai_reference),
        )
        db.add(df)
        db.flush()

        ok_f, feat_code = extract_features_for_document(db, df, force_reextract=True, use_spacy=True)
        ai_res = None
        if ok_f and run_ai_scan:
            _ok_a, _acode, ai_res = scan_document_internal_ai(db, df, force_rescan=True, use_neural=use_neural)

        uploaded_results.append(
            {
                "document_file_id": df.id,
                "doc_id": f"DOC_{df.id:06d}",
                "file_name": dest_path.name,
                "university": univ_canon,
                "date_published": date_published or "",
                "status": "processed" if ok_f else "uploaded_extraction_warning",
                "feature_status": feat_code,
                "word_count": df.word_count,
                "internal_ai_score_pct": df.internal_ai_score_pct,
                "internal_ai_band": df.internal_ai_band,
                "error": df.feature_extraction_error,
            }
        )

    record_audit_log(
        db,
        user_id=user.id,
        action="features.documents_uploaded",
        resource_type="document_file",
        request=request,
        details={"count": len(uploaded_results), "university": univ_canon, "run_ai_scan": run_ai_scan},
    )
    db.commit()
    return {
        "uploaded_count": len(uploaded_results),
        "results": uploaded_results,
    }


@router.patch("/documents/{doc_id}/detectors")
def update_document_detector_scores(
    doc_id: int,
    payload: UpdateDetectorScoresRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Save or update external AI detector prediction percentages (Drillbit, Turnitin,
    GPTZero/ChatGPT Zero, QuillBot, Copyleaks) for a single downloaded document."""
    doc = db.get(DocumentFile, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    scores = dict(doc.detector_scores_json or {})
    updates = payload.model_dump(exclude_none=True)
    for k, v in updates.items():
        scores[k] = v
        if k.endswith("_pct"):
            fcol = k.replace("_pct", "_flag")
            if fcol not in updates and not scores.get(fcol):
                scores[fcol] = "AI" if float(v) >= 20.0 else "Human"
    doc.detector_scores_json = scores
    record_audit_log(
        db,
        user_id=user.id,
        action="features.detector_scores_updated",
        resource_type="document_file",
        resource_id=str(doc.id),
        request=request,
        details=updates,
    )
    db.commit()
    return {
        "document_file_id": doc.id,
        "detector_scores": _compute_detector_summary(doc.detector_scores_json),
    }


@router.post("/extract")
def trigger_bulk_feature_extraction(
    payload: ExtractFeaturesRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Launch background Celery extraction of all v4.0 thesis stylometric & linguistic features
    across every downloaded document matching the selected scope."""
    q = _query_downloaded_documents(
        db,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        document_ids=payload.document_ids,
        included_only=payload.included_only,
    )
    total_matching = q.count()
    if total_matching == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded documents match the selected scope.",
        )

    job_id = f"feat_{uuid.uuid4().hex[:12]}"
    mark_stage_desired(
        "feature",
        desired_running=True,
        scope={
            "repository_id": payload.repository_id,
            "campaign_id": payload.campaign_id,
            "included_only": payload.included_only,
        },
    )
    task_id = dispatch_document_feature_extraction(
        job_id=job_id,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        document_ids=payload.document_ids,
        included_only=payload.included_only,
        force_reextract=payload.force_reextract,
        use_spacy=payload.use_spacy,
    )
    record_audit_log(
        db,
        user_id=user.id,
        action="features.bulk_extraction_started",
        resource_type="document_file",
        request=request,
        details={
            "job_id": job_id,
            "task_id": task_id,
            "total_matching": total_matching,
            **payload.model_dump(),
        },
    )
    db.commit()
    return {
        "job_id": job_id,
        "task_id": task_id,
        "status": "queued",
        "total_matching": total_matching,
    }


@router.get("/extract/status")
def get_extraction_status(
    job_id: Optional[str] = None,
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    prog = get_feature_job_progress(job_id)
    return prog or {"status": "idle", "total": 0, "processed": 0}


@router.post("/extract/stop")
def stop_feature_extraction(
    request: Request,
    job_id: Optional[str] = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Cleanly stop an active background feature extraction job after the current document."""
    res = request_cancel_feature_extraction(job_id)
    record_audit_log(
        db,
        user_id=user.id,
        action="features.bulk_extraction_stopped",
        resource_type="feature_extraction_job",
        resource_id=str(res.get("job_id") or "latest"),
        request=request,
        details=res,
    )
    db.commit()
    return res


@router.get("/background-runner")
def get_background_runner(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Return persistent background auto-runner settings, live worker state, and corpus progress."""
    return get_background_runner_status(db)


@router.put("/background-runner")
def update_background_runner(
    payload: BackgroundRunnerUpdateRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Toggle persistent automatic background Feature Extraction / AI Scanning and optionally kick off immediately."""
    updates: Dict[str, Any] = {}
    if payload.auto_feature_extraction is not None:
        updates["auto_feature_extraction"] = bool(payload.auto_feature_extraction)
    if payload.auto_ai_scan is not None:
        updates["auto_ai_scan"] = bool(payload.auto_ai_scan)
    if payload.chain_ai_after_features is not None:
        updates["chain_ai_after_features"] = bool(payload.chain_ai_after_features)
    if updates:
        save_pipeline_config(db, updates, user_id=user.id)
    record_audit_log(
        db,
        user_id=user.id,
        action="features.background_runner_updated",
        resource_type="application_setting",
        resource_id="background_scan_pipeline",
        request=request,
        details=updates,
    )
    db.commit()

    watchdog_res = None
    if payload.kick_now and not get_settings().celery_task_always_eager:
        watchdog_res = run_background_pipeline_watchdog(allow_dispatch=True)
    status_out = get_background_runner_status(db)
    if watchdog_res is not None:
        status_out["watchdog"] = watchdog_res
    return status_out


@router.get("/report")
def get_thesis_feature_report(
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    fp_threshold_pct: float = Query(default=20.0, ge=1.0, le=100.0),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return build_thesis_feature_report(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
        fp_threshold_pct=fp_threshold_pct,
    )


@router.post("/export-csv-link")
def create_features_csv_download_link(
    payload: ExportCsvLinkRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Mint a short-lived signed streaming CSV download URL (supports optional Internal AI
    Scanner columns and High-AI False-Positive threshold filtering)."""
    q = _query_downloaded_documents(
        db,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        included_only=payload.included_only,
        extracted_only=payload.extracted_only,
        min_internal_ai_pct=payload.min_internal_ai_pct,
    )
    row_count = q.count()
    if row_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded documents match this export filter (run the AI Scanner first if filtering by High-AI threshold).",
        )
    tok = _create_features_dl_token(user)
    params = [f"dl_token={tok}", f"include_internal_ai={'true' if payload.include_internal_ai else 'false'}"]
    if payload.repository_id:
        params.append(f"repository_id={payload.repository_id}")
    if payload.campaign_id:
        params.append(f"campaign_id={payload.campaign_id}")
    if payload.included_only:
        params.append("included_only=true")
    if payload.extracted_only:
        params.append("extracted_only=true")
    if payload.min_internal_ai_pct is not None:
        params.append(f"min_internal_ai_pct={payload.min_internal_ai_pct}")

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    prefix = f"high_ai_false_positives_ge{int(payload.min_internal_ai_pct)}pct" if payload.min_internal_ai_pct is not None else "thesis_features_and_ai_detectors"
    fname = f"{prefix}_{ts}.csv"
    col_cnt = len(
        THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS
        if payload.include_internal_ai
        else THESIS_DOCUMENT_FEATURES_CSV_COLUMNS
    )
    return {
        "download_url": f"/api/features/export-csv?{'&'.join(params)}",
        "filename": fname,
        "row_count": row_count,
        "column_count": col_cnt,
    }


@router.get("/export-csv")
def download_thesis_features_csv(
    request: Request,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    extracted_only: bool = False,
    include_internal_ai: bool = True,
    min_internal_ai_pct: Optional[float] = None,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Stream the Thesis Features + Internal AI Scanner + 5 External AI Detectors CSV directly to drive."""
    _authorize_features_dl(request, dl_token, db)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    prefix = f"high_ai_false_positives_ge{int(min_internal_ai_pct)}pct" if min_internal_ai_pct is not None else "thesis_features_and_ai_detectors"
    fname = f"{prefix}_{ts}.csv"
    return StreamingResponse(
        iter_thesis_features_csv(
            db,
            repository_id=repository_id,
            campaign_id=campaign_id,
            included_only=included_only,
            extracted_only=extracted_only,
            include_internal_ai=include_internal_ai,
            min_internal_ai_pct=min_internal_ai_pct,
        ),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-store",
        },
    )


@router.post("/high-ai-pdfs-ticket")
def create_high_ai_false_positives_pdfs_ticket(
    payload: HighAiPdfsTicketRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Create a zero-copy Streaming ZIP64 download ticket containing ONLY the original PDFs
    of pre-AI documents flagged with internal_ai_score_pct >= threshold, sorted highest-AI-first,
    so the researcher can focus external AI detector testing directly on false-positive candidates."""
    q = _query_downloaded_documents(
        db,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        included_only=payload.included_only,
        min_internal_ai_pct=payload.min_internal_ai_pct,
    ).order_by(DocumentFile.internal_ai_score_pct.desc(), DocumentFile.id.asc())

    docs = q.all()
    settings = get_settings()
    data_root = settings.data_dir.resolve()
    file_pairs: List[Tuple[Path, str]] = []
    total_bytes = 0
    seen_real: set[str] = set()
    seen_arc: set[str] = set()

    for doc in docs:
        if not doc.local_path:
            continue
        p = Path(doc.local_path).resolve()
        try:
            p.relative_to(data_root)
        except ValueError:
            continue
        if not p.is_file() or str(p) in seen_real:
            continue
        seen_real.add(str(p))

        sub = doc.submission
        univ, _rname = _resolve_university(doc, sub, db)
        _dp, yr, _ds = _resolve_publication_date(sub)
        ai_tag = f"{int(round(doc.internal_ai_score_pct or 0)):03d}pct"
        arc = f"{_slug(univ, 'University', 40)}/{yr or 'Undated'}/{ai_tag}_DOC_{doc.id:05d}_{p.name}"
        if arc in seen_arc:
            arc = f"{_slug(univ, 'University', 40)}/{yr or 'Undated'}/{ai_tag}_DOC_{doc.id:05d}_{len(file_pairs)}_{p.name}"
        seen_arc.add(arc)
        file_pairs.append((p, arc))
        total_bytes += int(p.stat().st_size)

    if not file_pairs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No documents found with Internal AI Score >= {payload.min_internal_ai_pct}%. Run 'Scan All Documents' first or lower the threshold.",
        )

    builder = StreamingZip64Builder.from_paths(file_pairs)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fname = f"High_AI_False_Positives_ge{int(payload.min_internal_ai_pct)}pct_PDFs_{ts}.zip"
    ticket = store_download_ticket(
        {
            "user_id": user.id,
            "filename": fname,
            "files": [[str(p), arc] for p, arc in file_pairs],
        },
        ttl_seconds=1800,
    )
    record_audit_log(
        db,
        user_id=user.id,
        action="features.high_ai_pdfs_downloaded",
        resource_type="document_file",
        request=request,
        details={
            "min_internal_ai_pct": payload.min_internal_ai_pct,
            "file_count": len(file_pairs),
            "total_bytes": total_bytes,
        },
    )
    db.commit()
    return {
        "ticket": ticket,
        "download_url": f"/api/documents/stream-archive/{ticket}",
        "filename": fname,
        "file_count": len(file_pairs),
        "total_bytes": total_bytes,
        "estimated_zip_bytes": builder.total_size,
    }


@router.get("/codebook-csv")
def download_feature_codebook_csv(
    request: Request,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Response:
    _authorize_features_dl(request, dl_token, db)
    content = generate_feature_codebook_csv()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="thesis_feature_operationalization_codebook_v4.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/import-detector-csv")
async def upload_detector_predictions_csv(
    request: Request,
    file: UploadFile = File(...),
    threshold_pct: float = Query(default=20.0, ge=1.0, le=100.0),
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Import completed AI detector predictions CSV (Drillbit, Turnitin, GPTZero/ChatGPT Zero,
    QuillBot, Copyleaks) back into ARH for False-Positive Rate & Cohen's d analysis."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded CSV file is empty.")
    res = import_detector_predictions_csv(db, raw, threshold_pct=threshold_pct)
    record_audit_log(
        db,
        user_id=user.id,
        action="features.detector_csv_imported",
        resource_type="document_file",
        request=request,
        details={**res, "filename": file.filename},
    )
    db.commit()
    return res
