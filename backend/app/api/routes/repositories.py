from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.security import SecurityError, validate_output_directory, validate_url
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    Collection,
    Community,
    DocumentFile,
    ExtractedExcerpt,
    HarvestingJob,
    Repository,
    User,
)
from backend.app.schemas.schemas import (
    BatchRepositoriesRequest,
    CreateRepositoryRequest,
    PreviewEligibleRequest,
    ProbeRepositoryRequest,
    UpdateRepositoryRequest,
)
from workers.tasks import dispatch_harvest_job
from backend.app.services.discovery_service import (
    discover_repository_full,
    filter_eligible_files,
    get_or_create_institution,
    persist_hierarchy,
    probe_and_preview_repository,
    upsert_submission,
)
from backend.app.services.export_service import serialize_submission_metadata
from backend.app.services.thesis_guardrails import (
    normalize_base_url,
    resolve_canonical_institution,
)
from repository_adapters.base import (
    DiscoveredCollection,
    DiscoveredCommunity,
    HierarchyDiscoveryResult,
)

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


def _serialize_repo(repo: Repository, db: Session) -> Dict[str, Any]:
    sub_count = db.query(func.count(AcademicSubmission.id)).filter(AcademicSubmission.repository_id == repo.id).scalar() or 0
    doc_count = (
        db.query(func.count(DocumentFile.id))
        .filter(
            DocumentFile.repository_id == repo.id,
            DocumentFile.download_status == "completed",
            DocumentFile.local_path.isnot(None),
            DocumentFile.is_supplementary == False,  # noqa: E712
        )
        .scalar()
        or 0
    )
    excerpt_count = (
        db.query(func.count(ExtractedExcerpt.id))
        .filter(
            ExtractedExcerpt.repository_id == repo.id,
            ExtractedExcerpt.validation_status == "accepted",
        )
        .scalar()
        or 0
    )
    words_count = (
        db.query(func.coalesce(func.sum(ExtractedExcerpt.actual_word_count), 0))
        .filter(
            ExtractedExcerpt.repository_id == repo.id,
            ExtractedExcerpt.validation_status == "accepted",
        )
        .scalar()
        or 0
    )
    comm_count = db.query(func.count(Community.id)).filter(Community.repository_id == repo.id).scalar() or 0
    coll_count = db.query(func.count(Collection.id)).filter(Collection.repository_id == repo.id).scalar() or 0
    return {
        "id": repo.id,
        "name": repo.name,
        "institution_id": repo.institution_id,
        "institution_name": repo.institution_canonical or (repo.institution.canonical_name if repo.institution and repo.institution.canonical_name else None) or (repo.institution.name if repo.institution else None),
        "institution_canonical": repo.institution_canonical or resolve_canonical_institution(base_url=repo.base_url, fallback_name=repo.institution.name if repo.institution else repo.name),
        "base_url": repo.base_url,
        "normalized_base_url": repo.normalized_base_url or normalize_base_url(repo.base_url),
        "entry_url": repo.entry_url,
        "scope_type": repo.scope_type,
        "platform_type": repo.platform_type,
        "discovery_strategy": repo.discovery_strategy,
        "api_base_url": repo.api_base_url,
        "oai_pmh_url": repo.oai_pmh_url,
        "robots_policy": repo.robots_policy,
        "concurrency_limit": repo.concurrency_limit,
        "rate_limit_rps": repo.rate_limit_rps,
        "output_directory": repo.output_directory,
        "allowed_formats": repo.allowed_formats,
        "include_supplementary": repo.include_supplementary,
        "respect_robots_txt": repo.respect_robots_txt,
        "last_discovered_at": repo.last_discovered_at.isoformat() if repo.last_discovered_at else None,
        "last_synced_at": repo.last_synced_at.isoformat() if repo.last_synced_at else None,
        "sync_checkpoint": repo.sync_checkpoint,
        "sync_schedule_cron": repo.sync_schedule_cron,
        "status": repo.status,
        "stats": {
            "communities": int(comm_count),
            "collections": int(coll_count),
            "submissions": int(sub_count),
            "downloaded_files": int(doc_count),
            "extracted_excerpts": int(excerpt_count),
            "collected_words": int(words_count),
        },
        "created_at": repo.created_at.isoformat(),
    }


