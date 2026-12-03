from __future__ import annotations

import logging
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.security import validate_output_directory
from backend.app.db.session import SessionLocal
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DocumentFile,
    DownloadAttempt,
    HarvestingJob,
    Repository,
)
from backend.app.services.date_service import parse_academic_date
from backend.app.services.discovery_service import (
    discover_repository_full,
    filter_eligible_files,
    get_submission_dates_map,
)
from backend.app.services.file_organizer import build_organized_filepath
from backend.app.services.file_validator import validate_downloaded_file
from repository_adapters.base import SafeHttpClient

logger = logging.getLogger(__name__)


def check_disk_space(target_dir: Path, min_free_mb: Optional[int] = None) -> Tuple[bool, int]:
    """Return (has_enough_space, free_mb)."""
    settings = get_settings()
    threshold = min_free_mb if min_free_mb is not None else settings.min_free_disk_mb
    target_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(target_dir)
    free_mb = int(usage.free // (1024 * 1024))
    return free_mb >= threshold, free_mb


def _check_job_control_state(job_id: int) -> str:
    """Read live status of a job from DB to honor pause/cancel requests immediately."""
    with SessionLocal() as db:
        job = db.get(HarvestingJob, job_id)
        return job.status if job else "cancelled"


def download_single_document(
    *,
    job_id: int,
    document_file_id: int,
    output_base_dir: Path,
    date_field: str,
    allowed_formats: List[str],
    rate_limit_rps: float,
    respect_robots_txt: bool,
    max_retries: int,
    timeout_seconds: int,
    max_file_size_bytes: int,
    allow_private: Optional[bool] = None,
    shared_client: Optional[SafeHttpClient] = None,
) -> Dict[str, Any]:
    """Download, verify, deduplicate, and organize a single academic document file with:
    - Interrupted download recovery (.part file + HTTP Range resume)
    - Exponential backoff retries
    - Live pause/cancel responsiveness
    - Magic-byte & PyMuPDF integrity validation (catches HTML error pages masquerading as PDFs)
    - SHA-256 duplicate detection
    """
    with SessionLocal() as db:
        doc_file = db.get(DocumentFile, document_file_id)
        if not doc_file:
            return {"status": "failed", "bytes": 0, "error": "DocumentFile not found"}
        sub: AcademicSubmission = doc_file.submission
        repo: Repository = sub.repository
        institution_name = repo.institution.name if repo.institution else repo.name
        community_name = sub.community.name if sub.community else None
        collection_name = sub.collection.name if sub.collection else None
        dates_map = get_submission_dates_map(sub)
        selected_date = dates_map.get(date_field) or dates_map.get("publication")
        title = sub.title
        download_url = doc_file.download_url
        orig_filename = doc_file.original_filename
        expected_fmt = doc_file.detected_format or (orig_filename.rsplit(".", 1)[-1].lower() if "." in orig_filename else "pdf")
        stable_id = f"{repo.id}-{sub.id}-{doc_file.id}-{download_url}"

        # Skip if already validly downloaded on disk (incremental harvesting!)
        if doc_file.download_status == "completed" and doc_file.local_path and Path(doc_file.local_path).exists():
            return {"status": "skipped_existing", "bytes": 0, "local_path": doc_file.local_path}

        doc_file.download_status = "downloading"
        db.commit()

    # Check disk space before downloading
    ok_disk, free_mb = check_disk_space(output_base_dir)
    if not ok_disk:
        msg = f"Insufficient disk space ({free_mb} MB free). Pausing/failing download safely."
        with SessionLocal() as db:
            df = db.get(DocumentFile, document_file_id)
            if df:
                df.download_status = "failed"
                df.last_error = msg
                db.add(
                    DownloadAttempt(
                        job_id=job_id,
                        document_file_id=document_file_id,
                        attempt_number=1,
                        status="failed",
                        error_type="DiskSpaceError",
                        error_message=msg,
                        completed_at=datetime.now(timezone.utc),
                    )
                )
                db.commit()
        return {"status": "failed", "bytes": 0, "error": msg, "disk_full": True}

    part_dir = output_base_dir / ".arh_in_progress"
    part_dir.mkdir(parents=True, exist_ok=True)
    part_path = part_dir / f"file_{document_file_id}.part"

    owns_client = shared_client is None
    client = shared_client or SafeHttpClient(
        rate_limit_rps=rate_limit_rps,
        timeout=timeout_seconds,
        respect_robots_txt=respect_robots_txt,
        allow_private=allow_private,
    )

    last_err = "Unknown download error"
    total_downloaded_now = 0

    try:
        for attempt in range(1, max_retries + 1):
            ctrl = _check_job_control_state(job_id)
            if ctrl in {"paused", "cancelled"}:
                with SessionLocal() as db:
                    df = db.get(DocumentFile, document_file_id)
                    if df and df.download_status == "downloading":
                        df.download_status = "pending" if ctrl == "paused" else "cancelled"
                    db.commit()
                return {"status": ctrl, "bytes": total_downloaded_now}

            start_ts = time.monotonic()
            resumed_from = part_path.stat().st_size if part_path.exists() else 0
            headers = {}
            if resumed_from > 0:
                headers["Range"] = f"bytes={resumed_from}-"

            attempt_id: Optional[int] = None
            with SessionLocal() as db:
                att = DownloadAttempt(
                    job_id=job_id,
                    document_file_id=document_file_id,
                    attempt_number=attempt,
                    status="started",
                    resumed_from_byte=resumed_from,
                )
                db.add(att)
                db.commit()
                attempt_id = att.id

            http_status: Optional[int] = None
            bytes_this_attempt = 0

            try:
                ctx, resp = client.stream_get(download_url, headers=headers, timeout=timeout_seconds)
                try:
                    http_status = resp.status_code
                    if http_status == 416 and resumed_from > 0:
                        # Range not satisfiable -> file may already be complete; verify or restart
                        mode = "ab"
                    elif http_status == 206 and resumed_from > 0:
                        mode = "ab"
                    elif http_status == 200:
                        resumed_from = 0
                        mode = "wb"
                    elif http_status in {401, 403, 404, 410, 451}:
                        raise RuntimeError(f"HTTP {http_status} non-retryable access/not-found response")
                    else:
                        raise ConnectionError(f"HTTP {http_status} transient error")

                    content_len = resp.headers.get("content-length")
                    if content_len and int(content_len) + resumed_from > max_file_size_bytes:
                        raise ValueError(
                            f"File size ({int(content_len) + resumed_from} bytes) exceeds maximum limit ({max_file_size_bytes} bytes)."
                        )

                    if http_status in {200, 206}:
                        with part_path.open(mode) as fh:
                            written = resumed_from
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if not chunk:
                                    continue
                                # Check pause/cancel periodically during large downloads
                                if bytes_this_attempt > 0 and bytes_this_attempt % (512 * 1024) < 65536:
                                    ctrl = _check_job_control_state(job_id)
                                    if ctrl in {"paused", "cancelled"}:
                                        fh.flush()
                                        with SessionLocal() as db:
                                            att_row = db.get(DownloadAttempt, attempt_id)
                                            if att_row:
                                                att_row.status = "cancelled" if ctrl == "cancelled" else "retrying"
                                                att_row.bytes_downloaded = bytes_this_attempt
                                                att_row.completed_at = datetime.now(timezone.utc)
                                            df = db.get(DocumentFile, document_file_id)
                                            if df:
                                                df.download_status = "pending" if ctrl == "paused" else "cancelled"
                                            db.commit()
                                        return {"status": ctrl, "bytes": total_downloaded_now + bytes_this_attempt}

                                written += len(chunk)
                                if written > max_file_size_bytes:
                                    raise ValueError("Download aborted: exceeded maximum allowed file size limit.")
                                fh.write(chunk)
                                bytes_this_attempt += len(chunk)
                finally:
                    ctx.__exit__(None, None, None)

                total_downloaded_now += bytes_this_attempt
                # Validate file contents (magic bytes, HTML error page check, PyMuPDF validation)
                validation = validate_downloaded_file(
                    part_path,
                    expected_format=expected_fmt if expected_fmt in {"pdf", "docx", "doc", "txt"} else None,
                    allowed_formats=allowed_formats,
                )

                if not validation.is_valid:
                    # Delete invalid partial file (e.g. HTML error page)
                    part_path.unlink(missing_ok=True)
                    raise ValueError(f"Validation failed ({validation.validation_status}): {validation.error_message}")

                # Check SHA-256 duplicate against previously completed files
                with SessionLocal() as db:
                    existing_dup = (
                        db.query(DocumentFile)
                        .filter(
                            DocumentFile.sha256_checksum == validation.sha256_checksum,
                            DocumentFile.download_status == "completed",
                            DocumentFile.id != document_file_id,
                        )
                        .first()
                    )
                    df = db.get(DocumentFile, document_file_id)
                    att_row = db.get(DownloadAttempt, attempt_id)
                    duration_ms = int((time.monotonic() - start_ts) * 1000)

                    if existing_dup and df:
                        part_path.unlink(missing_ok=True)
                        df.sha256_checksum = validation.sha256_checksum
                        df.file_size_bytes = validation.file_size_bytes
                        df.detected_format = validation.detected_format
                        df.mime_type = validation.mime_type
                        df.page_count = validation.page_count
                        df.validation_status = "valid"
                        df.is_duplicate = True
                        df.duplicate_of_file_id = existing_dup.id
                        df.local_path = existing_dup.local_path
                        df.download_status = "skipped_duplicate"
                        df.downloaded_at = datetime.now(timezone.utc)
                        if att_row:
                            att_row.status = "skipped"
                            att_row.http_status = http_status
                            att_row.bytes_downloaded = bytes_this_attempt
                            att_row.duration_ms = duration_ms
                            att_row.completed_at = datetime.now(timezone.utc)
                        db.commit()
                        return {
                            "status": "duplicate",
                            "bytes": total_downloaded_now,
                            "duplicate_of": existing_dup.id,
                        }

                    # Move verified file to organized research dataset folder
                    dest_path = build_organized_filepath(
                        base_dir=output_base_dir,
                        institution_name=institution_name,
                        community_name=community_name,
                        collection_name=collection_name,
                        selected_date=selected_date,
                        document_title=title,
                        extension=validation.detected_format,
                        stable_id=stable_id,
                    )
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(part_path), str(dest_path))

                    now = datetime.now(timezone.utc)
                    if df:
                        df.sha256_checksum = validation.sha256_checksum
                        df.file_size_bytes = validation.file_size_bytes
                        df.detected_format = validation.detected_format
                        df.mime_type = validation.mime_type
                        df.page_count = validation.page_count
                        df.validation_status = "valid"
                        df.local_path = str(dest_path)
                        df.download_status = "completed"
                        df.downloaded_at = now
                        df.last_error = None

                        # Independently record download date without ever fabricating or replacing publication date
                        dl_date = parse_academic_date(
                            now,
                            source_field="arh.download_timestamp",
                            provenance_note="Timestamp recorded by ARH upon verified file download",
                        )
                        existing_dl_dm = (
                            db.query(DateMetadata)
                            .filter(
                                DateMetadata.submission_id == df.submission_id,
                                DateMetadata.date_role == "download",
                            )
                            .first()
                        )
                        if not existing_dl_dm:
                            db.add(
                                DateMetadata(
                                    submission_id=df.submission_id,
                                    date_role="download",
                                    raw_value=dl_date.raw_value,
                                    normalized_iso=dl_date.normalized_iso,
                                    year=dl_date.year,
                                    month=dl_date.month,
                                    day=dl_date.day,
                                    precision=dl_date.precision,
                                    source_field=dl_date.source_field,
                                    provenance_note=dl_date.provenance_note,
                                    is_ambiguous=False,
                                )
                            )
                        else:
                            existing_dl_dm.raw_value = dl_date.raw_value
                            existing_dl_dm.normalized_iso = dl_date.normalized_iso
                            existing_dl_dm.year = dl_date.year
                            existing_dl_dm.month = dl_date.month
                            existing_dl_dm.day = dl_date.day

                    if att_row:
                        att_row.status = "succeeded"
                        att_row.http_status = http_status
                        att_row.bytes_downloaded = bytes_this_attempt
                        att_row.duration_ms = duration_ms
                        att_row.completed_at = now
                    db.commit()
                    return {
                        "status": "completed",
                        "bytes": total_downloaded_now,
                        "local_path": str(dest_path),
                        "sha256": validation.sha256_checksum,
                    }

            except Exception as exc:
                last_err = str(exc)
                duration_ms = int((time.monotonic() - start_ts) * 1000)
                non_retryable = isinstance(exc, (ValueError, PermissionError, RuntimeError))
                with SessionLocal() as db:
                    att_row = db.get(DownloadAttempt, attempt_id)
                    if att_row:
                        att_row.status = "failed" if (non_retryable or attempt >= max_retries) else "retrying"
                        att_row.http_status = http_status
                        att_row.bytes_downloaded = bytes_this_attempt
                        att_row.duration_ms = duration_ms
                        att_row.error_type = type(exc).__name__
                        att_row.error_message = last_err
                        att_row.completed_at = datetime.now(timezone.utc)
                    db.commit()
                if non_retryable or attempt >= max_retries:
                    break
                backoff = min(2 ** (attempt - 1), 30)
                time.sleep(backoff)

        # Final failure persistence
        with SessionLocal() as db:
            df = db.get(DocumentFile, document_file_id)
            if df:
                df.download_status = "failed"
                df.last_error = last_err
                if "invalid_html_error" in last_err:
                    df.validation_status = "invalid_html_error"
                elif "Validation failed" in last_err:
                    df.validation_status = "corrupted"
            db.commit()
        return {"status": "failed", "bytes": total_downloaded_now, "error": last_err}
    finally:
        if owns_client:
            client.close()


