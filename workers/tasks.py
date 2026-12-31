from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, Optional

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import HarvestingJob, Repository
from backend.app.services.ai_scanner_service import run_bulk_internal_ai_scan
from backend.app.services.background_pipeline_service import run_background_pipeline_watchdog
from backend.app.services.corpus_pipeline import cleanup_abandoned_temp_files
from backend.app.services.dataset_service import build_research_dataset
from backend.app.services.document_feature_service import run_bulk_document_feature_extraction
from backend.app.services.download_engine import execute_harvesting_job
from backend.app.services.thesis_campaign_service import execute_thesis_campaign
from workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="workers.tasks.cleanup_temp_files")
def cleanup_temp_files_task() -> Dict[str, Any]:
    return cleanup_abandoned_temp_files(max_age_seconds=3600)


@celery_app.task(name="workers.tasks.background_scan_watchdog")
def background_scan_watchdog_task() -> Dict[str, Any]:
    """Periodic 2-minute watchdog that automatically starts or resumes background
    Feature Extraction and Internal AI Scanning until all downloaded documents finish."""
    return run_background_pipeline_watchdog(allow_dispatch=True)


@celery_app.task(name="workers.tasks.run_harvest_job", bind=True)
def run_harvest_job(self, job_id: int, skip_discovery: bool = False) -> Dict[str, Any]:
    logger.info("Celery task executing harvesting job %s", job_id)
    return execute_harvesting_job(job_id, skip_discovery=skip_discovery)


@celery_app.task(name="workers.tasks.run_dataset_build_job", bind=True)
def run_dataset_build_job(self, dataset_id: int, processing_job_id: Optional[int] = None) -> Dict[str, Any]:
    logger.info("Celery task building research dataset %s", dataset_id)
    return build_research_dataset(dataset_id, processing_job_id=processing_job_id)


@celery_app.task(name="workers.tasks.run_thesis_campaign", bind=True)
def run_thesis_campaign(
    self,
    campaign_id: int,
    max_scan_per_repo: Optional[int] = None,
    polite_delay_seconds: float = 1.5,
) -> Dict[str, Any]:
    logger.info("Celery task executing thesis harvest campaign %s", campaign_id)
    return execute_thesis_campaign(
        campaign_id,
        max_scan_per_repo=max_scan_per_repo,
        polite_delay_seconds=polite_delay_seconds,
    )


@celery_app.task(name="workers.tasks.run_document_feature_extraction", bind=True)
def run_document_feature_extraction(
    self,
    job_id: str,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[list] = None,
    included_only: bool = False,
    force_reextract: bool = False,
    use_spacy: bool = True,
) -> Dict[str, Any]:
    logger.info("Celery task extracting v4.0 thesis features (job_id=%s)", job_id)
    return run_bulk_document_feature_extraction(
        job_id=job_id,
        repository_id=repository_id,
        campaign_id=campaign_id,
        document_ids=document_ids,
        included_only=included_only,
        force_reextract=force_reextract,
        use_spacy=use_spacy,
    )


@celery_app.task(name="workers.tasks.run_internal_ai_scan_job", bind=True)
def run_internal_ai_scan_job(
    self,
    job_id: str,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[list] = None,
    included_only: bool = False,
    force_rescan: bool = False,
    use_neural: bool = True,
) -> Dict[str, Any]:
    logger.info("Celery task running Internal Neural AI Scanner (job_id=%s)", job_id)
    return run_bulk_internal_ai_scan(
        job_id=job_id,
        repository_id=repository_id,
        campaign_id=campaign_id,
        document_ids=document_ids,
        included_only=included_only,
        force_rescan=force_rescan,
        use_neural=use_neural,
    )


@celery_app.task(name="workers.tasks.run_scheduled_syncs")
def run_scheduled_syncs() -> Dict[str, Any]:
    """Trigger incremental harvesting for repositories with sync_schedule_cron configured."""
    triggered = []
    with SessionLocal() as db:
        repos = db.query(Repository).filter(
            Repository.status == "active",
            Repository.sync_schedule_cron.isnot(None),
            Repository.sync_schedule_cron != "",
        ).all()
        for repo in repos:
            job = HarvestingJob(
                repository_id=repo.id,
                job_type="incremental_sync",
                status="queued",
                concurrency=repo.concurrency_limit,
                rate_limit_rps=repo.rate_limit_rps,
                output_directory=repo.output_directory,
                format_filter_config={
                    "formats": repo.allowed_formats,
                    "include_supplementary": repo.include_supplementary,
                },
            )
            db.add(job)
            db.commit()
            dispatch_harvest_job(job.id)
            triggered.append(job.id)
    return {"triggered_jobs": triggered}


def dispatch_harvest_job(job_id: int, skip_discovery: bool = False) -> str:
    """Enqueue harvesting job onto Celery/Redis, or run immediately in a local worker thread."""
    settings = get_settings()
    if settings.celery_task_always_eager:
        res = run_harvest_job.apply(args=[job_id, skip_discovery])
        return str(res.id)
    if os.getenv("ARH_USE_LOCAL_WORKER", "").lower() in {"1", "true", "yes"}:
        t = threading.Thread(
            target=execute_harvesting_job,
            kwargs={"job_id": job_id, "skip_discovery": skip_discovery},
            daemon=True,
        )
        t.start()
        return f"local-thread-{job_id}"
    try:
        res = run_harvest_job.apply_async(args=[job_id, skip_discovery], retry=False)
        return str(res.id)
    except Exception as exc:
        logger.warning("Celery broker unavailable (%s); launching local background thread for job %s", exc, job_id)
        t = threading.Thread(
            target=execute_harvesting_job,
            kwargs={"job_id": job_id, "skip_discovery": skip_discovery},
            daemon=True,
        )
        t.start()
        return f"local-thread-{job_id}"