CURATED_ACADEMIC_REPOSITORIES: List[Dict[str, Any]] = [
    {
        "name": "University of Nairobi Digital Repository",
        "institution": "University of Nairobi",
        "country": "KE",
        "url": "https://erepository.uonbi.ac.ke/",
        "platform_hint": "DSpace",
        "topics": "kenya africa multidisciplinary theses dissertations science medicine law",
    },
    {
        "name": "Kenyatta University Institutional Repository",
        "institution": "Kenyatta University",
        "country": "KE",
        "url": "https://ir-library.ku.ac.ke/",
        "platform_hint": "DSpace",
        "topics": "kenya africa education health agriculture humanities theses dissertations",
    },
    {
        "name": "JKUAT Digital Repository",
        "institution": "Jomo Kenyatta University of Agriculture and Technology",
        "country": "KE",
        "url": "https://ir.jkuat.ac.ke/",
        "platform_hint": "DSpace",
        "topics": "kenya africa engineering computer science agriculture technology theses",
    },
    {
        "name": "Strathmore University SU+ Repository",
        "institution": "Strathmore University",
        "country": "KE",
        "url": "https://su-plus.strathmore.edu/",
        "platform_hint": "DSpace",
        "topics": "kenya africa business computing law finance ethics theses",
    },
    {
        "name": "Moi University Institutional Repository",
        "institution": "Moi University",
        "country": "KE",
        "url": "http://ir.mu.ac.ke:8080/",
        "platform_hint": "DSpace",
        "topics": "kenya africa medicine information science engineering education theses",
    },
    {
        "name": "Maseno University Institutional Repository",
        "institution": "Maseno University",
        "country": "KE",
        "url": "https://repository.maseno.ac.ke/",
        "platform_hint": "DSpace",
        "topics": "kenya africa health science education business computing theses",
    },
    {
        "name": "Rongo University Institutional Repository",
        "institution": "Rongo University",
        "country": "KE",
        "url": "https://repository.rongovarsity.ac.ke/",
        "platform_hint": "DSpace",
        "topics": "kenya africa information science education humanities business theses",
    },
    {
        "name": "Egerton University Institutional Repository",
        "institution": "Egerton University",
        "country": "KE",
        "url": "http://ir-library.egerton.ac.ke/",
        "platform_hint": "DSpace",
        "topics": "kenya africa agriculture natural resources veterinary science theses",
    },
    {
        "name": "Makerere University Institutional Repository",
        "institution": "Makerere University",
        "country": "UG",
        "url": "http://makir.mak.ac.ug/",
        "platform_hint": "DSpace",
        "topics": "uganda east africa medicine public health computing agriculture theses",
    },
    {
        "name": "University of Cape Town OpenUCT",
        "institution": "University of Cape Town",
        "country": "ZA",
        "url": "https://open.uct.ac.za/",
        "platform_hint": "DSpace",
        "topics": "south africa science engineering humanities health climate theses",
    },
    {
        "name": "University of Pretoria UPSpace",
        "institution": "University of Pretoria",
        "country": "ZA",
        "url": "https://repository.up.ac.za/",
        "platform_hint": "DSpace",
        "topics": "south africa engineering veterinary medicine economics law theses",
    },
    {
        "name": "MIT DSpace Repository",
        "institution": "Massachusetts Institute of Technology",
        "country": "US",
        "url": "https://dspace.mit.edu/",
        "platform_hint": "DSpace",
        "topics": "usa computer science ai engineering physics economics theses",
    },
    {
        "name": "Harvard DASH Repository",
        "institution": "Harvard University",
        "country": "US",
        "url": "https://dash.harvard.edu/",
        "platform_hint": "DSpace",
        "topics": "usa multidisciplinary science law medicine humanities dissertations",
    },
    {
        "name": "University of Cambridge Apollo",
        "institution": "University of Cambridge",
        "country": "GB",
        "url": "https://www.repository.cam.ac.uk/",
        "platform_hint": "DSpace",
        "topics": "uk europe science engineering mathematics medicine humanities theses",
    },
    {
        "name": "University of Oxford ORA",
        "institution": "University of Oxford",
        "country": "GB",
        "url": "https://ora.ox.ac.uk/",
        "platform_hint": "Custom / OAI-PMH",
        "topics": "uk europe multidisciplinary science social sciences theses",
    },
    {
        "name": "Zenodo Open Research Repository",
        "institution": "CERN / OpenAIRE",
        "country": "CH",
        "url": "https://zenodo.org/",
        "platform_hint": "InvenioRDM",
        "topics": "global open access research papers datasets theses software",
    },
]


