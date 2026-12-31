from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from backend.app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "arh_workers",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_always_eager=settings.celery_task_always_eager,
    beat_schedule={
        "incremental-repository-sync-check": {
            "task": "workers.tasks.run_scheduled_syncs",
            "schedule": crontab(minute="0", hour="*/6"),
        },
        "cleanup-abandoned-temp-files": {
            "task": "workers.tasks.cleanup_temp_files",
            "schedule": crontab(minute="30", hour="*"),
        },
        "background-scan-watchdog": {
            "task": "workers.tasks.background_scan_watchdog",
            "schedule": 120.0,
        },
    },
)
