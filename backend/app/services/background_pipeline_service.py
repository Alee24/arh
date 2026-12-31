from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import ApplicationSetting, DocumentFile
from backend.app.services.stylometrics_service import FEATURE_SCHEMA_VERSION

logger = logging.getLogger(__name__)

PIPELINE_SETTING_KEY = "background_scan_pipeline"

DEFAULT_PIPELINE_CONFIG: Dict[str, Any] = {
    "auto_feature_extraction": True,
    "auto_ai_scan": True,
    "chain_ai_after_features": True,
    "feature_batch_size": 100,
    "ai_batch_size": 25,
    "feature_desired_running": False,
    "feature_scope": {},
    "feature_last_state": None,
    "ai_desired_running": False,
    "ai_scope": {},
    "ai_last_state": None,
}

# In-process lock fallback when Redis is unavailable (e.g., isolated SQLite unit tests)
_LOCAL_STAGE_LOCKS: Dict[str, str] = {}


def _get_redis():
    try:
        import redis

        r = redis.Redis.from_url(
            get_settings().redis_url,
            socket_connect_timeout=1,
            socket_timeout=2,
            decode_responses=True,
        )
        r.ping()
        return r
    except Exception:
        return None


def acquire_stage_lock(stage: str, owner_id: str, ttl_seconds: int = 600) -> bool:
    """Ensure only one background worker executes a given scan stage at a time."""
    r = _get_redis()
    key = f"arh:pipeline_lock:{stage}"
    if r is not None:
        try:
            cur = r.get(key)
            if cur == owner_id:
                r.expire(key, ttl_seconds)
                return True
            return bool(r.set(key, owner_id, nx=True, ex=ttl_seconds))
        except Exception:
            pass
    cur_local = _LOCAL_STAGE_LOCKS.get(stage)
    if cur_local and cur_local != owner_id:
        return False
    _LOCAL_STAGE_LOCKS[stage] = owner_id
    return True


def refresh_stage_lock(stage: str, owner_id: str, ttl_seconds: int = 600) -> None:
    r = _get_redis()
    key = f"arh:pipeline_lock:{stage}"
    if r is not None:
        try:
            if r.get(key) == owner_id:
                r.expire(key, ttl_seconds)
        except Exception:
            pass


def release_stage_lock(stage: str, owner_id: str) -> None:
    r = _get_redis()
    key = f"arh:pipeline_lock:{stage}"
    if r is not None:
        try:
            if r.get(key) == owner_id:
                r.delete(key)
        except Exception:
            pass
    if _LOCAL_STAGE_LOCKS.get(stage) == owner_id:
        _LOCAL_STAGE_LOCKS.pop(stage, None)


def is_stage_locked(stage: str) -> bool:
    r = _get_redis()
    key = f"arh:pipeline_lock:{stage}"
    if r is not None:
        try:
            return bool(r.exists(key))
        except Exception:
            pass
    return stage in _LOCAL_STAGE_LOCKS


def load_pipeline_config(db: Session) -> Dict[str, Any]:
    row = db.query(ApplicationSetting).filter(ApplicationSetting.key == PIPELINE_SETTING_KEY).first()
    cfg = dict(DEFAULT_PIPELINE_CONFIG)
    if row and isinstance(row.value, dict):
        cfg.update(row.value)
    return cfg


