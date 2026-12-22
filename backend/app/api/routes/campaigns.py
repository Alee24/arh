from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import jwt
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.api.routes.documents import _apply_document_only_filter
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token, validate_url
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    Collection,
    Community,
    DocumentFile,
    HarvestCampaign,
    HarvestQuota,
    ProvenanceAudit,
    Repository,
    User,
)
from backend.app.services.discovery_service import (
    _detection_from_repo,
    get_or_create_institution,
    persist_hierarchy,
)
from repository_adapters.base import PlatformDetectionResult, SafeHttpClient
from repository_adapters.detector import detect_repository_platform
from repository_adapters.oai_pmh import OaiPmhAdapter
from repository_adapters.registry import get_adapter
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
    selected_scopes_by_repo: Dict[str, Dict[str, List[str]]] = Field(default_factory=dict)
    discipline_quotas: Optional[Dict[str, int]] = None
    doc_type_quotas: Optional[Dict[str, int]] = None
    institution_caps: Optional[Dict[str, int]] = None
    auto_start: bool = True
    max_scan_per_repo: Optional[int] = None
    polite_delay_seconds: float = Field(default=1.5, ge=0.5, le=10.0)


class AddCampaignRepositoryRequest(BaseModel):
    url: str = Field(min_length=8, max_length=1024)
    university_name: Optional[str] = Field(default=None, max_length=255)
    repository_name: Optional[str] = Field(default=None, max_length=255)
    country: Optional[str] = Field(default="KE", max_length=8)
    oai_pmh_url: Optional[str] = Field(default=None, max_length=1024)
    probe_live: bool = True


class ExploreCommunitiesRequest(BaseModel):
    repository_id: Optional[int] = None
    url: Optional[str] = None
    preset_key: Optional[str] = None
    refresh: bool = False


class SaveRepositoryCommunitiesRequest(BaseModel):
    community_external_ids: List[str] = Field(default_factory=list)
    collection_external_ids: List[str] = Field(default_factory=list)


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
    preset_norms: set[str] = set()
    for spec in KENYAN_THESIS_REPOSITORIES:
        nb = normalize_base_url(spec["url"])
        preset_norms.add(nb)
        reg = by_norm.get(nb)
        extra = (reg.extra_config or {}) if reg and isinstance(reg.extra_config, dict) else {}
        comm_cnt = db.query(func.count(Community.id)).filter(Community.repository_id == reg.id).scalar() if reg else 0
        coll_cnt = db.query(func.count(Collection.id)).filter(Collection.repository_id == reg.id).scalar() if reg else 0
        presets_out.append(
            {
                **spec,
                "registered": bool(reg),
                "repository_id": reg.id if reg else None,
                "platform_detected": reg.platform_type if reg else spec["platform_hint"],
                "discovery_strategy": reg.discovery_strategy if reg else None,
                "communities_count": int(comm_cnt or 0),
                "collections_count": int(coll_cnt or 0),
                "selected_community_external_ids": list(extra.get("selected_community_external_ids") or []),
                "selected_collection_external_ids": list(extra.get("selected_collection_external_ids") or []),
            }
        )

    custom_repos_out: List[Dict[str, Any]] = []
    for r in existing_repos:
        nb = r.normalized_base_url or normalize_base_url(r.base_url)
        if nb in preset_norms:
            continue
        extra = r.extra_config if isinstance(r.extra_config, dict) else {}
        comm_cnt = db.query(func.count(Community.id)).filter(Community.repository_id == r.id).scalar() or 0
        coll_cnt = db.query(func.count(Collection.id)).filter(Collection.repository_id == r.id).scalar() or 0
        custom_repos_out.append(
            {
                "repository_id": r.id,
                "key": f"repo_{r.id}",
                "name": r.name,
                "institution_canonical": r.institution_canonical or resolve_canonical_institution(base_url=r.base_url, fallback_name=r.name),
                "short_name": (r.institution.short_name if r.institution and r.institution.short_name else None) or f"R{r.id}",
                "country": (r.institution.country if r.institution and r.institution.country else "KE"),
                "url": r.base_url,
                "oai_pmh_url": r.oai_pmh_url,
                "platform_detected": r.platform_type,
                "discovery_strategy": r.discovery_strategy,
                "registered": True,
                "communities_count": int(comm_cnt),
                "collections_count": int(coll_cnt),
                "selected_community_external_ids": list(extra.get("selected_community_external_ids") or []),
                "selected_collection_external_ids": list(extra.get("selected_collection_external_ids") or []),
            }
        )

    return {
        "kenyan_repositories": presets_out,
        "custom_repositories": custom_repos_out,
        "disciplines": list(THESIS_DISCIPLINES),
        "doc_types": list(THESIS_DOC_TYPES),
        "target_presets": [200, 400, 600],
        "default_min_year": 2014,
        "default_max_year": 2020,
    }


