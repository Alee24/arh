from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.api.routes.documents import _apply_document_only_filter
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DocumentFile,
    HarvestCampaign,
    HarvestQuota,
    ProvenanceAudit,
    Repository,
    User,
)
from backend.app.services.streaming_zip import (
    StreamingZip64Builder,
    build_streaming_zip_response,
    store_download_ticket,
)
from backend.app.services.thesis_bundle_exporter import (
    THESIS_BUNDLE_ZIP_NAME,
    export_msc_thesis_bundle,
)
from repository_adapters.base import is_non_document_asset
from backend.app.services.thesis_campaign_service import (
    build_default_quotas,
    check_kenyan_repository_health,
    ensure_kenyan_repositories_registered,
    repair_canonical_institutions_and_repos,
    retry_failed_campaign_downloads,
)
from backend.app.services.thesis_guardrails import (
    KENYAN_THESIS_REPOSITORIES,
    THESIS_DISCIPLINES,
    THESIS_DOC_TYPES,
    normalize_base_url,
    resolve_canonical_institution,
)
from workers.tasks import dispatch_thesis_campaign

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


class HealthCheckRequest(BaseModel):
    urls: Optional[List[str]] = None
    keys: Optional[List[str]] = None


class RegisterPresetsRequest(BaseModel):
    selected_keys: Optional[List[str]] = None
    url_overrides: Dict[str, str] = Field(default_factory=dict)