def save_pipeline_config(
    db: Session,
    updates: Dict[str, Any],
    *,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    cfg = load_pipeline_config(db)
    cfg.update(updates)
    row = db.query(ApplicationSetting).filter(ApplicationSetting.key == PIPELINE_SETTING_KEY).first()
    if row is None:
        row = ApplicationSetting(
            key=PIPELINE_SETTING_KEY,
            value=cfg,
            category="background_pipeline",
            description="Persistent configuration and live checkpoint state for automatic background feature extraction and AI scanning.",
            updated_by_user_id=user_id,
        )
        db.add(row)
    else:
        row.value = dict(cfg)
        if user_id is not None:
            row.updated_by_user_id = user_id
    db.commit()
    return cfg


def save_persistent_stage_state(stage: str, state: Dict[str, Any]) -> None:
    """Persist live progress & heartbeat into PostgreSQL so jobs survive Redis TTL expiry & restarts."""
    field = "feature_last_state" if stage == "feature" else "ai_last_state"
    try:
        with SessionLocal() as db:
            save_pipeline_config(db, {field: dict(state)})
    except Exception as exc:
        logger.debug("Could not persist %s stage state: %s", stage, exc)


def mark_stage_desired(
    stage: str,
    *,
    desired_running: bool,
    scope: Optional[Dict[str, Any]] = None,
    disable_auto: bool = False,
) -> Dict[str, Any]:
    updates: Dict[str, Any] = {}
    if stage == "feature":
        updates["feature_desired_running"] = bool(desired_running)
        if scope is not None:
            updates["feature_scope"] = dict(scope)
        if disable_auto:
            updates["auto_feature_extraction"] = False
    else:
        updates["ai_desired_running"] = bool(desired_running)
        if scope is not None:
            updates["ai_scope"] = dict(scope)
        if disable_auto:
            updates["auto_ai_scan"] = False
    with SessionLocal() as db:
        return save_pipeline_config(db, updates)


def _is_heartbeat_fresh(state: Optional[Dict[str, Any]], max_age_seconds: int) -> bool:
    if not isinstance(state, dict):
        return False
    if state.get("status") not in {"running", "queued"}:
        return False
    ts_raw = state.get("updated_at") or state.get("started_at")
    if not ts_raw:
        return False
    try:
        dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - dt).total_seconds()
        return age <= max_age_seconds
    except Exception:
        return False


def compute_corpus_pipeline_counts(
    db: Session,
    *,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
) -> Dict[str, int]:
    """Compute exact real-time counts of downloaded, feature-extracted, AI-scanned,
    unreadable/errored, and remaining pending documents."""
    from backend.app.services.document_feature_service import _query_downloaded_documents

    base_q = _query_downloaded_documents(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
    )
    total_docs = base_q.count()
    errored_docs = base_q.filter(DocumentFile.feature_extraction_error.isnot(None)).count()

    feat_done = base_q.filter(DocumentFile.feature_schema_version == FEATURE_SCHEMA_VERSION).count()
    feat_pending = (
        base_q.filter(
            or_(
                DocumentFile.feature_schema_version.is_(None),
                DocumentFile.feature_schema_version != FEATURE_SCHEMA_VERSION,
            ),
            DocumentFile.feature_extraction_error.is_(None),
        ).count()
    )

    ai_done = base_q.filter(DocumentFile.internal_ai_score_pct.isnot(None)).count()
    ai_pending = (
        base_q.filter(
            DocumentFile.internal_ai_score_pct.is_(None),
            DocumentFile.feature_extraction_error.is_(None),
        ).count()
    )

    return {
        "total_downloaded": int(total_docs),
        "unreadable_or_failed": int(errored_docs),
        "features_completed": int(feat_done),
        "features_pending": int(feat_pending),
        "ai_completed": int(ai_done),
        "ai_pending": int(ai_pending),
    }


def get_background_runner_status(db: Session) -> Dict[str, Any]:
    from backend.app.services.ai_scanner_service import get_ai_scan_job_progress
    from backend.app.services.document_feature_service import get_feature_job_progress

    cfg = load_pipeline_config(db)
    counts = compute_corpus_pipeline_counts(db)

    feat_live = get_feature_job_progress() or cfg.get("feature_last_state")
    ai_live = get_ai_scan_job_progress() or cfg.get("ai_last_state")

    feat_active = is_stage_locked("feature") or _is_heartbeat_fresh(feat_live, max_age_seconds=240)
    ai_active = is_stage_locked("ai") or _is_heartbeat_fresh(ai_live, max_age_seconds=480)

    return {
        "auto_feature_extraction": bool(cfg.get("auto_feature_extraction", True)),
        "auto_ai_scan": bool(cfg.get("auto_ai_scan", True)),
        "chain_ai_after_features": bool(cfg.get("chain_ai_after_features", True)),
        "feature_batch_size": int(cfg.get("feature_batch_size", 100)),
        "ai_batch_size": int(cfg.get("ai_batch_size", 25)),
        "feature_desired_running": bool(cfg.get("feature_desired_running", False)),
        "ai_desired_running": bool(cfg.get("ai_desired_running", False)),
        "feature_worker_active": bool(feat_active),
        "ai_worker_active": bool(ai_active),
        "counts": counts,
        "feature_job": feat_live,
        "ai_scan_job": ai_live,
    }