def _register_or_get_campaign_repo(
    db: Session,
    *,
    raw_url: str,
    university_name: Optional[str] = None,
    repository_name: Optional[str] = None,
    country: Optional[str] = "KE",
    oai_pmh_url: Optional[str] = None,
    probe_live: bool = True,
) -> Tuple[Repository, bool]:
    """Validate and idempotently register a university repository URL for Thesis Campaigns."""
    validated_url = validate_url(raw_url.strip())
    norm_base = normalize_base_url(validated_url)
    existing = (
        db.query(Repository)
        .filter(
            (Repository.normalized_base_url == norm_base)
            | (Repository.base_url == validated_url.rstrip("/"))
            | (Repository.entry_url == validated_url)
        )
        .order_by(Repository.id.asc())
        .first()
    )
    if existing:
        if university_name and university_name.strip():
            existing.institution_canonical = university_name.strip()[:255]
        if oai_pmh_url and not existing.oai_pmh_url:
            existing.oai_pmh_url = oai_pmh_url.strip()
        return existing, False

    canon_inst = (university_name or "").strip() or resolve_canonical_institution(
        base_url=validated_url, fallback_name=repository_name
    )
    repo_name = (repository_name or "").strip() or f"{canon_inst} Institutional Repository"
    platform_type = "dspace_5_6"
    discovery_strategy = "oai_pmh"
    api_base_url = None
    detected_oai = oai_pmh_url.strip() if oai_pmh_url and oai_pmh_url.strip() else None

    if probe_live:
        try:
            with SafeHttpClient(rate_limit_rps=4.0, timeout=8, respect_robots_txt=False) as client:
                det = detect_repository_platform(validated_url, client)
                if det.connection_ok:
                    platform_type = det.platform_type
                    discovery_strategy = det.discovery_strategy
                    api_base_url = det.api_base_url
                    detected_oai = det.oai_pmh_url or detected_oai
                    if not (repository_name or "").strip() and det.repository_name and det.repository_name.lower() not in {"dspace", "ir library"}:
                        repo_name = det.repository_name
        except Exception:
            pass

    inst = get_or_create_institution(db, canon_inst, website_url=validated_url)
    if country and not inst.country:
        inst.country = country.strip().upper()[:8]

    repo = Repository(
        institution_id=inst.id,
        institution_canonical=canon_inst,
        name=repo_name[:255],
        base_url=validated_url.rstrip("/"),
        normalized_base_url=norm_base,
        entry_url=validated_url,
        scope_type="repository",
        platform_type=platform_type,
        discovery_strategy=discovery_strategy,
        api_base_url=api_base_url,
        oai_pmh_url=detected_oai,
        concurrency_limit=2,
        rate_limit_rps=0.5,
        allowed_formats=["pdf"],
        include_supplementary=False,
        respect_robots_txt=True,
        extra_config={},
    )
    db.add(repo)
    db.flush()
    return repo, True