def execute_harvesting_job(
    job_id: int,
    *,
    allow_private: Optional[bool] = None,
    skip_discovery: bool = False,
) -> Dict[str, Any]:
    """Orchestrate a complete HarvestingJob: discovery -> eligibility filtering -> concurrent downloads -> checkpointing."""
    settings = get_settings()
    with SessionLocal() as db:
        job = db.get(HarvestingJob, job_id)
        if not job:
            return {"error": f"Job {job_id} not found"}
        if job.status == "cancelled":
            return {"status": "cancelled"}

        repo = job.repository
        job.status = "running"
        job.started_at = job.started_at or datetime.now(timezone.utc)
        job.paused_at = None
        job.current_stage = "discovering"
        db.commit()

        repo_id = repo.id
        job_type = job.job_type
        selected_comm_ids = list(job.selected_community_ids or [])
        selected_coll_ids = list(job.selected_collection_ids or [])
        selected_sub_ids = list(job.selected_submission_ids or [])
        date_filter_cfg = dict(job.date_filter_config or {})
        format_cfg = dict(job.format_filter_config or {})
        allowed_formats = format_cfg.get("formats") or repo.allowed_formats or ["pdf"]
        include_supp = bool(format_cfg.get("include_supplementary", repo.include_supplementary))
        exclude_incompat_lic = bool(format_cfg.get("exclude_incompatible_licenses", False))
        max_items = format_cfg.get("max_items")
        concurrency = max(1, min(int(job.concurrency or repo.concurrency_limit or 2), 16))
        rate_limit_rps = float(job.rate_limit_rps or repo.rate_limit_rps or 0.5)
        respect_robots = bool(repo.respect_robots_txt)
        out_dir = validate_output_directory(job.output_directory or repo.output_directory)

    try:
        # Phase 1: Discovery (unless resuming an already-discovered job or explicitly skipped)
        with SessionLocal() as db:
            job = db.get(HarvestingJob, job_id)
            already_discovered = bool(job and (job.checkpoint_data or {}).get("discovery_done"))

        if not skip_discovery and not already_discovered and not selected_sub_ids:
            with SessionLocal() as db:
                repo = db.get(Repository, repo_id)
                incremental = job_type == "incremental_sync"

                def _on_disc_progress(title: str, count: int) -> None:
                    # Update on the SAME db session to avoid nested SQLite write locks!
                    pj = db.get(HarvestingJob, job_id)
                    if pj:
                        pj.total_discovered = count
                        pj.current_item = title[:500]
                    db.commit()

                disc_res = discover_repository_full(
                    db,
                    repo,
                    selected_community_ids=selected_comm_ids or None,
                    selected_collection_ids=selected_coll_ids or None,
                    incremental=incremental,
                    max_items=int(max_items) if max_items else None,
                    force_refresh_hierarchy=(job_type == "full_rescan"),
                    allow_private=allow_private,
                    on_progress=_on_disc_progress,
                    should_stop=lambda: _check_job_control_state(job_id) in {"paused", "cancelled"},
                )
                job = db.get(HarvestingJob, job_id)
                if job:
                    job.total_discovered = disc_res["submissions_discovered"]
                    cp = dict(job.checkpoint_data or {})
                    cp["discovery_done"] = True
                    cp["discovery_summary"] = disc_res
                    job.checkpoint_data = cp
                    db.commit()

        # Check pause/cancel before download phase
        ctrl = _check_job_control_state(job_id)
        if ctrl in {"paused", "cancelled"}:
            return {"status": ctrl}

        # Phase 2: Eligibility Filtering
        with SessionLocal() as db:
            _, eligible_files, stats = filter_eligible_files(
                db,
                repo_id,
                selected_community_ids=selected_comm_ids or None,
                selected_collection_ids=selected_coll_ids or None,
                selected_submission_ids=selected_sub_ids or None,
                date_filter_config=date_filter_cfg,
                allowed_formats=allowed_formats,
                include_supplementary=include_supp,
                exclude_incompatible_licenses=exclude_incompat_lic,
                only_unfetched=False,
            )
            file_ids = [f.id for f in eligible_files]
            job = db.get(HarvestingJob, job_id)
            if job:
                job.total_discovered = max(job.total_discovered, stats["total_scoped_submissions"])
                job.total_eligible = len(file_ids)
                job.current_stage = "downloading" if job_type != "discovery" else "completed"
                if job_type == "discovery":
                    job.status = "completed"
                    job.completed_at = datetime.now(timezone.utc)
                db.commit()

        if job_type == "discovery":
            return {"status": "completed", "eligible_files": len(file_ids)}

        # Phase 3: Concurrent Downloads with Real-Time Metrics & Pause/Resume/Cancel
        date_field = date_filter_cfg.get("date_field") or "publication"
        lock = threading.Lock()
        start_time = time.monotonic()
        completed_count = 0
        failed_count = 0
        dup_count = 0
        bytes_total = 0
        processed_count = 0
        final_status = "completed"

        with SafeHttpClient(
            rate_limit_rps=rate_limit_rps,
            timeout=settings.download_timeout_seconds,
            respect_robots_txt=respect_robots,
            allow_private=allow_private,
        ) as shared_client:
            with ThreadPoolExecutor(max_workers=concurrency) as executor:
                future_map = {}
                for fid in file_ids:
                    ctrl = _check_job_control_state(job_id)
                    if ctrl in {"paused", "cancelled"}:
                        final_status = ctrl
                        break
                    fut = executor.submit(
                        download_single_document,
                        job_id=job_id,
                        document_file_id=fid,
                        output_base_dir=out_dir,
                        date_field=date_field,
                        allowed_formats=allowed_formats,
                        rate_limit_rps=rate_limit_rps,
                        respect_robots_txt=respect_robots,
                        max_retries=settings.max_retries,
                        timeout_seconds=settings.download_timeout_seconds,
                        max_file_size_bytes=settings.max_file_size_bytes,
                        allow_private=allow_private,
                        shared_client=shared_client,
                    )
                    future_map[fut] = fid

                for fut in as_completed(future_map):
                    res = fut.result()
                    st = res.get("status")
                    b = int(res.get("bytes") or 0)
                    with lock:
                        bytes_total += b
                        processed_count += 1
                        if st in {"completed", "skipped_existing"}:
                            completed_count += 1
                        elif st == "duplicate":
                            dup_count += 1
                        elif st in {"paused", "cancelled"}:
                            final_status = st
                        else:
                            failed_count += 1
                            if res.get("disk_full"):
                                final_status = "paused"

                        elapsed = max(time.monotonic() - start_time, 0.001)
                        speed = bytes_total / elapsed
                        remaining = max(len(file_ids) - processed_count, 0)
                        eta = int((elapsed / max(processed_count, 1)) * remaining) if processed_count > 0 and remaining > 0 else 0

                    with SessionLocal() as db:
                        j = db.get(HarvestingJob, job_id)
                        if j:
                            j.downloads_completed = completed_count
                            j.downloads_failed = failed_count
                            j.duplicates_skipped = dup_count
                            j.bytes_transferred = bytes_total
                            j.download_speed_bps = round(speed, 2)
                            j.eta_seconds = eta
                            if res.get("local_path"):
                                j.current_item = Path(res["local_path"]).name
                            if j.status in {"paused", "cancelled"}:
                                final_status = j.status
                            db.commit()

        with SessionLocal() as db:
            j = db.get(HarvestingJob, job_id)
            if j:
                if j.status in {"paused", "cancelled"}:
                    final_status = j.status
                else:
                    j.status = final_status
                j.current_stage = final_status
                j.eta_seconds = 0 if final_status == "completed" else j.eta_seconds
                if final_status == "completed":
                    j.completed_at = datetime.now(timezone.utc)
                elif final_status == "paused":
                    j.paused_at = datetime.now(timezone.utc)
                db.commit()

        return {
            "status": final_status,
            "total_eligible": len(file_ids),
            "completed": completed_count,
            "failed": failed_count,
            "duplicates": dup_count,
            "bytes_transferred": bytes_total,
        }
    except Exception as exc:
        logger.exception("Harvesting job %s failed: %s", job_id, exc)
        with SessionLocal() as db:
            j = db.get(HarvestingJob, job_id)
            if j:
                j.status = "failed"
                j.current_stage = "failed"
                j.error_summary = str(exc)
                j.completed_at = datetime.now(timezone.utc)
                db.commit()
        return {"status": "failed", "error": str(exc)}