def run_background_pipeline_watchdog(*, allow_dispatch: bool = True) -> Dict[str, Any]:
    """Self-healing periodic watchdog (invoked by Celery Beat every 2 minutes and on settings toggle).
    Automatically starts or resumes background Feature Extraction and Internal AI Scanning whenever
    pending documents exist and no live worker is already running that stage."""
    from backend.app.services.ai_scanner_service import get_ai_scan_job_progress
    from backend.app.services.document_feature_service import get_feature_job_progress
    from workers.tasks import dispatch_document_feature_extraction, dispatch_internal_ai_scan

    actions: Dict[str, Any] = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "feature_action": "idle",
        "ai_action": "idle",
    }

    with SessionLocal() as db:
        cfg = load_pipeline_config(db)
        counts = compute_corpus_pipeline_counts(db)
        actions["counts"] = counts

        # 1. Check Feature Extraction stage
        should_run_features = bool(cfg.get("feature_desired_running")) or (
            bool(cfg.get("auto_feature_extraction", True)) and counts["features_pending"] > 0
        )
        feat_live = get_feature_job_progress() or cfg.get("feature_last_state")
        feat_alive = is_stage_locked("feature") or _is_heartbeat_fresh(feat_live, max_age_seconds=240)

        if should_run_features and counts["features_pending"] > 0:
            if feat_alive:
                actions["feature_action"] = "already_running"
            elif allow_dispatch:
                scope = cfg.get("feature_scope") if isinstance(cfg.get("feature_scope"), dict) else {}
                prev_id = (
                    feat_live.get("job_id")
                    if isinstance(feat_live, dict) and feat_live.get("status") == "running"
                    else None
                )
                job_id = prev_id or f"feat_auto_{uuid.uuid4().hex[:10]}"
                save_pipeline_config(db, {"feature_desired_running": True})
                task_id = dispatch_document_feature_extraction(
                    job_id=job_id,
                    repository_id=scope.get("repository_id"),
                    campaign_id=scope.get("campaign_id"),
                    included_only=bool(scope.get("included_only", False)),
                    force_reextract=False,
                    use_spacy=True,
                )
                actions["feature_action"] = f"dispatched:{job_id}:{task_id}"
        elif cfg.get("feature_desired_running") and counts["features_pending"] == 0:
            save_pipeline_config(db, {"feature_desired_running": False})
            actions["feature_action"] = "completed_cleared"

        # 2. Check Internal AI Scan stage
        should_run_ai = bool(cfg.get("ai_desired_running")) or (
            bool(cfg.get("auto_ai_scan", True)) and counts["ai_pending"] > 0
        )
        ai_live = get_ai_scan_job_progress() or cfg.get("ai_last_state")
        ai_alive = is_stage_locked("ai") or _is_heartbeat_fresh(ai_live, max_age_seconds=480)

        if should_run_ai and counts["ai_pending"] > 0:
            if ai_alive:
                actions["ai_action"] = "already_running"
            elif allow_dispatch:
                scope = cfg.get("ai_scope") if isinstance(cfg.get("ai_scope"), dict) else {}
                prev_id = (
                    ai_live.get("job_id")
                    if isinstance(ai_live, dict) and ai_live.get("status") == "running"
                    else None
                )
                job_id = prev_id or f"aiscan_auto_{uuid.uuid4().hex[:10]}"
                save_pipeline_config(db, {"ai_desired_running": True})
                task_id = dispatch_internal_ai_scan(
                    job_id=job_id,
                    repository_id=scope.get("repository_id"),
                    campaign_id=scope.get("campaign_id"),
                    included_only=bool(scope.get("included_only", False)),
                    force_rescan=False,
                    use_neural=True,
                )
                actions["ai_action"] = f"dispatched:{job_id}:{task_id}"
        elif cfg.get("ai_desired_running") and counts["ai_pending"] == 0:
            save_pipeline_config(db, {"ai_desired_running": False})
            actions["ai_action"] = "completed_cleared"

    logger.info("Background scan watchdog: %s", actions)
    return actions