@router.post("/add-repository", status_code=status.HTTP_201_CREATED)
def add_campaign_repository(
    payload: AddCampaignRepositoryRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Register a single university repository URL directly from the Thesis Campaigns page."""
    try:
        repo, created = _register_or_get_campaign_repo(
            db,
            raw_url=payload.url,
            university_name=payload.university_name,
            repository_name=payload.repository_name,
            country=payload.country,
            oai_pmh_url=payload.oai_pmh_url,
            probe_live=payload.probe_live,
        )
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    record_audit_log(
        db,
        user_id=user.id,
        action="campaign.repository_added",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details={"url": repo.base_url, "institution": repo.institution_canonical, "created": created},
    )
    db.commit()
    return {
        "created": created,
        "repository": {
            "repository_id": repo.id,
            "key": f"repo_{repo.id}",
            "name": repo.name,
            "institution_canonical": repo.institution_canonical,
            "url": repo.base_url,
            "platform_detected": repo.platform_type,
            "oai_pmh_url": repo.oai_pmh_url,
        },
    }


@router.get("/repositories-csv-template")
def download_repositories_csv_template(_user: User = Depends(get_current_user)):
    """Download a ready-to-fill CSV template for bulk-uploading university repository URLs."""
    content = (
        "university_name,repository_url,country,oai_pmh_url\n"
        "Riara University,https://repository.riarauniversity.ac.ke,KE,\n"
        "Mount Kenya University,https://erepository.mku.ac.ke,KE,\n"
        "United States International University - Africa,https://erepo.usiu.ac.ke,KE,\n"
        "Technical University of Kenya,http://repository.tukenya.ac.ke,KE,\n"
        "Kabarak University,http://ir.kabarak.ac.ke,KE,\n"
    )
    return PlainTextResponse(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="university_repositories_template.csv"'},
    )


@router.post("/import-repositories-csv")
async def import_campaign_repositories_csv(
    file: UploadFile = File(...),
    probe_live: bool = False,
    request: Request = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Bulk-import university repository URLs from a CSV file (with headers like
    university_name, repository_url, country, oai_pmh_url — or plain 1-URL-per-line)."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded CSV file is empty.")
    text_data = raw_bytes.decode("utf-8-sig", errors="replace").strip()
    lines = [ln.strip() for ln in text_data.splitlines() if ln.strip()]
    if not lines:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No rows found in uploaded file.")

    parsed_rows: List[Dict[str, Optional[str]]] = []
    first_low = lines[0].lower()
    has_header = any(tok in first_low for tok in ("url", "university", "institution", "repository", "name")) and not first_low.startswith("http")

    if has_header:
        reader = csv.DictReader(io.StringIO(text_data))
        for row in reader:
            norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            url_val = (
                norm.get("repository_url")
                or norm.get("url")
                or norm.get("base_url")
                or norm.get("repo_url")
                or norm.get("link")
                or ""
            )
            univ_val = (
                norm.get("university_name")
                or norm.get("university")
                or norm.get("institution")
                or norm.get("institution_canonical")
                or norm.get("name")
                or ""
            )
            country_val = norm.get("country") or "KE"
            oai_val = norm.get("oai_pmh_url") or norm.get("oai_url") or ""
            if url_val:
                parsed_rows.append({"url": url_val, "university_name": univ_val or None, "country": country_val, "oai_pmh_url": oai_val or None})
    else:
        for ln in lines:
            parts = [p.strip() for p in next(csv.reader([ln]))]
            url_part = next((p for p in parts if p.lower().startswith(("http://", "https://"))), None)
            if not url_part and parts:
                url_part = parts[0]
            univ_part = next((p for p in parts if p != url_part and p), None)
            if url_part:
                parsed_rows.append({"url": url_part, "university_name": univ_part, "country": "KE", "oai_pmh_url": None})

    imported: List[Dict[str, Any]] = []
    reused: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    seen_urls: set[str] = set()

    for entry in parsed_rows:
        u = (entry["url"] or "").strip()
        if not u:
            continue
        if not u.lower().startswith(("http://", "https://")):
            u = f"https://{u}"
        if u.lower() in seen_urls:
            continue
        seen_urls.add(u.lower())
        try:
            repo, created = _register_or_get_campaign_repo(
                db,
                raw_url=u,
                university_name=entry.get("university_name"),
                country=entry.get("country") or "KE",
                oai_pmh_url=entry.get("oai_pmh_url"),
                probe_live=probe_live,
            )
            item = {
                "repository_id": repo.id,
                "key": f"repo_{repo.id}",
                "name": repo.name,
                "institution_canonical": repo.institution_canonical,
                "url": repo.base_url,
                "platform_detected": repo.platform_type,
            }
            if created:
                imported.append(item)
            else:
                reused.append(item)
        except Exception as exc:
            errors.append({"url": u, "error": str(exc)})

    record_audit_log(
        db,
        user_id=user.id,
        action="campaign.repositories_csv_imported",
        resource_type="repository",
        request=request,
        details={"filename": file.filename, "imported": len(imported), "reused": len(reused), "errors": len(errors)},
    )
    db.commit()
    return {
        "imported_count": len(imported),
        "reused_count": len(reused),
        "error_count": len(errors),
        "imported": imported,
        "reused": reused,
        "errors": errors,
    }


def _build_community_tree_for_repo(db: Session, repo: Repository) -> Dict[str, Any]:
    communities = db.query(Community).filter(Community.repository_id == repo.id).order_by(Community.name.asc()).all()
    collections = db.query(Collection).filter(Collection.repository_id == repo.id).order_by(Collection.name.asc()).all()

    colls_by_comm: Dict[Optional[int], List[Dict[str, Any]]] = {}
    for col in collections:
        colls_by_comm.setdefault(col.community_id, []).append(
            {
                "id": col.id,
                "external_id": col.external_id,
                "name": col.name,
                "handle": col.handle,
                "url": col.url,
                "item_count": int(col.item_count or 0),
            }
        )

    comm_nodes: Dict[int, Dict[str, Any]] = {}
    for c in communities:
        comm_nodes[c.id] = {
            "id": c.id,
            "external_id": c.external_id,
            "parent_community_id": c.parent_community_id,
            "name": c.name,
            "handle": c.handle,
            "url": c.url,
            "subcommunities": [],
            "collections": colls_by_comm.get(c.id, []),
        }

    roots: List[Dict[str, Any]] = []
    for _cid, node in comm_nodes.items():
        pid = node["parent_community_id"]
        if pid and pid in comm_nodes:
            comm_nodes[pid]["subcommunities"].append(node)
        else:
            roots.append(node)

    extra = repo.extra_config if isinstance(repo.extra_config, dict) else {}
    return {
        "repository_id": repo.id,
        "repository_name": repo.name,
        "institution_canonical": repo.institution_canonical or resolve_canonical_institution(base_url=repo.base_url, fallback_name=repo.name),
        "base_url": repo.base_url,
        "platform_type": repo.platform_type,
        "total_communities": len(communities),
        "total_collections": len(collections),
        "communities": roots,
        "orphan_collections": colls_by_comm.get(None, []),
        "selected_community_external_ids": list(extra.get("selected_community_external_ids") or []),
        "selected_collection_external_ids": list(extra.get("selected_collection_external_ids") or []),
    }


@router.post("/repositories/explore-communities")
def explore_repository_communities(
    payload: ExploreCommunitiesRequest,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Live-discover and return a repository's Communities, Subcommunities, and Collections
    so researchers can cherry-pick exact communities/collections (e.g. Theses & Dissertations)
    before running a Thesis Campaign instead of blind full-repository scanning."""
    repo: Optional[Repository] = None
    if payload.repository_id:
        repo = db.get(Repository, payload.repository_id)
    elif payload.preset_key:
        repos = ensure_kenyan_repositories_registered(
            db,
            selected_keys=[payload.preset_key],
            custom_overrides={payload.preset_key: payload.url} if payload.url else None,
        )
        repo = repos[0] if repos else None
    elif payload.url:
        try:
            repo, _created = _register_or_get_campaign_repo(db, raw_url=payload.url, probe_live=True)
            db.commit()
        except SecurityError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    existing_count = (
        (db.query(func.count(Community.id)).filter(Community.repository_id == repo.id).scalar() or 0)
        + (db.query(func.count(Collection.id)).filter(Collection.repository_id == repo.id).scalar() or 0)
    )
    discovery_note = "Loaded cached community hierarchy."
    if payload.refresh or existing_count == 0:
        detection = _detection_from_repo(repo)
        discovered_any = False
        try:
            with SafeHttpClient(rate_limit_rps=4.0, timeout=20, respect_robots_txt=False) as client:
                # Re-detect if platform wasn't verified yet
                try:
                    det_live = detect_repository_platform(repo.base_url, client)
                    if det_live.connection_ok and det_live.platform_type != "custom_web":
                        repo.platform_type = det_live.platform_type
                        repo.discovery_strategy = det_live.discovery_strategy
                        repo.api_base_url = det_live.api_base_url or repo.api_base_url
                        repo.oai_pmh_url = det_live.oai_pmh_url or repo.oai_pmh_url
                        detection = det_live
                except Exception:
                    pass

                adapter = get_adapter(detection, client)
                hier = adapter.discover_hierarchy()
                if hier.communities or hier.collections:
                    persist_hierarchy(db, repo, hier)
                    discovered_any = True
                    discovery_note = f"Discovered {len(hier.communities)} communities and {len(hier.collections)} collections via {detection.platform_type}."

                # Graceful OAI-PMH ListSets fallback if primary adapter returned 0 communities/collections
                if not discovered_any and repo.oai_pmh_url:
                    oai_det = PlatformDetectionResult(
                        platform_type="oai_pmh",
                        discovery_strategy="oai_pmh",
                        base_url=repo.base_url,
                        entry_url=repo.oai_pmh_url,
                        scope_type="repository",
                        repository_name=repo.name,
                        institution_name=repo.institution_canonical or repo.name,
                        oai_pmh_url=repo.oai_pmh_url,
                    )
                    oai_hier = OaiPmhAdapter(client, oai_det).discover_hierarchy()
                    if oai_hier.communities or oai_hier.collections:
                        persist_hierarchy(db, repo, oai_hier)
                        discovered_any = True
                        discovery_note = f"Discovered {len(oai_hier.communities)} communities and {len(oai_hier.collections)} OAI-PMH sets."
                if not discovered_any:
                    discovery_note = "Repository reachable, but no structured communities/collections were advertised by its API/OAI-PMH endpoint."
        except Exception as exc:
            discovery_note = f"Live hierarchy discovery warning: {str(exc)[:200]}"
        db.commit()

    tree = _build_community_tree_for_repo(db, repo)
    tree["discovery_note"] = discovery_note
    return tree


@router.put("/repositories/{repo_id}/selected-communities")
def save_repository_selected_communities(
    repo_id: int,
    payload: SaveRepositoryCommunitiesRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Persist the researcher's chosen communities & collections on a repository so every
    campaign harvests ONLY from those selected academic communities/collections."""
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    extra = dict(repo.extra_config or {}) if isinstance(repo.extra_config, dict) else {}
    extra["selected_community_external_ids"] = sorted({x.strip() for x in payload.community_external_ids if x and x.strip()})
    extra["selected_collection_external_ids"] = sorted({x.strip() for x in payload.collection_external_ids if x and x.strip()})
    repo.extra_config = extra
    record_audit_log(
        db,
        user_id=user.id,
        action="campaign.repository_communities_selected",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details={
            "communities": len(extra["selected_community_external_ids"]),
            "collections": len(extra["selected_collection_external_ids"]),
        },
    )
    db.commit()
    return {
        "repository_id": repo.id,
        "selected_community_external_ids": extra["selected_community_external_ids"],
        "selected_collection_external_ids": extra["selected_collection_external_ids"],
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

    repo_ids: List[int] = list(payload.repository_ids or [])
    if payload.preset_keys:
        preset_repos = ensure_kenyan_repositories_registered(
            db,
            selected_keys=payload.preset_keys,
            custom_overrides=payload.url_overrides,
        )
        for r in preset_repos:
            if r.id not in repo_ids:
                repo_ids.append(r.id)
    elif not repo_ids:
        preset_repos = ensure_kenyan_repositories_registered(
            db,
            selected_keys=None,
            custom_overrides=payload.url_overrides,
        )
        repo_ids = [r.id for r in preset_repos]
    if not repo_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select at least one repository.")

    # Merge explicit per-repo community/collection scope selections with saved repository defaults
    scopes_by_repo: Dict[str, Dict[str, List[str]]] = dict(payload.selected_scopes_by_repo or {})
    for rid in repo_ids:
        r_obj = db.get(Repository, rid)
        if not r_obj:
            continue
        r_key = str(rid)
        if r_key not in scopes_by_repo and isinstance(r_obj.extra_config, dict):
            sc_comm = list(r_obj.extra_config.get("selected_community_external_ids") or [])
            sc_coll = list(r_obj.extra_config.get("selected_collection_external_ids") or [])
            if sc_comm or sc_coll:
                scopes_by_repo[r_key] = {
                    "community_external_ids": sc_comm,
                    "collection_external_ids": sc_coll,
                }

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
        progress_snapshot={"selected_scopes_by_repo": scopes_by_repo} if scopes_by_repo else {},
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
