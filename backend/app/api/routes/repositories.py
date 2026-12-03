from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List
from urllib.parse import urlparse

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
    Repository,
    User,
)
from backend.app.schemas.schemas import (
    CreateRepositoryRequest,
    PreviewEligibleRequest,
    ProbeRepositoryRequest,
    UpdateRepositoryRequest,
)
from backend.app.services.discovery_service import (
    discover_repository_full,
    filter_eligible_files,
    get_or_create_institution,
    persist_hierarchy,
    probe_and_preview_repository,
    upsert_submission,
)
from backend.app.services.export_service import serialize_submission_metadata
from repository_adapters.base import (
    DiscoveredCollection,
    DiscoveredCommunity,
    HierarchyDiscoveryResult,
)

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


def _serialize_repo(repo: Repository, db: Session) -> Dict[str, Any]:
    sub_count = db.query(func.count(AcademicSubmission.id)).filter(AcademicSubmission.repository_id == repo.id).scalar() or 0
    doc_count = db.query(func.count(DocumentFile.id)).filter(DocumentFile.repository_id == repo.id, DocumentFile.download_status == "completed").scalar() or 0
    comm_count = db.query(func.count(Community.id)).filter(Community.repository_id == repo.id).scalar() or 0
    coll_count = db.query(func.count(Collection.id)).filter(Collection.repository_id == repo.id).scalar() or 0
    return {
        "id": repo.id,
        "name": repo.name,
        "institution_id": repo.institution_id,
        "institution_name": repo.institution.name if repo.institution else None,
        "base_url": repo.base_url,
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
        },
        "created_at": repo.created_at.isoformat(),
    }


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

    inst = get_or_create_institution(db, inst_display, website_url=base_url)

    repo = Repository(
        institution_id=inst.id,
        name=repo_display,
        base_url=base_url,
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
    max_items: int = 200,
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
