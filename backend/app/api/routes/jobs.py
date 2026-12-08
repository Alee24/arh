from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.security import SecurityError, validate_output_directory
from backend.app.db.session import get_db
from backend.app.models.models import DocumentFile, DownloadAttempt, HarvestingJob, Repository, User
from backend.app.schemas.schemas import CreateHarvestJobRequest, EstimateExtractionRequest
from backend.app.services.corpus_pipeline import cleanup_abandoned_temp_files
from workers.tasks import dispatch_harvest_job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _serialize_job(j: HarvestingJob) -> Dict[str, Any]:
    remaining = max(j.total_eligible - (j.downloads_completed + j.downloads_failed + j.duplicates_skipped), 0)
    return {
        "id": j.id,
        "repository_id": j.repository_id,
        "repository_name": j.repository.name if j.repository else None,
        "institution_name": j.repository.institution.name if j.repository and j.repository.institution else None,
        "job_type": j.job_type,
        "operating_mode": j.operating_mode or "excerpt_only",
        "status": j.status,
        "celery_task_id": j.celery_task_id,
        "selected_community_ids": j.selected_community_ids,
        "selected_collection_ids": j.selected_collection_ids,
        "selected_submission_ids": j.selected_submission_ids,
        "date_filter_config": j.date_filter_config,
        "format_filter_config": j.format_filter_config,
        "extraction_config": j.extraction_config or {},
        "collection_targets": j.collection_targets or {},
        "shortfall_report": j.shortfall_report or {},
        "output_directory": j.output_directory,
        "concurrency": j.concurrency,
        "rate_limit_rps": j.rate_limit_rps,
        "total_discovered": j.total_discovered,
        "total_eligible": j.total_eligible,
        "downloads_completed": j.downloads_completed,
        "downloads_remaining": remaining,
        "downloads_failed": j.downloads_failed,
        "duplicates_skipped": j.duplicates_skipped,
        "excerpts_extracted": j.excerpts_extracted or 0,
        "excerpts_rejected": j.excerpts_rejected or 0,
        "words_collected": j.words_collected or 0,
        "bytes_transferred": j.bytes_transferred,
        "download_speed_bps": j.download_speed_bps,
        "eta_seconds": j.eta_seconds,
        "current_stage": j.current_stage,
        "current_item": j.current_item,
        "error_summary": j.error_summary,
        "started_at": j.started_at.isoformat() if j.started_at else None,
        "paused_at": j.paused_at.isoformat() if j.paused_at else None,
        "completed_at": j.completed_at.isoformat() if j.completed_at else None,
        "created_at": j.created_at.isoformat(),
        "updated_at": j.updated_at.isoformat(),
    }


