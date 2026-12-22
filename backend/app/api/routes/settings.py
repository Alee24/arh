from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.logging_config import read_recent_logs
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    ApplicationSetting,
    AuditLog,
    Author,
    AuthorPseudonymKey,
    Collection,
    Community,
    DatasetLabel,
    DatasetMembership,
    DateMetadata,
    DetectorResult,
    DocumentFile,
    DocumentSection,
    DownloadAttempt,
    ExcerptRevision,
    ExtractedExcerpt,
    HarvestCampaign,
    HarvestQuota,
    HarvestingJob,
    Institution,
    ProcessingJob,
    ProvenanceAudit,
    Repository,
    ResearchDataset,
    SubmissionAuthor,
    ThesisAnalyticsRun,
    User,
)
from backend.app.schemas.schemas import UpdateSettingsRequest
from repository_adapters.registry import list_supported_adapters

router = APIRouter(tags=["settings"])


class WipeAllDataRequest(BaseModel):
    confirmation: str
    delete_repositories: bool = False
    delete_disk_files: bool = True
    keep_hf_model_cache: bool = True


@router.get("/api/health")
def health_check(db: Session = Depends(get_db)) -> Dict[str, Any]:
    db.execute(text("SELECT 1"))
    settings = get_settings()
    settings.ensure_directories()
    usage = shutil.disk_usage(settings.data_dir)
    return {
        "status": "healthy",
        "version": settings.app_version,
        "environment": settings.arh_env,
        "disk_free_mb": int(usage.free // (1024 * 1024)),
    }


@router.get("/api/settings")
def get_application_settings(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    settings = get_settings()
    stored = {row.key: row.value for row in db.query(ApplicationSetting).all()}
    usage = shutil.disk_usage(settings.data_dir)
    defaults = {
        "storage": {
            "data_dir": str(settings.data_dir),
            "logs_dir": str(settings.logs_dir),
            "max_file_size_mb": settings.max_file_size_mb,
            "min_free_disk_mb": settings.min_free_disk_mb,
            "free_mb": int(usage.free // (1024 * 1024)),
            "total_mb": int(usage.total // (1024 * 1024)),
        },
        "network": {
            "user_agent": settings.user_agent,
            "default_concurrency": settings.default_concurrency,
            "default_rate_limit_rps": settings.default_rate_limit_rps,
            "request_timeout_seconds": settings.request_timeout_seconds,
            "download_timeout_seconds": settings.download_timeout_seconds,
            "max_retries": settings.max_retries,
            "respect_robots_txt": settings.respect_robots_txt,
        },
        "processing": {
            "enable_ocr": settings.enable_ocr,
            "tesseract_cmd": settings.tesseract_cmd,
        },
        "backup": {
            "backup_script": "scripts/backup.sh",
            "restore_script": "scripts/restore.sh",
            "recommended_schedule": "Daily pg_dump + rsync of datasets volume",
        },
    }
    for k, v in stored.items():
        if k in defaults and isinstance(defaults[k], dict) and isinstance(v, dict):
            defaults[k].update(v)
        else:
            defaults[k] = v
    return {"settings": defaults, "adapters": list_supported_adapters()}


@router.put("/api/settings")
def update_application_settings(
    payload: UpdateSettingsRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    for key, val in payload.settings.items():
        row = db.query(ApplicationSetting).filter(ApplicationSetting.key == key).first()
        if not row:
            db.add(
                ApplicationSetting(
                    key=key,
                    value=val,
                    category=key,
                    updated_by_user_id=admin.id,
                )
            )
        else:
            row.value = val
            row.updated_by_user_id = admin.id
    record_audit_log(
        db,
        user_id=admin.id,
        action="settings.updated",
        resource_type="application_settings",
        request=request,
        details={"keys": list(payload.settings.keys())},
    )
    db.commit()
    return get_application_settings(admin, db)


@router.get("/api/settings/logs")
def get_application_logs(
    limit: int = 200,
    level: Optional[str] = None,
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"entries": read_recent_logs(limit=min(limit, 1000), level=level)}


@router.get("/api/settings/audit-logs")
def get_audit_logs(
    limit: int = 100,
    _user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    rows = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(min(limit, 500)).all()
    return [
        {
            "id": r.id,
            "user_id": r.user_id,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "ip_address": r.ip_address,
            "details": r.details,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/api/settings/wipe-all-data")
def wipe_all_harvested_data(
    payload: WipeAllDataRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Danger Zone: Permanently wipe all harvested documents, submissions, excerpts,
    campaigns, analytics runs, dataset builds, and downloaded files on disk so the
    researcher can start afresh while preserving user login accounts, application
    settings, and (optionally) HuggingFace model caches & registered repositories."""
    if (payload.confirmation or "").strip().upper() != "WIPE ALL DATA":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Confirmation required: type "WIPE ALL DATA" exactly to confirm.',
        )

    # Best-effort purge of queued Celery tasks (only when Redis broker is reachable within 1s)
    try:
        import os
        import redis

        if os.getenv("CELERY_TASK_ALWAYS_EAGER", "").lower() != "true":
            r_chk = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, socket_timeout=1)
            r_chk.ping()
            from workers.celery_app import celery_app

            celery_app.control.purge()
    except Exception:
        pass

    # Delete tables in strict foreign-key dependency order (preserving users & application_settings)
    deletion_order = [
        ("detector_results", DetectorResult),
        ("excerpt_revisions", ExcerptRevision),
        ("dataset_membership", DatasetMembership),
        ("dataset_labels", DatasetLabel),
        ("extracted_excerpts", ExtractedExcerpt),
        ("document_sections", DocumentSection),
        ("download_attempts", DownloadAttempt),
        ("provenance_audits", ProvenanceAudit),
        ("date_metadata", DateMetadata),
        ("submission_authors", SubmissionAuthor),
        ("document_files", DocumentFile),
        ("academic_submissions", AcademicSubmission),
        ("authors", Author),
        ("author_pseudonym_keys", AuthorPseudonymKey),
        ("harvest_quotas", HarvestQuota),
        ("harvest_campaigns", HarvestCampaign),
        ("harvesting_jobs", HarvestingJob),
        ("processing_jobs", ProcessingJob),
        ("research_datasets", ResearchDataset),
        ("thesis_analytics_runs", ThesisAnalyticsRun),
    ]
    if payload.delete_repositories:
        deletion_order.extend([
            ("collections", Collection),
            ("communities", Community),
            ("repositories", Repository),
            ("institutions", Institution),
        ])

    deleted_counts: Dict[str, int] = {}
    for tbl_name, model_cls in deletion_order:
        cnt = db.query(model_cls).delete(synchronize_session=False)
        deleted_counts[tbl_name] = int(cnt or 0)

    if not payload.delete_repositories:
        # Reset sync timestamps on kept repositories so they can be harvested cleanly again
        for repo in db.query(Repository).all():
            repo.last_synced_at = None
            repo.sync_checkpoint = None

    # Clear disk files inside data_dir while preserving hf_models_cache (unless explicitly opted out)
    freed_bytes = 0
    removed_paths = 0
    if payload.delete_disk_files:
        settings = get_settings()
        data_root = settings.data_dir.resolve()
        preserved_dirs = {"hf_models_cache"} if payload.keep_hf_model_cache else set()
        if data_root.exists():
            for child in data_root.iterdir():
                if child.name in preserved_dirs:
                    continue
                try:
                    if child.is_file() or child.is_symlink():
                        freed_bytes += child.stat().st_size if child.is_file() else 0
                        child.unlink(missing_ok=True)
                        removed_paths += 1
                    elif child.is_dir():
                        for fp in child.rglob("*"):
                            if fp.is_file():
                                try:
                                    freed_bytes += fp.stat().st_size
                                except OSError:
                                    pass
                        shutil.rmtree(child, ignore_errors=True)
                        removed_paths += 1
                except Exception:
                    continue
        settings.ensure_directories()

    # Best-effort clear of Redis job progress & download ticket keys
    try:
        import redis

        r = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, socket_timeout=2)
        for pat in ("arh:doc_feat_job:*", "arh:ai_scan_job:*", "arh:dl_ticket:*"):
            keys = list(r.scan_iter(pat))
            if keys:
                r.delete(*keys)
    except Exception:
        pass

    record_audit_log(
        db,
        user_id=admin.id,
        action="system.wiped_all_data",
        resource_type="system",
        request=request,
        details={
            "delete_repositories": payload.delete_repositories,
            "delete_disk_files": payload.delete_disk_files,
            "keep_hf_model_cache": payload.keep_hf_model_cache,
            "deleted_counts": deleted_counts,
            "freed_bytes": freed_bytes,
        },
    )
    db.commit()

    return {
        "status": "wiped",
        "deleted_counts": deleted_counts,
        "total_rows_deleted": sum(deleted_counts.values()),
        "removed_disk_entries": removed_paths,
        "freed_bytes": freed_bytes,
        "repositories_preserved": not payload.delete_repositories,
        "hf_model_cache_preserved": payload.keep_hf_model_cache,
    }
