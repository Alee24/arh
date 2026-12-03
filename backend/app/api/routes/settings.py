from __future__ import annotations

import shutil
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.logging_config import read_recent_logs
from backend.app.db.session import get_db
from backend.app.models.models import ApplicationSetting, AuditLog, User
from backend.app.schemas.schemas import UpdateSettingsRequest
from repository_adapters.registry import list_supported_adapters

router = APIRouter(tags=["settings"])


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