def dispatch_dataset_build(dataset_id: int, processing_job_id: Optional[int] = None) -> str:
    settings = get_settings()
    if settings.celery_task_always_eager:
        res = run_dataset_build_job.apply(args=[dataset_id, processing_job_id])
        return str(res.id)
    if os.getenv("ARH_USE_LOCAL_WORKER", "").lower() in {"1", "true", "yes"}:
        t = threading.Thread(
            target=build_research_dataset,
            kwargs={"dataset_id": dataset_id, "processing_job_id": processing_job_id},
            daemon=True,
        )
        t.start()
        return f"local-thread-ds-{dataset_id}"
    try:
        res = run_dataset_build_job.apply_async(args=[dataset_id, processing_job_id], retry=False)
        return str(res.id)
    except Exception as exc:
        logger.warning("Celery broker unavailable (%s); launching local background thread for dataset %s", exc, dataset_id)
        t = threading.Thread(
            target=build_research_dataset,
            kwargs={"dataset_id": dataset_id, "processing_job_id": processing_job_id},
            daemon=True,
        )
        t.start()
        return f"local-thread-ds-{dataset_id}"


def dispatch_thesis_campaign(
    campaign_id: int,
    *,
    max_scan_per_repo: Optional[int] = None,
    polite_delay_seconds: float = 1.5,
) -> str:
    settings = get_settings()
    if settings.celery_task_always_eager:
        res = run_thesis_campaign.apply(args=[campaign_id, max_scan_per_repo, polite_delay_seconds])
        return str(res.id)
    if os.getenv("ARH_USE_LOCAL_WORKER", "").lower() in {"1", "true", "yes"}:
        t = threading.Thread(
            target=execute_thesis_campaign,
            kwargs={
                "campaign_id": campaign_id,
                "max_scan_per_repo": max_scan_per_repo,
                "polite_delay_seconds": polite_delay_seconds,
            },
            daemon=True,
        )
        t.start()
        return f"local-thread-campaign-{campaign_id}"
    try:
        res = run_thesis_campaign.apply_async(
            args=[campaign_id, max_scan_per_repo, polite_delay_seconds], retry=False
        )
        return str(res.id)
    except Exception as exc:
        logger.warning("Celery broker unavailable (%s); launching local background thread for campaign %s", exc, campaign_id)
        t = threading.Thread(
            target=execute_thesis_campaign,
            kwargs={
                "campaign_id": campaign_id,
                "max_scan_per_repo": max_scan_per_repo,
                "polite_delay_seconds": polite_delay_seconds,
            },
            daemon=True,
        )
        t.start()
        return f"local-thread-campaign-{campaign_id}"


def dispatch_document_feature_extraction(
    *,
    job_id: str,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[list] = None,
    included_only: bool = False,
    force_reextract: bool = False,
    use_spacy: bool = True,
) -> str:
    kwargs = {
        "job_id": job_id,
        "repository_id": repository_id,
        "campaign_id": campaign_id,
        "document_ids": document_ids,
        "included_only": included_only,
        "force_reextract": force_reextract,
        "use_spacy": use_spacy,
    }
    settings = get_settings()
    if settings.celery_task_always_eager:
        res = run_document_feature_extraction.apply(kwargs=kwargs)
        return str(res.id)
    if os.getenv("ARH_USE_LOCAL_WORKER", "").lower() in {"1", "true", "yes"}:
        t = threading.Thread(target=run_bulk_document_feature_extraction, kwargs=kwargs, daemon=True)
        t.start()
        return f"local-thread-{job_id}"
    try:
        res = run_document_feature_extraction.apply_async(kwargs=kwargs, retry=False)
        return str(res.id)
    except Exception as exc:
        logger.warning("Celery broker unavailable (%s); running feature extraction thread %s", exc, job_id)
        t = threading.Thread(target=run_bulk_document_feature_extraction, kwargs=kwargs, daemon=True)
        t.start()
        return f"local-thread-{job_id}"


def dispatch_internal_ai_scan(
    *,
    job_id: str,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[list] = None,
    included_only: bool = False,
    force_rescan: bool = False,
    use_neural: bool = True,
) -> str:
    kwargs = {
        "job_id": job_id,
        "repository_id": repository_id,
        "campaign_id": campaign_id,
        "document_ids": document_ids,
        "included_only": included_only,
        "force_rescan": force_rescan,
        "use_neural": use_neural,
    }
    settings = get_settings()
    if settings.celery_task_always_eager:
        res = run_internal_ai_scan_job.apply(kwargs=kwargs)
        return str(res.id)
    if os.getenv("ARH_USE_LOCAL_WORKER", "").lower() in {"1", "true", "yes"}:
        t = threading.Thread(target=run_bulk_internal_ai_scan, kwargs=kwargs, daemon=True)
        t.start()
        return f"local-thread-{job_id}"
    try:
        res = run_internal_ai_scan_job.apply_async(kwargs=kwargs, retry=False)
        return str(res.id)
    except Exception as exc:
        logger.warning("Celery broker unavailable (%s); running AI scan thread %s", exc, job_id)
        t = threading.Thread(target=run_bulk_internal_ai_scan, kwargs=kwargs, daemon=True)
        t.start()
        return f"local-thread-{job_id}"
