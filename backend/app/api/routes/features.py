from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import jwt
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token
from backend.app.db.session import get_db
from backend.app.models.models import DocumentFile, User
from backend.app.services.document_feature_service import (
    AI_DETECTOR_SPECS,
    THESIS_AI_DETECTOR_COLUMNS,
    THESIS_DOCUMENT_FEATURES_CSV_COLUMNS,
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
)
from backend.app.services.stylometrics_service import (
    FEATURE_DIMENSIONS,
    FEATURE_SCHEMA_VERSION,
    STYLOMETRIC_AI_CSV_COLUMNS,
    flatten_stylometric_and_ai_columns,
    is_current_feature_schema,
)
from workers.tasks import dispatch_document_feature_extraction

router = APIRouter(prefix="/api/features", tags=["thesis-features"])


class ExtractFeaturesRequest(BaseModel):
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    document_ids: Optional[List[int]] = None
    included_only: bool = False
    force_reextract: bool = False
    use_spacy: bool = True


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


@router.get("/schema")
def get_feature_schema(_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "metadata_columns": THESIS_METADATA_COLUMNS,
        "feature_columns": STYLOMETRIC_AI_CSV_COLUMNS,
        "detector_columns": THESIS_AI_DETECTOR_COLUMNS,
        "detectors": AI_DETECTOR_SPECS,
        "dimensions": FEATURE_DIMENSIONS,
        "total_csv_columns": len(THESIS_DOCUMENT_FEATURES_CSV_COLUMNS),
    }


@router.get("/documents")
def list_document_features(
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    extracted_only: bool = False,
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
        search=search,
    )
    total = q.count()
    items_db = (
        q.order_by(DocumentFile.features_extracted_at.desc().nullslast(), DocumentFile.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    items: List[Dict[str, Any]] = []
    for doc in items_db:
        sub = doc.submission
        university, repo_name = _resolve_university(doc, sub, db)
        date_pub, yr_pub, _date_src = _resolve_publication_date(sub)
        feats = doc.stylometric_features if isinstance(doc.stylometric_features, dict) else None
        flat = flatten_stylometric_and_ai_columns(feats)
        det = _compute_detector_summary(doc.detector_scores_json)
        fname = Path(doc.local_path).name if doc.local_path else (doc.original_filename or f"DOC_{doc.id:06d}.pdf")
        items.append(
            {
                "document_file_id": doc.id,
                "doc_id": f"DOC_{doc.id:06d}",
                "file_name": fname,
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
        "flat_features": flat,
        "raw_features": feats,
        "detector_scores": det,
        "dimensions": FEATURE_DIMENSIONS,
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
    """Mint a short-lived signed streaming CSV download URL for all matching downloaded documents."""
    q = _query_downloaded_documents(
        db,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        included_only=payload.included_only,
        extracted_only=payload.extracted_only,
    )
    row_count = q.count()
    if row_count == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded documents match this export filter.",
        )
    tok = _create_features_dl_token(user)
    params = [f"dl_token={tok}"]
    if payload.repository_id:
        params.append(f"repository_id={payload.repository_id}")
    if payload.campaign_id:
        params.append(f"campaign_id={payload.campaign_id}")
    if payload.included_only:
        params.append("included_only=true")
    if payload.extracted_only:
        params.append("extracted_only=true")
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fname = f"thesis_stylometric_features_and_ai_detectors_{ts}.csv"
    return {
        "download_url": f"/api/features/export-csv?{'&'.join(params)}",
        "filename": fname,
        "row_count": row_count,
        "column_count": len(THESIS_DOCUMENT_FEATURES_CSV_COLUMNS),
    }


@router.get("/export-csv")
def download_thesis_features_csv(
    request: Request,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    extracted_only: bool = False,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Stream the complete Thesis Features + 5 AI Detectors CSV directly to the user's drive.
    Columns: file_name, university, date_published, metadata, 134 thesis stylometric/linguistic
    features, and prediction columns for Drillbit, Turnitin, GPTZero, QuillBot, and Copyleaks."""
    _authorize_features_dl(request, dl_token, db)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fname = f"thesis_stylometric_features_and_ai_detectors_{ts}.csv"
    return StreamingResponse(
        iter_thesis_features_csv(
            db,
            repository_id=repository_id,
            campaign_id=campaign_id,
            included_only=included_only,
            extracted_only=extracted_only,
        ),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-store",
        },
    )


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