class CreateCampaignRequest(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    description: Optional[str] = None
    min_year: int = Field(default=2014, ge=1960, le=2020)
    max_year: int = Field(default=2020, ge=1960, le=2020)
    target_total_docs: int = Field(default=200, ge=5, le=5000)
    max_institution_share: float = Field(default=0.40, gt=0.05, le=1.0)
    language: str = Field(default="en", max_length=16)
    min_body_words: int = Field(default=500, ge=300, le=5000)
    min_extraction_quality: float = Field(default=0.75, ge=0.30, le=0.99)
    repository_ids: Optional[List[int]] = None
    preset_keys: Optional[List[str]] = None
    url_overrides: Dict[str, str] = Field(default_factory=dict)
    discipline_quotas: Optional[Dict[str, int]] = None
    doc_type_quotas: Optional[Dict[str, int]] = None
    institution_caps: Optional[Dict[str, int]] = None
    auto_start: bool = True
    max_scan_per_repo: Optional[int] = None
    polite_delay_seconds: float = Field(default=1.5, ge=0.5, le=10.0)


class AdjudicateSubmissionRequest(BaseModel):
    discipline_stratum: Optional[str] = None
    doc_type_normalized: Optional[str] = None
    year_verified: Optional[int] = Field(default=None, ge=1960, le=2030)
    provenance_status: Optional[str] = None  # VERIFIED_PRE_CUTOFF | POST_CUTOFF_YEAR | DATE_CONFLICT_NEEDS_REVIEW
    eligibility_status: Optional[str] = None  # INCLUDED | EXCLUDED
    exclusion_reason: Optional[str] = None
    notes: Optional[str] = None


class ExportThesisBundleRequest(BaseModel):
    upload_word_cap: Optional[int] = Field(default=6000, ge=0, le=50000)
    upload_batch_size: int = Field(default=25, ge=5, le=50)


class CampaignDocumentsDownloadRequest(BaseModel):
    scope: str = Field(default="included")  # "included" | "all_downloaded"


def _slug_part(val: Optional[str], fallback: str, max_len: int = 60) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", (val or "").strip()).strip("_")
    return (cleaned[:max_len] or fallback)


def _collect_campaign_document_files(
    db: Session,
    repo_ids: List[int],
    *,
    scope: str = "included",
) -> Tuple[List[Tuple[Path, str]], int]:
    """Resolve verified downloaded academic document files for campaign repositories into
    (real_path, clean_arcname) pairs organized by Institution/Year."""
    settings = get_settings()
    data_root = settings.data_dir.resolve()

    q = _apply_document_only_filter(db.query(DocumentFile)).filter(
        DocumentFile.download_status == "completed",
        DocumentFile.local_path.isnot(None),
    )
    if repo_ids:
        q = q.filter(DocumentFile.repository_id.in_(repo_ids))

    norm_scope = (scope or "included").strip().lower()
    if norm_scope == "included":
        q = q.filter(DocumentFile.eligibility_status == "INCLUDED")

    docs = q.order_by(DocumentFile.id.asc()).all()
    if not docs and norm_scope == "included":
        # Graceful fallback if campaign downloaded files before screening marked INCLUDED
        q_all = _apply_document_only_filter(db.query(DocumentFile)).filter(
            DocumentFile.download_status == "completed",
            DocumentFile.local_path.isnot(None),
        )
        if repo_ids:
            q_all = q_all.filter(DocumentFile.repository_id.in_(repo_ids))
        docs = q_all.order_by(DocumentFile.id.asc()).all()

    file_pairs: List[Tuple[Path, str]] = []
    total_bytes = 0
    seen_realpaths: set[str] = set()
    seen_arcnames: set[str] = set()

    for idx, doc in enumerate(docs, start=1):
        if not doc.local_path:
            continue
        real_path = Path(doc.local_path).resolve()
        try:
            real_path.relative_to(data_root)
        except ValueError:
            continue
        if not real_path.is_file():
            continue
        if is_non_document_asset(real_path.name, None, doc.mime_type):
            continue
        real_key = str(real_path)
        if real_key in seen_realpaths:
            continue
        seen_realpaths.add(real_key)

        sub = doc.submission
        repo = (sub.repository if sub else None) or (
            db.get(Repository, doc.repository_id) if doc.repository_id else None
        )
        inst_canon = (
            (repo.institution_canonical if repo and repo.institution_canonical else None)
            or resolve_canonical_institution(
                base_url=repo.base_url if repo else None,
                handle=sub.handle if sub else None,
                fallback_name=repo.institution.name if repo and repo.institution else None,
            )
        )
        inst_dir = _slug_part(inst_canon, "Unknown_Institution", 48)
        yr_val = (sub.year_verified or sub.repo_year) if sub else None
        yr_dir = str(yr_val) if yr_val else "Undated"
        title_slug = _slug_part(sub.title if sub else real_path.stem, f"doc_{doc.id}", 70)
        ext = real_path.suffix.lower() or f".{(doc.detected_format or 'pdf').lower()}"
        prefix = (
            ("included/" if doc.eligibility_status == "INCLUDED" else "other_downloaded/")
            if norm_scope == "all_downloaded"
            else ""
        )
        arcname = f"{prefix}{inst_dir}/{yr_dir}/DOC_{doc.id:05d}_{title_slug}{ext}"
        if arcname in seen_arcnames:
            arcname = f"{prefix}{inst_dir}/{yr_dir}/DOC_{doc.id:05d}_{idx}_{title_slug}{ext}"
        seen_arcnames.add(arcname)

        file_pairs.append((real_path, arcname))
        total_bytes += int(real_path.stat().st_size)

    return file_pairs, total_bytes


def _serialize_campaign(c: HarvestCampaign, db: Session) -> Dict[str, Any]:
    quotas = db.query(HarvestQuota).filter(HarvestQuota.campaign_id == c.id).all()
    bundle_exists = bool(c.export_bundle_path and Path(c.export_bundle_path).is_file())
    bundle_size = int(Path(c.export_bundle_path).stat().st_size) if bundle_exists else 0

    repo_ids = list(c.repository_ids or [])
    base_doc_q = _apply_document_only_filter(db.query(DocumentFile)).filter(
        DocumentFile.download_status == "completed",
        DocumentFile.local_path.isnot(None),
    )
    if repo_ids:
        base_doc_q = base_doc_q.filter(DocumentFile.repository_id.in_(repo_ids))

    all_dl_count, all_dl_bytes = base_doc_q.with_entities(
        func.count(DocumentFile.id),
        func.coalesce(func.sum(DocumentFile.file_size_bytes), 0),
    ).one()
    inc_dl_count, inc_dl_bytes = (
        base_doc_q.filter(DocumentFile.eligibility_status == "INCLUDED")
        .with_entities(
            func.count(DocumentFile.id),
            func.coalesce(func.sum(DocumentFile.file_size_bytes), 0),
        )
        .one()
    )

    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "status": c.status,
        "min_year": c.min_year,
        "max_year": c.max_year,
        "target_total_docs": c.target_total_docs,
        "max_institution_share": c.max_institution_share,
        "language": c.language,
        "min_body_words": c.min_body_words,
        "min_extraction_quality": c.min_extraction_quality,
        "repository_ids": repo_ids,
        "discipline_quotas": c.discipline_quotas or {},
        "doc_type_quotas": c.doc_type_quotas or {},
        "institution_caps": c.institution_caps or {},
        "progress_snapshot": c.progress_snapshot or {},
        "screening_funnel": c.screening_funnel or {},
        "quotas": [
            {
                "dimension": q.dimension,
                "bucket_key": q.bucket_key,
                "target_count": q.target_count,
                "current_count": q.current_count,
            }
            for q in quotas
        ],
        "has_thesis_bundle": bundle_exists,
        "thesis_bundle_size_bytes": bundle_size,
        "included_pdf_count": int(inc_dl_count or 0),
        "included_pdf_bytes": int(inc_dl_bytes or 0),
        "all_downloaded_pdf_count": int(all_dl_count or 0),
        "all_downloaded_pdf_bytes": int(all_dl_bytes or 0),
        "started_at": c.started_at.isoformat() if c.started_at else None,
        "completed_at": c.completed_at.isoformat() if c.completed_at else None,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


def _create_campaign_dl_token(user: User, campaign_id: int) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "scope": "campaign_bundle_download",
        "campaign_id": int(campaign_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=20)).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def _authorize_campaign_dl(request: Request, campaign_id: int, dl_token: Optional[str], db: Session) -> User:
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
    if is_dl and (payload.get("scope") != "campaign_bundle_download" or int(payload.get("campaign_id", -1)) != int(campaign_id)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Download token mismatch.")
    user = db.get(User, int(payload.get("sub", 0)))
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user.")
    return user


@router.get("/presets")
def get_thesis_campaign_presets(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Return the 8 pre-configured Kenyan Open-Access University Repositories,
    their current registration status in ARH, and the 4 Discipline x 3 Doc Type strata."""
    existing_repos = db.query(Repository).all()
    by_norm = {}
    for r in existing_repos:
        nb = r.normalized_base_url or normalize_base_url(r.base_url)
        by_norm.setdefault(nb, r)

    presets_out: List[Dict[str, Any]] = []
    for spec in KENYAN_THESIS_REPOSITORIES:
        nb = normalize_base_url(spec["url"])
        reg = by_norm.get(nb)
        presets_out.append(
            {
                **spec,
                "registered": bool(reg),
                "repository_id": reg.id if reg else None,
                "platform_detected": reg.platform_type if reg else spec["platform_hint"],
                "discovery_strategy": reg.discovery_strategy if reg else None,
            }
        )

    return {
        "kenyan_repositories": presets_out,
        "disciplines": list(THESIS_DISCIPLINES),
        "doc_types": list(THESIS_DOC_TYPES),
        "target_presets": [200, 400, 600],
        "default_min_year": 2014,
        "default_max_year": 2020,
    }


@router.post("/health-check")
def health_check_kenyan_repositories(
    payload: HealthCheckRequest,
    _user: User = Depends(require_roles("admin", "researcher")),
) -> Dict[str, Any]:
    """Run live connection health checks across selected (or all 8) Kenyan repositories."""
    targets: List[Dict[str, Any]] = []
    if payload.urls:
        for u in payload.urls:
            targets.append({"key": u, "url": u, "oai_pmh_url": None})
    else:
        wanted = set(payload.keys or [])
        for spec in KENYAN_THESIS_REPOSITORIES:
            if not wanted or spec["key"] in wanted:
                targets.append(spec)

    results = [
        {
            "key": t.get("key"),
            **check_kenyan_repository_health(t["url"], oai_pmh_url=t.get("oai_pmh_url")),
        }
        for t in targets
    ]
    return {"checked": len(results), "results": results}


@router.post("/repair-canonical")
def repair_canonical_metadata(
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Non-destructively normalize broken institution names ('DSpace', 'Ir Library', 'UoN IR :')
    and flag corporate administrative URLs without deleting any stored records."""
    res = repair_canonical_institutions_and_repos(db)
    record_audit_log(db, user_id=user.id, action="campaign.canonical_repaired", resource_type="system", details=res, request=request)
    db.commit()
    return res


@router.post("/register-presets")
def register_kenyan_presets(
    payload: RegisterPresetsRequest,
    _user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repos = ensure_kenyan_repositories_registered(
        db,
        selected_keys=payload.selected_keys,
        custom_overrides=payload.url_overrides,
    )
    return {
        "registered_count": len(repos),
        "repositories": [
            {
                "id": r.id,
                "name": r.name,
                "institution_canonical": r.institution_canonical,
                "base_url": r.base_url,
                "platform_type": r.platform_type,
                "oai_pmh_url": r.oai_pmh_url,
            }
            for r in repos
        ],
    }


@router.post("/download-all-documents-ticket")
def create_all_campaigns_documents_ticket(
    payload: CampaignDocumentsDownloadRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Mint a zero-copy streaming ZIP64 ticket for ALL harvested documents across all campaigns."""
    all_campaigns = db.query(HarvestCampaign).all()
    repo_id_set: set[int] = set()
    for camp in all_campaigns:
        for rid in (camp.repository_ids or []):
            repo_id_set.add(int(rid))

    norm_scope = (payload.scope or "included").strip().lower()
    file_pairs, total_bytes = _collect_campaign_document_files(
        db, sorted(repo_id_set), scope=norm_scope
    )
    if not file_pairs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded campaign document files found on server storage.",
        )

    builder = StreamingZip64Builder.from_paths(file_pairs)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    scope_lbl = "included_pre2021" if norm_scope == "included" else "all_downloaded"
    fname = f"All_Campaigns_{scope_lbl}_documents_{ts}.zip"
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
        action="campaign.all_documents_downloaded",
        resource_type="harvest_campaign",
        request=request,
        details={
            "scope": norm_scope,
            "file_count": len(file_pairs),
            "total_bytes": total_bytes,
            "estimated_zip_bytes": builder.total_size,
        },
    )
    db.commit()
    return {
        "ticket": ticket,
        "download_url": f"/api/documents/stream-archive/{ticket}",
        "filename": fname,
        "scope": norm_scope,
        "file_count": len(file_pairs),
        "total_bytes": total_bytes,
        "estimated_zip_bytes": builder.total_size,
    }


@router.get("")
def list_campaigns(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    rows = db.query(HarvestCampaign).order_by(HarvestCampaign.created_at.desc()).all()
    return [_serialize_campaign(c, db) for c in rows]


@router.get("/{campaign_id}")
def get_campaign(
    campaign_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    return _serialize_campaign(c, db)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_campaign(
    payload: CreateCampaignRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    if payload.min_year > payload.max_year:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="min_year cannot exceed max_year.")

    repo_ids = list(payload.repository_ids or [])
    if not repo_ids:
        repos = ensure_kenyan_repositories_registered(
            db,
            selected_keys=payload.preset_keys,
            custom_overrides=payload.url_overrides,
        )
        repo_ids = [r.id for r in repos]
    if not repo_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select at least one repository.")

    d_quotas, t_quotas = build_default_quotas(
        payload.target_total_docs,
        discipline_quotas=payload.discipline_quotas,
        doc_type_quotas=payload.doc_type_quotas,
    )

    c = HarvestCampaign(
        name=payload.name.strip(),
        description=payload.description,
        status="queued" if payload.auto_start else "draft",
        min_year=payload.min_year,
        max_year=payload.max_year,
        target_total_docs=payload.target_total_docs,
        max_institution_share=payload.max_institution_share,
        language=payload.language.strip().lower() or "en",
        min_body_words=payload.min_body_words,
        min_extraction_quality=payload.min_extraction_quality,
        repository_ids=repo_ids,
        discipline_quotas=d_quotas,
        doc_type_quotas=t_quotas,
        institution_caps=payload.institution_caps or {},
        created_by_user_id=user.id,
    )
    db.add(c)
    db.flush()

    for disc, tgt in d_quotas.items():
        db.add(HarvestQuota(campaign_id=c.id, dimension="discipline", bucket_key=disc, target_count=tgt, current_count=0))
    for dt, tgt in t_quotas.items():
        db.add(HarvestQuota(campaign_id=c.id, dimension="doc_type", bucket_key=dt, target_count=tgt, current_count=0))

    record_audit_log(
        db,
        user_id=user.id,
        action="campaign.created",
        resource_type="harvest_campaign",
        resource_id=str(c.id),
        request=request,
        details={"target_total_docs": c.target_total_docs, "min_year": c.min_year, "max_year": c.max_year},
    )
    db.commit()

    if payload.auto_start:
        task_id = dispatch_thesis_campaign(
            c.id,
            max_scan_per_repo=payload.max_scan_per_repo,
            polite_delay_seconds=payload.polite_delay_seconds,
        )
        c.celery_task_id = task_id
        db.commit()

    db.refresh(c)
    return _serialize_campaign(c, db)


@router.post("/{campaign_id}/start")
def start_campaign(
    campaign_id: int,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    c.status = "queued"
    c.celery_task_id = dispatch_thesis_campaign(c.id)
    db.commit()
    return _serialize_campaign(c, db)


@router.post("/{campaign_id}/pause")
def pause_campaign(
    campaign_id: int,
    _user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    c.status = "paused"
    db.commit()
    return _serialize_campaign(c, db)


@router.post("/{campaign_id}/cancel")
def cancel_campaign(
    campaign_id: int,
    _user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    c.status = "cancelled"
    db.commit()
    return _serialize_campaign(c, db)


@router.post("/{campaign_id}/retry-failed")
def retry_failed_downloads_route(
    campaign_id: int,
    limit: int = 100,
    _user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Resumable retry queue: re-fetch failed/missing local_path PDFs without re-scraping metadata."""
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    return retry_failed_campaign_downloads(db, c, limit=max(1, min(limit, 500)))


@router.get("/{campaign_id}/review-queue")
def list_campaign_review_queue(
    campaign_id: int,
    kind: str = "all",  # all | date_conflict | unassigned_discipline | included
    limit: int = 100,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Inspect submissions needing manual adjudication (DATE_CONFLICT_NEEDS_REVIEW or Unassigned discipline)
    or review included records with their thesis covariates."""
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")

    repo_ids = list(c.repository_ids or [])
    q = db.query(AcademicSubmission)
    if repo_ids:
        q = q.filter(AcademicSubmission.repository_id.in_(repo_ids))

    if kind == "date_conflict":
        q = q.filter(
            (AcademicSubmission.provenance_status == "DATE_CONFLICT_NEEDS_REVIEW")
            | (AcademicSubmission.date_conflict_flag == True)  # noqa: E712
        )
    elif kind == "unassigned_discipline":
        q = q.filter(
            (AcademicSubmission.discipline_stratum == "Unassigned")
            | (AcademicSubmission.discipline_stratum.is_(None))
        )
    elif kind == "included":
        q = q.join(DocumentFile, DocumentFile.submission_id == AcademicSubmission.id).filter(
            DocumentFile.eligibility_status == "INCLUDED"
        )
    else:
        q = q.filter(
            (AcademicSubmission.provenance_status == "DATE_CONFLICT_NEEDS_REVIEW")
            | (AcademicSubmission.date_conflict_flag == True)  # noqa: E712
            | (AcademicSubmission.discipline_stratum == "Unassigned")
        )

    subs = q.order_by(AcademicSubmission.id.desc()).limit(max(1, min(limit, 300))).all()
    items: List[Dict[str, Any]] = []
    for sub in subs:
        df = sub.files[0] if sub.files else None
        repo = sub.repository
        inst_canon = (
            (repo.institution_canonical if repo and repo.institution_canonical else None)
            or resolve_canonical_institution(base_url=repo.base_url if repo else None, handle=sub.handle)
        )
        audit = (
            db.query(ProvenanceAudit)
            .filter(ProvenanceAudit.submission_id == sub.id)
            .order_by(ProvenanceAudit.id.desc())
            .first()
        )
        items.append(
            {
                "submission_id": sub.id,
                "document_file_id": df.id if df else None,
                "title": sub.title,
                "institution": inst_canon,
                "handle": sub.handle,
                "submission_url": sub.submission_url,
                "discipline_stratum": sub.discipline_stratum or "Unassigned",
                "discipline_confidence": sub.discipline_confidence,
                "doc_type_normalized": sub.doc_type_normalized or "Master's Thesis",
                "author_pseudonym_id": sub.author_pseudonym_id,
                "repo_year": sub.repo_year,
                "internal_pdf_year": sub.internal_pdf_year,
                "year_verified": sub.year_verified,
                "date_conflict_flag": sub.date_conflict_flag,
                "provenance_status": sub.provenance_status,
                "title_page_evidence": audit.title_page_evidence if audit else None,
                "word_count": df.view_a_word_count if df else None,
                "extraction_quality": df.extraction_quality_score if df else None,
                "eligibility_status": df.eligibility_status if df else None,
                "exclusion_reason": df.exclusion_reason if df else None,
                "has_local_file": bool(df and df.local_path and Path(df.local_path).is_file()),
                "file_size_bytes": df.file_size_bytes if df else None,
            }
        )
    return {"campaign_id": campaign_id, "count": len(items), "items": items}


@router.patch("/adjudicate/{submission_id}")
def adjudicate_submission(
    submission_id: int,
    payload: AdjudicateSubmissionRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Manually adjudicate discipline_stratum, doc_type_normalized, or DATE_CONFLICT_NEEDS_REVIEW
    with full audit trail."""
    sub = db.get(AcademicSubmission, submission_id)
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    if payload.discipline_stratum is not None:
        sub.discipline_stratum = payload.discipline_stratum
        sub.academic_discipline = payload.discipline_stratum
        sub.discipline_confidence = 1.0
    if payload.doc_type_normalized is not None:
        sub.doc_type_normalized = payload.doc_type_normalized
    if payload.year_verified is not None:
        sub.year_verified = payload.year_verified
    if payload.provenance_status is not None:
        sub.provenance_status = payload.provenance_status
        if payload.provenance_status == "VERIFIED_PRE_CUTOFF":
            sub.date_conflict_flag = False
    if payload.eligibility_status is not None:
        for df in sub.files:
            if not df.is_supplementary:
                df.eligibility_status = payload.eligibility_status
                df.exclusion_reason = None if payload.eligibility_status == "INCLUDED" else (payload.exclusion_reason or df.exclusion_reason)

    audit = (
        db.query(ProvenanceAudit)
        .filter(ProvenanceAudit.submission_id == sub.id)
        .order_by(ProvenanceAudit.id.desc())
        .first()
    )
    now = datetime.now(timezone.utc)
    if audit:
        audit.year_verified = sub.year_verified
        audit.date_conflict_flag = sub.date_conflict_flag
        audit.provenance_status = sub.provenance_status or audit.provenance_status
        audit.adjudicated_by_user_id = user.id
        audit.adjudication_notes = payload.notes
        audit.adjudicated_at = now
    else:
        db.add(
            ProvenanceAudit(
                submission_id=sub.id,
                repo_year=sub.repo_year,
                internal_pdf_year=sub.internal_pdf_year,
                year_verified=sub.year_verified,
                date_conflict_flag=sub.date_conflict_flag,
                provenance_status=sub.provenance_status or "VERIFIED_PRE_CUTOFF",
                adjudicated_by_user_id=user.id,
                adjudication_notes=payload.notes,
                adjudicated_at=now,
            )
        )

    record_audit_log(
        db,
        user_id=user.id,
        action="campaign.submission_adjudicated",
        resource_type="academic_submission",
        resource_id=str(sub.id),
        request=request,
        details=payload.model_dump(exclude_none=True),
    )
    db.commit()
    return {
        "submission_id": sub.id,
        "discipline_stratum": sub.discipline_stratum,
        "doc_type_normalized": sub.doc_type_normalized,
        "year_verified": sub.year_verified,
        "provenance_status": sub.provenance_status,
        "date_conflict_flag": sub.date_conflict_flag,
    }


@router.post("/{campaign_id}/download-documents-ticket")
def create_campaign_documents_download_ticket(
    campaign_id: int,
    payload: CampaignDocumentsDownloadRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Mint an instant zero-copy Streaming ZIP64 ticket for all downloaded PDFs in this campaign."""
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")

    norm_scope = (payload.scope or "included").strip().lower()
    file_pairs, total_bytes = _collect_campaign_document_files(
        db, list(c.repository_ids or []), scope=norm_scope
    )
    if not file_pairs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded document files found on disk for this campaign.",
        )

    builder = StreamingZip64Builder.from_paths(file_pairs)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = _slug_part(c.name, f"campaign_{c.id}", 48)
    scope_lbl = "included_PDFs" if norm_scope == "included" else "all_downloaded_PDFs"
    fname = f"{slug}_{scope_lbl}_{ts}.zip"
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
        action="campaign.documents_downloaded",
        resource_type="harvest_campaign",
        resource_id=str(c.id),
        request=request,
        details={
            "scope": norm_scope,
            "file_count": len(file_pairs),
            "total_bytes": total_bytes,
            "estimated_zip_bytes": builder.total_size,
        },
    )
    db.commit()
    return {
        "ticket": ticket,
        "download_url": f"/api/documents/stream-archive/{ticket}",
        "filename": fname,
        "scope": norm_scope,
        "file_count": len(file_pairs),
        "total_bytes": total_bytes,
        "estimated_zip_bytes": builder.total_size,
    }


@router.get("/{campaign_id}/download-documents")
def download_campaign_documents_direct(
    campaign_id: int,
    request: Request,
    scope: str = "included",
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Direct zero-copy Streaming ZIP64 download of campaign original PDFs."""
    _authorize_campaign_dl(request, campaign_id, dl_token, db)
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    norm_scope = (scope or "included").strip().lower()
    file_pairs, _total_bytes = _collect_campaign_document_files(
        db, list(c.repository_ids or []), scope=norm_scope
    )
    if not file_pairs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No downloaded document files found on disk for this campaign.",
        )
    slug = _slug_part(c.name, f"campaign_{c.id}", 48)
    fname = f"{slug}_{norm_scope}_documents.zip"
    return build_streaming_zip_response(file_pairs, filename=fname)


@router.get("/{campaign_id}/bundle-download-link")
def get_cached_campaign_bundle_link(
    campaign_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Instant (<10ms) signed streaming URL when the campaign's MSc Thesis Bundle ZIP is already cached on disk."""
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    settings = get_settings()
    zip_path = Path(c.export_bundle_path) if c.export_bundle_path else (
        settings.data_dir / "thesis_corpus" / f"campaign_{c.id}" / "msc_thesis_bundle" / THESIS_BUNDLE_ZIP_NAME
    )
    if not zip_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cached MSc Thesis Bundle not built yet.",
        )
    tok = _create_campaign_dl_token(user, c.id)
    fname = f"MSc_Thesis_Bundle_{_slug_part(c.name, f'campaign_{c.id}', 60)}.zip"
    return {
        "cached": True,
        "download_url": f"/api/campaigns/{c.id}/download-thesis-bundle?dl_token={tok}",
        "filename": fname,
        "bundle_zip_size_bytes": int(zip_path.stat().st_size),
    }


@router.post("/{campaign_id}/export-thesis-bundle")
def export_campaign_thesis_bundle(
    campaign_id: int,
    payload: ExportThesisBundleRequest,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """One-Click 'MSc Thesis Bundle (Turnitin/DrillBit + Pipeline Ready)' generator.
    Returns bundle stats + signed streaming download URL."""
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")

    settings = get_settings()
    export_dir = settings.data_dir / "thesis_corpus" / f"campaign_{c.id}" / "msc_thesis_bundle"
    res = export_msc_thesis_bundle(
        db,
        export_dir=export_dir,
        campaign=c,
        repository_ids=list(c.repository_ids or []),
        min_year=c.min_year,
        max_year=c.max_year,
        min_body_words=c.min_body_words,
        min_extraction_quality=c.min_extraction_quality,
        upload_word_cap=payload.upload_word_cap if payload.upload_word_cap and payload.upload_word_cap > 0 else None,
        upload_batch_size=payload.upload_batch_size,
    )
    c.export_bundle_path = res["bundle_zip_path"]
    c.screening_funnel = res["screening_funnel"]
    db.commit()

    tok = _create_campaign_dl_token(user, c.id)
    fname = f"MSc_Thesis_Bundle_{_slug_part(c.name, f'campaign_{c.id}', 60)}.zip"
    return {
        **res,
        "download_url": f"/api/campaigns/{c.id}/download-thesis-bundle?dl_token={tok}",
        "filename": fname,
    }


@router.get("/{campaign_id}/download-thesis-bundle")
def download_campaign_thesis_bundle(
    campaign_id: int,
    request: Request,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
) -> FileResponse:
    """Stream the cached MSc Thesis Bundle ZIP directly from disk via FileResponse."""
    _authorize_campaign_dl(request, campaign_id, dl_token, db)
    c = db.get(HarvestCampaign, campaign_id)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    settings = get_settings()
    zip_path = Path(c.export_bundle_path) if c.export_bundle_path else (
        settings.data_dir / "thesis_corpus" / f"campaign_{c.id}" / "msc_thesis_bundle" / THESIS_BUNDLE_ZIP_NAME
    )
    if not zip_path.is_file():
        export_dir = settings.data_dir / "thesis_corpus" / f"campaign_{c.id}" / "msc_thesis_bundle"
        res = export_msc_thesis_bundle(
            db,
            export_dir=export_dir,
            campaign=c,
            repository_ids=list(c.repository_ids or []),
            min_year=c.min_year,
            max_year=c.max_year,
            min_body_words=c.min_body_words,
            min_extraction_quality=c.min_extraction_quality,
        )
        zip_path = Path(res["bundle_zip_path"])
        c.export_bundle_path = str(zip_path)
        db.commit()

    fname = f"MSc_Thesis_Bundle_{_slug_part(c.name, f'campaign_{c.id}', 60)}.zip"
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=fname,
        headers={
            "X-Accel-Buffering": "no",
            "Content-Encoding": "identity",
            "Cache-Control": "no-store",
        },
    )