@router.get("/directory-search")
def search_repository_directory(
    q: str = "",
    limit: int = 12,
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Search global & institutional open-access academic repositories (curated + OpenAlex directory)
    and return verified direct repository links that can be registered and harvested."""
    query = (q or "").strip()
    limit = max(1, min(limit, 25))
    results: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add_result(item: Dict[str, Any]) -> None:
        raw_url = (item.get("url") or "").strip()
        if not raw_url.startswith(("http://", "https://")):
            return
        norm_url = raw_url.rstrip("/").lower()
        if norm_url in seen_urls:
            return
        seen_urls.add(norm_url)
        results.append(item)

    tokens = [t for t in query.lower().split() if t]
    for entry in CURATED_ACADEMIC_REPOSITORIES:
        haystack = " ".join(
            [entry["name"], entry["institution"], entry["country"], entry["platform_hint"], entry["topics"], entry["url"]]
        ).lower()
        if not tokens or all(tok in haystack for tok in tokens):
            _add_result(
                {
                    "name": entry["name"],
                    "institution": entry["institution"],
                    "country": entry["country"],
                    "url": entry["url"],
                    "platform_hint": entry["platform_hint"],
                    "works_count": None,
                    "source": "curated",
                }
            )

    if query and len(results) < limit:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                resp = client.get(
                    "https://api.openalex.org/sources",
                    params={
                        "search": query,
                        "filter": "type:repository",
                        "per-page": min(25, limit * 2),
                    },
                    headers={"User-Agent": "ARH-Academic-Repository-Harvester/1.0"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    for src in data.get("results") or []:
                        homepage = (src.get("homepage_url") or "").strip()
                        if not homepage.startswith(("http://", "https://")):
                            continue
                        _add_result(
                            {
                                "name": src.get("display_name") or homepage,
                                "institution": src.get("host_organization_name") or src.get("display_name") or "",
                                "country": src.get("country_code") or "",
                                "url": homepage,
                                "platform_hint": "Open Repository",
                                "works_count": src.get("works_count"),
                                "source": "openalex",
                            }
                        )
                        if len(results) >= limit:
                            break
        except Exception:
            pass

    return {"query": query, "count": len(results[:limit]), "results": results[:limit]}


@router.post("/probe")
def probe_repository(
    payload: ProbeRepositoryRequest,
    _user: User = Depends(require_roles("admin", "researcher")),
) -> dict:
    try:
        validated_url = validate_url(payload.url)
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    detection, hierarchy = probe_and_preview_repository(
        validated_url,
        respect_robots_txt=payload.respect_robots_txt,
        include_hierarchy=payload.include_hierarchy,
    )
    return {
        "detection": asdict(detection),
        "hierarchy": {
            "communities": [asdict(c) for c in (hierarchy.communities if hierarchy else [])],
            "collections": [asdict(c) for c in (hierarchy.collections if hierarchy else [])],
            "direct_submissions": [
                {
                    "external_id": s.external_id,
                    "title": s.title,
                    "submission_url": s.submission_url,
                    "authors": s.authors,
                    "files_count": len(s.files),
                }
                for s in (hierarchy.direct_submissions if hierarchy else [])
            ],
            "warnings": hierarchy.warnings if hierarchy else [],
        },
    }


@router.get("")
def list_repositories(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    repos = db.query(Repository).order_by(Repository.created_at.desc()).all()
    return [_serialize_repo(r, db) for r in repos]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_repository(
    payload: CreateRepositoryRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    try:
        validated_url = validate_url(payload.entry_url)
        if payload.output_directory:
            validate_output_directory(payload.output_directory)
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    existing = db.query(Repository).filter(Repository.entry_url == validated_url).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Repository with entry URL '{validated_url}' is already registered (ID {existing.id}).",
        )

    hierarchy = None
    if payload.platform_type and payload.discovered_hierarchy is not None:
        # Reuse the already-probed platform & hierarchy instantly without re-crawling!
        parsed_u = urlparse(validated_url)
        base_url = payload.base_url or f"{parsed_u.scheme}://{parsed_u.netloc}"
        scope_type = payload.scope_type or "repository"
        repo_display = (payload.name or parsed_u.hostname or "Repository").strip()
        inst_display = (payload.institution_name or repo_display).strip()
        platform_type = payload.platform_type
        discovery_strategy = payload.discovery_strategy or "rest_api"
        api_base_url = payload.api_base_url
        oai_pmh_url = payload.oai_pmh_url
        robots_policy = payload.robots_policy or ""

        comms = [
            DiscoveredCommunity(
                external_id=str(c.get("external_id")),
                name=str(c.get("name") or c.get("external_id")),
                parent_external_id=c.get("parent_external_id"),
                handle=c.get("handle"),
                description=c.get("description"),
                url=c.get("url"),
            )
            for c in (payload.discovered_hierarchy.get("communities") or [])
            if c.get("external_id")
        ]
        colls = [
            DiscoveredCollection(
                external_id=str(c.get("external_id")),
                name=str(c.get("name") or c.get("external_id")),
                community_external_id=c.get("community_external_id"),
                handle=c.get("handle"),
                description=c.get("description"),
                url=c.get("url"),
                item_count=int(c.get("item_count") or 0),
            )
            for c in (payload.discovered_hierarchy.get("collections") or [])
            if c.get("external_id")
        ]
        hierarchy = HierarchyDiscoveryResult(communities=comms, collections=colls)
    else:
        detection, hierarchy = probe_and_preview_repository(
            validated_url,
            respect_robots_txt=payload.respect_robots_txt,
            rate_limit_rps=5.0,
            include_hierarchy=payload.run_initial_discovery,
        )
        base_url = detection.base_url
        scope_type = detection.scope_type
        repo_display = (payload.name or detection.repository_name).strip()
        inst_display = (payload.institution_name or detection.institution_name).strip()
        platform_type = payload.platform_type or detection.platform_type
        discovery_strategy = payload.discovery_strategy or detection.discovery_strategy
        api_base_url = payload.api_base_url or detection.api_base_url
        oai_pmh_url = payload.oai_pmh_url or detection.oai_pmh_url
        robots_policy = detection.robots_policy_summary

    inst_canonical = resolve_canonical_institution(base_url=base_url, fallback_name=inst_display)
    norm_base = normalize_base_url(base_url)

    # Deduplicate repository registrations by normalized_base_url for full-repository scope
    if scope_type == "repository":
        dup_repo = (
            db.query(Repository)
            .filter(
                Repository.scope_type == "repository",
                (Repository.normalized_base_url == norm_base) | (Repository.base_url == base_url),
            )
            .first()
        )
        if dup_repo:
            if not dup_repo.institution_canonical:
                dup_repo.institution_canonical = inst_canonical
            if not dup_repo.normalized_base_url:
                dup_repo.normalized_base_url = norm_base
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Repository for '{norm_base}' ({inst_canonical}) is already registered (ID {dup_repo.id}).",
            )

    inst = get_or_create_institution(db, inst_canonical, website_url=base_url)

    repo = Repository(
        institution_id=inst.id,
        institution_canonical=inst_canonical,
        name=repo_display,
        base_url=base_url,
        normalized_base_url=norm_base,
        entry_url=validated_url,
        scope_type=scope_type,
        platform_type=platform_type,
        discovery_strategy=discovery_strategy,
        api_base_url=api_base_url,
        oai_pmh_url=oai_pmh_url,
        robots_policy=robots_policy,
        concurrency_limit=payload.concurrency_limit,
        rate_limit_rps=payload.rate_limit_rps,
        output_directory=payload.output_directory,
        allowed_formats=[f.lower().lstrip(".") for f in payload.allowed_formats] or ["pdf"],
        include_supplementary=payload.include_supplementary,
        respect_robots_txt=payload.respect_robots_txt,
        sync_schedule_cron=payload.sync_schedule_cron,
    )
    db.add(repo)
    db.flush()

    if hierarchy:
        comm_map, coll_map = persist_hierarchy(db, repo, hierarchy)
        for dsub in hierarchy.direct_submissions:
            upsert_submission(db, repo, dsub, comm_map, coll_map)

    record_audit_log(
        db,
        user_id=user.id,
        action="repository.created",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details={"entry_url": repo.entry_url, "platform_type": repo.platform_type},
    )
    db.commit()
    return _serialize_repo(repo, db)


@router.post("/batch", status_code=status.HTTP_201_CREATED)
def batch_register_repositories(
    payload: BatchRepositoriesRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Register multiple university repository URLs in one batch and optionally launch
    harvesting jobs across all of them with shared date filters, excerpt settings, and collection targets (Section 2)."""
    if payload.output_directory:
        try:
            validate_output_directory(payload.output_directory)
        except SecurityError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    created_repos: List[Dict[str, Any]] = []
    reused_repos: List[Dict[str, Any]] = []
    launched_jobs: List[int] = []
    errors: List[Dict[str, str]] = []

    seen_urls: set[str] = set()
    for raw_url in payload.urls:
        clean_url = (raw_url or "").strip()
        if not clean_url or clean_url in seen_urls:
            continue
        seen_urls.add(clean_url)
        try:
            validated_url = validate_url(clean_url)
        except SecurityError as exc:
            errors.append({"url": clean_url, "error": str(exc)})
            continue

        existing = db.query(Repository).filter(Repository.entry_url == validated_url).first()
        if existing:
            repo = existing
            reused_repos.append(_serialize_repo(repo, db))
        else:
            try:
                detection, hierarchy = probe_and_preview_repository(
                    validated_url,
                    respect_robots_txt=payload.respect_robots_txt,
                    rate_limit_rps=min(payload.rate_limit_rps, 10.0),
                    include_hierarchy=True,
                )
            except Exception as exc:
                errors.append({"url": validated_url, "error": str(exc)})
                continue

            inst = get_or_create_institution(db, detection.institution_name, website_url=detection.base_url)
            repo = Repository(
                institution_id=inst.id,
                name=detection.repository_name,
                base_url=detection.base_url,
                entry_url=validated_url,
                scope_type=detection.scope_type,
                platform_type=detection.platform_type,
                discovery_strategy=detection.discovery_strategy,
                api_base_url=detection.api_base_url,
                oai_pmh_url=detection.oai_pmh_url,
                robots_policy=detection.robots_policy_summary,
                concurrency_limit=payload.concurrency_limit,
                rate_limit_rps=payload.rate_limit_rps,
                output_directory=payload.output_directory,
                allowed_formats=[f.lower().lstrip(".") for f in payload.allowed_formats] or ["pdf", "docx"],
                respect_robots_txt=payload.respect_robots_txt,
            )
            db.add(repo)
            db.flush()
            if hierarchy:
                comm_map, coll_map = persist_hierarchy(db, repo, hierarchy)
                for dsub in hierarchy.direct_submissions:
                    upsert_submission(db, repo, dsub, comm_map, coll_map)
            db.commit()
            created_repos.append(_serialize_repo(repo, db))

        if payload.auto_harvest:
            job = HarvestingJob(
                repository_id=repo.id,
                created_by_user_id=user.id,
                job_type="harvest",
                operating_mode=payload.operating_mode,
                status="queued",
                date_filter_config=payload.date_filter_config.model_dump(),
                format_filter_config={
                    "formats": [f.lower().lstrip(".") for f in payload.allowed_formats] or ["pdf", "docx"],
                    "include_supplementary": False,
                    "exclude_incompatible_licenses": False,
                    "max_items": payload.max_items,
                },
                extraction_config=dict(payload.extraction_config or {}),
                collection_targets=payload.collection_targets.model_dump(exclude_none=True),
                output_directory=payload.output_directory or repo.output_directory,
                concurrency=payload.concurrency_limit,
                rate_limit_rps=payload.rate_limit_rps,
                current_stage="queued",
            )
            db.add(job)
            db.commit()
            task_id = dispatch_harvest_job(job.id)
            job.celery_task_id = task_id
            db.commit()
            launched_jobs.append(job.id)

    record_audit_log(
        db,
        user_id=user.id,
        action="repository.batch_registered",
        resource_type="repository",
        request=request,
        details={"created": len(created_repos), "reused": len(reused_repos), "jobs_launched": launched_jobs, "errors": len(errors)},
    )
    db.commit()
    return {
        "created_count": len(created_repos),
        "reused_count": len(reused_repos),
        "jobs_launched": launched_jobs,
        "created_repositories": created_repos,
        "reused_repositories": reused_repos,
        "errors": errors,
    }


@router.get("/{repo_id}")
def get_repository(
    repo_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    return _serialize_repo(repo, db)


@router.patch("/{repo_id}")
def update_repository(
    repo_id: int,
    payload: UpdateRepositoryRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    if payload.output_directory:
        try:
            validate_output_directory(payload.output_directory)
        except SecurityError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    for field, val in payload.model_dump(exclude_unset=True).items():
        setattr(repo, field, val)
    record_audit_log(
        db,
        user_id=user.id,
        action="repository.updated",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
    )
    db.commit()
    return _serialize_repo(repo, db)


@router.delete("/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(
    repo_id: int,
    request: Request,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> None:
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    record_audit_log(
        db,
        user_id=user.id,
        action="repository.deleted",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details={"name": repo.name, "entry_url": repo.entry_url},
    )
    db.delete(repo)
    db.commit()


@router.post("/{repo_id}/discover")
def run_repository_discovery(
    repo_id: int,
    incremental: bool = False,
    max_items: Optional[int] = None,
    request: Request = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    res = discover_repository_full(db, repo, incremental=incremental, max_items=max_items)
    record_audit_log(
        db,
        user_id=user.id,
        action="repository.discovered",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details=res,
    )
    db.commit()
    return res


@router.get("/{repo_id}/hierarchy")
def get_repository_hierarchy(
    repo_id: int,
    include_submissions: bool = True,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    communities = db.query(Community).filter(Community.repository_id == repo_id).order_by(Community.name.asc()).all()
    collections = db.query(Collection).filter(Collection.repository_id == repo_id).order_by(Collection.name.asc()).all()
    submissions = (
        db.query(AcademicSubmission)
        .filter(AcademicSubmission.repository_id == repo_id)
        .order_by(AcademicSubmission.id.desc())
        .limit(500)
        .all()
        if include_submissions
        else []
    )

    subs_by_coll: Dict[int | None, List[Dict[str, Any]]] = {}
    for s in submissions:
        dates = {d.date_role: {"iso": d.normalized_iso, "precision": d.precision, "source": d.source_field} for d in s.dates}
        entry = {
            "id": s.id,
            "external_id": s.external_id,
            "title": s.title,
            "authors": [sa.author.full_name for sa in s.submission_authors if sa.role == "author"],
            "document_type": s.document_type,
            "license_name": s.license_name,
            "rights_compatible_ml": s.rights_compatible_ml,
            "submission_url": s.submission_url,
            "dates": dates,
            "files": [
                {
                    "id": f.id,
                    "original_filename": f.original_filename,
                    "detected_format": f.detected_format,
                    "file_size_bytes": f.file_size_bytes,
                    "download_status": f.download_status,
                    "is_supplementary": f.is_supplementary,
                }
                for f in s.files
            ],
        }
        subs_by_coll.setdefault(s.collection_id, []).append(entry)

    colls_by_comm: Dict[int | None, List[Dict[str, Any]]] = {}
    for col in collections:
        colls_by_comm.setdefault(col.community_id, []).append(
            {
                "id": col.id,
                "external_id": col.external_id,
                "name": col.name,
                "handle": col.handle,
                "url": col.url,
                "item_count": col.item_count or len(subs_by_coll.get(col.id, [])),
                "submissions": subs_by_coll.get(col.id, []),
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

    root_communities: List[Dict[str, Any]] = []
    for cid, node in comm_nodes.items():
        pid = node["parent_community_id"]
        if pid and pid in comm_nodes:
            comm_nodes[pid]["subcommunities"].append(node)
        else:
            root_communities.append(node)

    return {
        "repository": _serialize_repo(repo, db),
        "communities": root_communities,
        "orphan_collections": colls_by_comm.get(None, []),
        "orphan_submissions": subs_by_coll.get(None, []),
    }


@router.post("/{repo_id}/preview-eligible")
def preview_eligible_documents(
    repo_id: int,
    payload: PreviewEligibleRequest,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    subs, files, stats = filter_eligible_files(
        db,
        repo_id,
        selected_community_ids=payload.selected_community_ids or None,
        selected_collection_ids=payload.selected_collection_ids or None,
        selected_submission_ids=payload.selected_submission_ids or None,
        date_filter_config=payload.date_filter.model_dump(),
        allowed_formats=payload.allowed_formats,
        include_supplementary=payload.include_supplementary,
        exclude_incompatible_licenses=payload.exclude_incompatible_licenses,
    )

    sample = [serialize_submission_metadata(f.submission, f) for f in files[:100]]
    return {
        "stats": stats,
        "eligible_files": sample,
        "total_eligible_submissions": len(subs),
        "total_eligible_files": len(files),
    }