@router.get("")
def list_jobs(
    status_filter: Optional[str] = None,
    repository_id: Optional[int] = None,
    limit: int = 50,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    q = db.query(HarvestingJob)
    if status_filter:
        q = q.filter(HarvestingJob.status == status_filter)
    if repository_id:
        q = q.filter(HarvestingJob.repository_id == repository_id)
    jobs = q.order_by(HarvestingJob.created_at.desc()).limit(min(limit, 200)).all()
    return [_serialize_job(j) for j in jobs]


@router.post("/estimate")
def estimate_extraction_yield(
    payload: EstimateExtractionRequest,
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Estimate expected dataset rows and word counts for a given extraction configuration (Section 18)."""
    lengths = sorted({int(x) for x in payload.word_lengths if int(x) >= 20}) or [250]
    effective_docs = max(1, int(round(payload.target_documents * payload.estimated_yield_rate)))
    per_length_rows = effective_docs * payload.excerpts_per_document
    total_rows = per_length_rows * len(lengths)
    total_words = sum(per_length_rows * L for L in lengths)
    return {
        "target_documents": payload.target_documents,
        "estimated_eligible_documents": effective_docs,
        "word_lengths": lengths,
        "excerpts_per_document": payload.excerpts_per_document,
        "estimated_dataset_rows": total_rows,
        "estimated_total_words": total_words,
        "breakdown_by_length": [
            {"word_length": L, "estimated_rows": per_length_rows, "estimated_words": per_length_rows * L}
            for L in lengths
        ],
    }


@router.post("/cleanup-temp")
def cleanup_temp_files_endpoint(
    force_all: bool = False,
    _user: User = Depends(require_roles("admin", "researcher")),
) -> Dict[str, Any]:
    return cleanup_abandoned_temp_files(force_all=force_all)


@router.get("/{job_id}")
def get_job(
    job_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = db.get(HarvestingJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Harvesting job not found.")
    return _serialize_job(job)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_harvest_job(
    payload: CreateHarvestJobRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    repo = db.get(Repository, payload.repository_id)
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    if payload.output_directory:
        try:
            validate_output_directory(payload.output_directory)
        except SecurityError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    job = HarvestingJob(
        repository_id=repo.id,
        created_by_user_id=user.id,
        job_type=payload.job_type,
        operating_mode=payload.operating_mode,
        status="queued",
        selected_community_ids=payload.selected_community_ids,
        selected_collection_ids=payload.selected_collection_ids,
        selected_submission_ids=payload.selected_submission_ids,
        date_filter_config=payload.date_filter_config.model_dump(),
        format_filter_config={
            "formats": [f.lower().lstrip(".") for f in payload.allowed_formats] or repo.allowed_formats,
            "include_supplementary": payload.include_supplementary,
            "exclude_incompatible_licenses": payload.exclude_incompatible_licenses,
            "max_items": payload.max_items,
        },
        extraction_config=payload.extraction_config.model_dump(),
        collection_targets=payload.collection_targets.model_dump(exclude_none=True),
        output_directory=payload.output_directory or repo.output_directory,
        concurrency=payload.concurrency or repo.concurrency_limit,
        rate_limit_rps=payload.rate_limit_rps or repo.rate_limit_rps,
        current_stage="queued",
    )
    db.add(job)
    db.flush()
    record_audit_log(
        db,
        user_id=user.id,
        action="job.created",
        resource_type="harvesting_job",
        resource_id=str(job.id),
        request=request,
        details={"repository_id": repo.id, "job_type": job.job_type},
    )
    db.commit()

    task_id = dispatch_harvest_job(job.id)
    job.celery_task_id = task_id
    db.commit()
    db.refresh(job)
    return _serialize_job(job)


@router.post("/{job_id}/pause")
def pause_job(
    job_id: int,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = db.get(HarvestingJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status not in {"queued", "running"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot pause job in status '{job.status}'.")
    job.status = "paused"
    job.paused_at = datetime.now(timezone.utc)
    job.current_stage = "paused"
    record_audit_log(db, user_id=user.id, action="job.paused", resource_type="harvesting_job", resource_id=str(job.id), request=request)
    db.commit()
    return _serialize_job(job)


@router.post("/{job_id}/resume")
def resume_job(
    job_id: int,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = db.get(HarvestingJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status not in {"paused", "failed"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot resume job in status '{job.status}'.")
    job.status = "queued"
    job.paused_at = None
    job.error_summary = None
    job.current_stage = "resuming"
    record_audit_log(db, user_id=user.id, action="job.resumed", resource_type="harvesting_job", resource_id=str(job.id), request=request)
    db.commit()
    task_id = dispatch_harvest_job(job.id, skip_discovery=bool((job.checkpoint_data or {}).get("discovery_done")))
    job.celery_task_id = task_id
    db.commit()
    db.refresh(job)
    return _serialize_job(job)


@router.post("/{job_id}/cancel")
def cancel_job(
    job_id: int,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = db.get(HarvestingJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status in {"completed", "cancelled"}:
        return _serialize_job(job)
    job.status = "cancelled"
    job.current_stage = "cancelled"
    job.completed_at = datetime.now(timezone.utc)
    record_audit_log(db, user_id=user.id, action="job.cancelled", resource_type="harvesting_job", resource_id=str(job.id), request=request)
    db.commit()
    return _serialize_job(job)


@router.post("/{job_id}/retry-failed")
def retry_failed_downloads(
    job_id: int,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = db.get(HarvestingJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")

    failed_attempts = (
        db.query(DownloadAttempt.document_file_id)
        .filter(DownloadAttempt.job_id == job_id, DownloadAttempt.status == "failed")
        .distinct()
        .all()
    )
    failed_file_ids = [r[0] for r in failed_attempts]
    if failed_file_ids:
        db.query(DocumentFile).filter(DocumentFile.id.in_(failed_file_ids)).update(
            {DocumentFile.download_status: "pending", DocumentFile.last_error: None},
            synchronize_session=False,
        )

    job.status = "queued"
    job.downloads_failed = 0
    job.error_summary = None
    job.current_stage = "retrying_failed"
    job.completed_at = None
    record_audit_log(
        db,
        user_id=user.id,
        action="job.retry_failed",
        resource_type="harvesting_job",
        resource_id=str(job.id),
        request=request,
        details={"retried_file_count": len(failed_file_ids)},
    )
    db.commit()
    task_id = dispatch_harvest_job(job.id, skip_discovery=True)
    job.celery_task_id = task_id
    db.commit()
    db.refresh(job)
    return _serialize_job(job)


@router.get("/{job_id}/attempts")
def get_job_attempts(
    job_id: int,
    only_failed: bool = False,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    q = db.query(DownloadAttempt).filter(DownloadAttempt.job_id == job_id)
    if only_failed:
        q = q.filter(DownloadAttempt.status == "failed")
    attempts = q.order_by(DownloadAttempt.started_at.desc()).limit(500).all()
    return [
        {
            "id": a.id,
            "job_id": a.job_id,
            "document_file_id": a.document_file_id,
            "filename": a.document_file.original_filename if a.document_file else None,
            "download_url": a.document_file.download_url if a.document_file else None,
            "attempt_number": a.attempt_number,
            "status": a.status,
            "http_status": a.http_status,
            "bytes_downloaded": a.bytes_downloaded,
            "duration_ms": a.duration_ms,
            "resumed_from_byte": a.resumed_from_byte,
            "error_type": a.error_type,
            "error_message": a.error_message,
            "started_at": a.started_at.isoformat(),
            "completed_at": a.completed_at.isoformat() if a.completed_at else None,
        }
        for a in attempts
    ]
