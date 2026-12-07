from __future__ import annotations

import shutil
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user
from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DocumentFile,
    HarvestingJob,
    Institution,
    Repository,
    ResearchDataset,
    User,
)
from repository_adapters.base import ACADEMIC_DOCUMENT_FORMATS

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary")
def dashboard_summary(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    settings.ensure_directories()
    usage = shutil.disk_usage(settings.data_dir)

    repo_count = db.query(func.count(Repository.id)).scalar() or 0
    sub_count = db.query(func.count(AcademicSubmission.id)).scalar() or 0
    eligible_count = (
        db.query(func.count(DocumentFile.id))
        .filter(
            DocumentFile.is_supplementary == False,  # noqa: E712
            DocumentFile.detected_format.in_(ACADEMIC_DOCUMENT_FORMATS),
        )
        .scalar()
        or 0
    )
    downloaded_count = (
        db.query(func.count(DocumentFile.id))
        .filter(
            DocumentFile.download_status == "completed",
            DocumentFile.is_supplementary == False,  # noqa: E712
            DocumentFile.detected_format.in_(ACADEMIC_DOCUMENT_FORMATS),
        )
        .scalar()
        or 0
    )
    failed_count = (
        db.query(func.count(DocumentFile.id))
        .filter(DocumentFile.download_status == "failed")
        .scalar()
        or 0
    )
    dup_count = (
        db.query(func.count(DocumentFile.id))
        .filter(DocumentFile.is_duplicate == True)  # noqa: E712
        .scalar()
        or 0
    )
    storage_bytes = (
        db.query(func.coalesce(func.sum(DocumentFile.file_size_bytes), 0))
        .filter(DocumentFile.download_status == "completed")
        .scalar()
        or 0
    )
    active_jobs_count = (
        db.query(func.count(HarvestingJob.id))
        .filter(HarvestingJob.status.in_(["queued", "running", "paused"]))
        .scalar()
        or 0
    )
    dataset_count = db.query(func.count(ResearchDataset.id)).scalar() or 0

    # Documents by publication year (actual academic documents only)
    year_rows = (
        db.query(DateMetadata.year, func.count(DocumentFile.id))
        .join(AcademicSubmission, AcademicSubmission.id == DateMetadata.submission_id)
        .join(DocumentFile, DocumentFile.submission_id == AcademicSubmission.id)
        .filter(
            DateMetadata.date_role == "publication",
            DateMetadata.year.isnot(None),
            DocumentFile.is_supplementary == False,  # noqa: E712
            DocumentFile.detected_format.in_(ACADEMIC_DOCUMENT_FORMATS),
        )
        .group_by(DateMetadata.year)
        .order_by(DateMetadata.year.asc())
        .all()
    )
    docs_by_year = [{"year": str(y), "count": int(c)} for y, c in year_rows]

    # Documents by institution (actual academic documents only)
    inst_rows = (
        db.query(Institution.name, func.count(DocumentFile.id))
        .join(Repository, Repository.institution_id == Institution.id)
        .join(DocumentFile, DocumentFile.repository_id == Repository.id)
        .filter(
            DocumentFile.is_supplementary == False,  # noqa: E712
            DocumentFile.detected_format.in_(ACADEMIC_DOCUMENT_FORMATS),
        )
        .group_by(Institution.name)
        .order_by(func.count(DocumentFile.id).desc())
        .limit(12)
        .all()
    )
    docs_by_institution = [{"institution": name, "count": int(c)} for name, c in inst_rows]

    # Documents by format (actual academic documents only)
    fmt_rows = (
        db.query(func.coalesce(DocumentFile.detected_format, "unknown"), func.count(DocumentFile.id))
        .filter(
            DocumentFile.is_supplementary == False,  # noqa: E712
            DocumentFile.detected_format.in_(ACADEMIC_DOCUMENT_FORMATS),
        )
        .group_by(func.coalesce(DocumentFile.detected_format, "unknown"))
        .order_by(func.count(DocumentFile.id).desc())
        .all()
    )
    docs_by_format = [{"format": str(fmt).upper(), "count": int(c)} for fmt, c in fmt_rows]

    # Active and recent jobs
    recent_jobs = (
        db.query(HarvestingJob)
        .order_by(HarvestingJob.created_at.desc())
        .limit(8)
        .all()
    )
    active_jobs = [
        {
            "id": j.id,
            "repository_id": j.repository_id,
            "repository_name": j.repository.name if j.repository else "Unknown",
            "job_type": j.job_type,
            "status": j.status,
            "total_discovered": j.total_discovered,
            "total_eligible": j.total_eligible,
            "downloads_completed": j.downloads_completed,
            "downloads_failed": j.downloads_failed,
            "duplicates_skipped": j.duplicates_skipped,
            "bytes_transferred": j.bytes_transferred,
            "download_speed_bps": j.download_speed_bps,
            "eta_seconds": j.eta_seconds,
            "current_stage": j.current_stage,
            "current_item": j.current_item,
            "created_at": j.created_at.isoformat(),
        }
        for j in recent_jobs
    ]

    return {
        "metrics": {
            "registered_repositories": int(repo_count),
            "discovered_submissions": int(sub_count),
            "eligible_documents": int(eligible_count),
            "downloaded_documents": int(downloaded_count),
            "failed_downloads": int(failed_count),
            "duplicate_documents": int(dup_count),
            "total_storage_bytes": int(storage_bytes),
            "active_harvesting_jobs": int(active_jobs_count),
            "research_datasets": int(dataset_count),
        },
        "disk": {
            "data_dir": str(settings.data_dir),
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
        },
        "documents_by_year": docs_by_year,
        "documents_by_institution": docs_by_institution,
        "documents_by_format": docs_by_format,
        "recent_jobs": active_jobs,
    }
