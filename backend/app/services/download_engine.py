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
from backend.app.services.corpus_pipeline import (
    DEFAULT_EXTRACTION_CONFIG,
    cleanup_abandoned_temp_files,
    get_temp_root,
    has_existing_valid_extraction,
    process_local_file_for_excerpts,
)
from backend.app.services.date_service import evaluate_date_filter, parse_academic_date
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


_CONTROL_CACHE_LOCK = threading.Lock()
_CONTROL_CACHE: Dict[int, Tuple[float, str]] = {}


def _check_job_control_state(job_id: int, *, max_age_sec: float = 1.5) -> str:
    """Read live status of a job from DB (with brief 1.5s TTL cache to avoid thousands of
    redundant DB round-trips during high-concurrency harvests while keeping pause/cancel snappy)."""
    now = time.monotonic()
    with _CONTROL_CACHE_LOCK:
        cached = _CONTROL_CACHE.get(job_id)
        if cached and (now - cached[0]) < max_age_sec:
            return cached[1]
    with SessionLocal() as db:
        job = db.get(HarvestingJob, job_id)
        st = job.status if job else "cancelled"
    with _CONTROL_CACHE_LOCK:
        _CONTROL_CACHE[job_id] = (now, st)
    return st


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
    operating_mode: str = "excerpt_only",
    extraction_config: Optional[Dict[str, Any]] = None,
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

        # Section 17 Idempotency: Skip re-downloading or re-processing when valid accepted
        # extraction results ALREADY exist for this document under the selected configuration!
        if operating_mode == "excerpt_only" and has_existing_valid_extraction(db, doc_file.id, extraction_config):
            return {"status": "skipped_existing", "bytes": 0, "local_path": doc_file.local_path}
        if (
            operating_mode == "combined"
            and doc_file.local_path
            and Path(doc_file.local_path).is_file()
            and has_existing_valid_extraction(db, doc_file.id, extraction_config)
        ):
            return {"status": "skipped_existing", "bytes": 0, "local_path": doc_file.local_path}

        # Skip if already validly downloaded on disk in full_download mode
        if (
            operating_mode == "full_download"
            and doc_file.download_status == "completed"
            and doc_file.local_path
            and Path(doc_file.local_path).exists()
        ):
            return {"status": "skipped_existing", "bytes": 0, "local_path": doc_file.local_path}

        # If already on disk and running excerpt_only or combined, extract directly without re-fetching!
        if (
            operating_mode in {"excerpt_only", "combined"}
            and doc_file.local_path
            and Path(doc_file.local_path).is_file()
        ):
            ex_res = process_local_file_for_excerpts(
                db,
                file_path=Path(doc_file.local_path),
                doc_file=doc_file,
                submission=sub,
                repository=repo,
                harvesting_job_id=job_id,
                extraction_config=extraction_config,
                output_base_dir=output_base_dir,
                delete_source_after=False,
            )
            return {
                "status": "completed",
                "bytes": 0,
                "local_path": doc_file.local_path,
                "excerpts_extracted": ex_res["excerpts_accepted"],
                "excerpts_rejected": ex_res["excerpts_rejected"],
                "words_collected": ex_res["words_collected"],
            }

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

                    # Handle retention vs temporary excerpt-only processing (Modes A / B / C)
                    retain_file = operating_mode in {"full_download", "combined"} or bool(
                        (extraction_config or {}).get("retain_original_documents", False)
                    )
                    if retain_file:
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
                        working_file_path = dest_path
                        saved_local_path: Optional[str] = str(dest_path)
                    else:
                        temp_root = get_temp_root(output_base_dir)
                        working_file_path = temp_root / f"job_{job_id}_doc_{document_file_id}.{validation.detected_format}"
                        shutil.move(str(part_path), str(working_file_path))
                        saved_local_path = None

                    now = datetime.now(timezone.utc)
                    if df:
                        df.sha256_checksum = validation.sha256_checksum
                        df.file_size_bytes = validation.file_size_bytes
                        df.detected_format = validation.detected_format
                        df.mime_type = validation.mime_type
                        df.page_count = validation.page_count
                        df.validation_status = "valid"
                        df.local_path = saved_local_path
                        df.download_status = "completed"
                        df.downloaded_at = now
                        df.last_error = None

                        # Independently record download date without ever fabricating or replacing publication date
                        dl_date = parse_academic_date(
                            now,
                            source_field="arh.download_timestamp",
                            provenance_note="Timestamp recorded by ARH upon verified file retrieval",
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

                    excerpts_extracted_n = 0
                    excerpts_rejected_n = 0
                    words_collected_n = 0
                    if operating_mode in {"excerpt_only", "combined"} and df:
                        ex_res = process_local_file_for_excerpts(
                            db,
                            file_path=working_file_path,
                            doc_file=df,
                            submission=df.submission,
                            repository=df.submission.repository if df.submission else None,
                            harvesting_job_id=job_id,
                            extraction_config=extraction_config,
                            output_base_dir=output_base_dir,
                            delete_source_after=(not retain_file),
                        )
                        excerpts_extracted_n = ex_res["excerpts_accepted"]
                        excerpts_rejected_n = ex_res["excerpts_rejected"]
                        words_collected_n = ex_res["words_collected"]
                    elif not retain_file:
                        working_file_path.unlink(missing_ok=True)

                    return {
                        "status": "completed",
                        "bytes": total_downloaded_now,
                        "local_path": saved_local_path,
                        "sha256": validation.sha256_checksum,
                        "excerpts_extracted": excerpts_extracted_n,
                        "excerpts_rejected": excerpts_rejected_n,
                        "words_collected": words_collected_n,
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
        operating_mode = job.operating_mode or "excerpt_only"
        extraction_cfg = dict(DEFAULT_EXTRACTION_CONFIG)
        if isinstance(job.extraction_config, dict):
            extraction_cfg.update(job.extraction_config)
        collection_targets = dict(job.collection_targets or {})
        target_excerpts_limit = collection_targets.get("target_excerpts") or extraction_cfg.get("target_excerpts")
        target_documents_limit = collection_targets.get("target_documents")
        target_words_limit = collection_targets.get("target_words")
        target_per_uni_limit = collection_targets.get("target_excerpts_per_university")
        selected_comm_ids = list(job.selected_community_ids or [])
        selected_coll_ids = list(job.selected_collection_ids or [])
        selected_sub_ids = list(job.selected_submission_ids or [])
        date_filter_cfg = dict(job.date_filter_config or {})
        format_cfg = dict(job.format_filter_config or {})
        allowed_formats = format_cfg.get("formats") or repo.allowed_formats or ["pdf"]
        include_supp = bool(format_cfg.get("include_supplementary", repo.include_supplementary))
        exclude_incompat_lic = bool(format_cfg.get("exclude_incompatible_licenses", False))
        max_items = format_cfg.get("max_items")
        concurrency = max(1, min(int(job.concurrency or repo.concurrency_limit or 8), 32))
        rate_limit_rps = float(job.rate_limit_rps or repo.rate_limit_rps or 6.0)
        respect_robots = bool(repo.respect_robots_txt)
        out_dir = validate_output_directory(job.output_directory or repo.output_directory)

    try:
        from backend.app.db import session as session_mod

        is_sqlite = session_mod.engine.dialect.name == "sqlite"

        # Check if discovery was already done on a previous paused run
        with SessionLocal() as db:
            job = db.get(HarvestingJob, job_id)
            already_discovered = bool(job and (job.checkpoint_data or {}).get("discovery_done"))

        date_field = date_filter_cfg.get("date_field") or "publication"
        allowed_fmt_set = {f.lower().lstrip(".") for f in (allowed_formats or ["pdf"])}
        lock = threading.Lock()
        start_time = time.monotonic()
        completed_count = 0
        failed_count = 0
        dup_count = 0
        bytes_total = 0
        excerpts_extracted_total = 0
        excerpts_rejected_total = 0
        words_collected_total = 0
        processed_count = 0
        streamed_file_ids: set[int] = set()
        final_status = "completed"
        last_db_flush = 0.0

        def _targets_reached() -> bool:
            if target_excerpts_limit and excerpts_extracted_total >= int(target_excerpts_limit):
                return True
            if target_per_uni_limit and excerpts_extracted_total >= int(target_per_uni_limit):
                return True
            if target_documents_limit and completed_count >= int(target_documents_limit):
                return True
            if target_words_limit and words_collected_total >= int(target_words_limit):
                return True
            return False

        def _flush_job_stats(force: bool = False, current_name: Optional[str] = None, total_eligible_override: Optional[int] = None) -> None:
            nonlocal last_db_flush, final_status
            now_m = time.monotonic()
            if not force and (now_m - last_db_flush) < 1.2:
                return
            last_db_flush = now_m
            elapsed = max(now_m - start_time, 0.001)
            with lock:
                c_ok = completed_count
                c_fail = failed_count
                c_dup = dup_count
                c_ex = excerpts_extracted_total
                c_rej = excerpts_rejected_total
                c_w = words_collected_total
                c_b = bytes_total
                c_proc = processed_count
                c_elig = total_eligible_override if total_eligible_override is not None else len(streamed_file_ids)
            speed = c_b / elapsed
            rem = max(c_elig - c_proc, 0)
            eta = int((elapsed / max(c_proc, 1)) * rem) if c_proc > 0 and rem > 0 else 0
            with SessionLocal() as db_u:
                j = db_u.get(HarvestingJob, job_id)
                if j:
                    j.total_eligible = max(j.total_eligible or 0, c_elig)
                    j.downloads_completed = c_ok
                    j.downloads_failed = c_fail
                    j.duplicates_skipped = c_dup
                    j.excerpts_extracted = c_ex
                    j.excerpts_rejected = c_rej
                    j.words_collected = c_w
                    j.bytes_transferred = c_b
                    j.download_speed_bps = round(speed, 2)
                    j.eta_seconds = eta
                    if current_name:
                        j.current_item = current_name[:500]
                    if j.status in {"paused", "cancelled"}:
                        final_status = j.status
                    db_u.commit()

        def _record_result(res: Dict[str, Any], total_elig_hint: Optional[int] = None) -> None:
            nonlocal completed_count, failed_count, dup_count, bytes_total
            nonlocal excerpts_extracted_total, excerpts_rejected_total, words_collected_total, processed_count, final_status
            st = res.get("status")
            b = int(res.get("bytes") or 0)
            with lock:
                bytes_total += b
                processed_count += 1
                excerpts_extracted_total += int(res.get("excerpts_extracted") or 0)
                excerpts_rejected_total += int(res.get("excerpts_rejected") or 0)
                words_collected_total += int(res.get("words_collected") or 0)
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
            cur_name = Path(res["local_path"]).name if res.get("local_path") else None
            _flush_job_stats(force=False, current_name=cur_name, total_eligible_override=total_elig_hint)

        # Phase 1 (+ Streaming Pipelined Phase 3 on PostgreSQL!):
        # On PostgreSQL, start downloading & extracting eligible files IMMEDIATELY as discovery yields them!
        use_streaming = (
            not is_sqlite
            and job_type != "discovery"
            and not skip_discovery
            and not already_discovered
            and not selected_sub_ids
        )

        if not skip_discovery and not already_discovered and not selected_sub_ids:
            # Derive upstream min_year / max_year from date_filter_cfg so adapters skip post-cutoff items BEFORE download!
            upstream_min_year: Optional[int] = None
            upstream_max_year: Optional[int] = None
            if isinstance(date_filter_cfg, dict):
                if date_filter_cfg.get("min_year") is not None:
                    upstream_min_year = int(date_filter_cfg["min_year"])
                elif date_filter_cfg.get("start_date"):
                    p_sd = parse_academic_date(str(date_filter_cfg["start_date"]))
                    upstream_min_year = p_sd.year
                if date_filter_cfg.get("max_year") is not None:
                    upstream_max_year = int(date_filter_cfg["max_year"])
                elif date_filter_cfg.get("end_date"):
                    p_ed = parse_academic_date(str(date_filter_cfg["end_date"]))
                    upstream_max_year = p_ed.year
                elif date_filter_cfg.get("before_date") or date_filter_cfg.get("cutoff_date"):
                    p_bd = parse_academic_date(str(date_filter_cfg.get("before_date") or date_filter_cfg.get("cutoff_date")))
                    if p_bd.year is not None:
                        upstream_max_year = p_bd.year - 1 if (p_bd.month == 1 and p_bd.day == 1) else p_bd.year
                elif date_filter_cfg.get("preset") == "pre_2021":
                    upstream_max_year = 2020

            with SessionLocal() as db:
                repo = db.get(Repository, repo_id)
                incremental = job_type == "incremental_sync"
                last_disc_commit = 0.0

                def _on_disc_progress(title: str, count: int) -> None:
                    nonlocal last_disc_commit
                    now_m = time.monotonic()
                    if count == 1 or count % 10 == 0 or (now_m - last_disc_commit) >= 1.5:
                        last_disc_commit = now_m
                        pj = db.get(HarvestingJob, job_id)
                        if pj:
                            pj.total_discovered = count
                            if not use_streaming:
                                pj.current_item = title[:500]
                        db.commit()

                if use_streaming:
                    in_flight: Dict[Any, int] = {}
                    max_in_flight = max(concurrency * 3, 12)
                    with SafeHttpClient(
                        rate_limit_rps=rate_limit_rps,
                        timeout=settings.download_timeout_seconds,
                        respect_robots_txt=respect_robots,
                        allow_private=allow_private,
                    ) as stream_client:
                        with ThreadPoolExecutor(max_workers=concurrency) as executor:
                            def _drain_done(block_until_below: Optional[int] = None) -> None:
                                while in_flight:
                                    done_futs = [f for f in list(in_flight.keys()) if f.done()]
                                    if done_futs:
                                        for dfut in done_futs:
                                            in_flight.pop(dfut, None)
                                            try:
                                                _record_result(dfut.result())
                                            except Exception as exc_f:
                                                _record_result({"status": "failed", "bytes": 0, "error": str(exc_f)})
                                    elif block_until_below is not None and len(in_flight) >= block_until_below:
                                        time.sleep(0.05)
                                    else:
                                        break

                            def _on_sub_persisted(sub_obj: AcademicSubmission) -> None:
                                if _targets_reached():
                                    return
                                if exclude_incompat_lic and sub_obj.rights_compatible_ml is not True:
                                    return
                                dates_map = get_submission_dates_map(sub_obj)
                                matched, _ = evaluate_date_filter(dates_map, date_filter_cfg)
                                if not matched:
                                    return
                                for f in sub_obj.files:
                                    if f.id in streamed_file_ids:
                                        continue
                                    if f.is_supplementary and not include_supp:
                                        continue
                                    fmt = (f.detected_format or "").lower()
                                    if allowed_fmt_set and fmt and fmt != "unknown" and fmt not in allowed_fmt_set:
                                        continue
                                    streamed_file_ids.add(f.id)
                                    _drain_done(block_until_below=max_in_flight)
                                    if _check_job_control_state(job_id) in {"paused", "cancelled"}:
                                        return
                                    fut = executor.submit(
                                        download_single_document,
                                        job_id=job_id,
                                        document_file_id=f.id,
                                        output_base_dir=out_dir,
                                        date_field=date_field,
                                        allowed_formats=allowed_formats,
                                        rate_limit_rps=rate_limit_rps,
                                        respect_robots_txt=respect_robots,
                                        max_retries=settings.max_retries,
                                        timeout_seconds=settings.download_timeout_seconds,
                                        max_file_size_bytes=settings.max_file_size_bytes,
                                        allow_private=allow_private,
                                        shared_client=stream_client,
                                        operating_mode=operating_mode,
                                        extraction_config=extraction_cfg,
                                    )
                                    in_flight[fut] = f.id
                                _drain_done()

                            disc_res = discover_repository_full(
                                db,
                                repo,
                                selected_community_ids=selected_comm_ids or None,
                                selected_collection_ids=selected_coll_ids or None,
                                incremental=incremental,
                                max_items=int(max_items) if max_items else None,
                                force_refresh_hierarchy=(job_type == "full_rescan"),
                                allow_private=allow_private,
                                rate_limit_rps=rate_limit_rps,
                                min_year=upstream_min_year,
                                max_year=upstream_max_year,
                                on_progress=_on_disc_progress,
                                on_submission_persisted=_on_sub_persisted,
                                should_stop=lambda: (
                                    _check_job_control_state(job_id) in {"paused", "cancelled"}
                                    or _targets_reached()
                                ),
                            )
                            # Drain all remaining in-flight downloads from streaming phase
                            for fut in as_completed(list(in_flight.keys())):
                                in_flight.pop(fut, None)
                                try:
                                    _record_result(fut.result())
                                except Exception as exc_f:
                                    _record_result({"status": "failed", "bytes": 0, "error": str(exc_f)})
                            _flush_job_stats(force=True)
                else:
                    disc_res = discover_repository_full(
                        db,
                        repo,
                        selected_community_ids=selected_comm_ids or None,
                        selected_collection_ids=selected_coll_ids or None,
                        incremental=incremental,
                        max_items=int(max_items) if max_items else None,
                        force_refresh_hierarchy=(job_type == "full_rescan"),
                        allow_private=allow_private,
                        rate_limit_rps=rate_limit_rps,
                        min_year=upstream_min_year,
                        max_year=upstream_max_year,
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

        # Check pause/cancel before Phase 2/3
        ctrl = _check_job_control_state(job_id, max_age_sec=0.0)
        if ctrl in {"paused", "cancelled"}:
            return {"status": ctrl}

        # Phase 2: Eligibility Filtering (catches any remaining eligible files not yet processed during streaming)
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
            all_eligible_count = len(eligible_files)
            remaining_file_ids = [f.id for f in eligible_files if f.id not in streamed_file_ids]
            job = db.get(HarvestingJob, job_id)
            if job:
                job.total_discovered = max(job.total_discovered, stats["total_scoped_submissions"])
                job.total_eligible = max(all_eligible_count, len(streamed_file_ids))
                job.current_stage = "downloading" if job_type != "discovery" else "completed"
                if job_type == "discovery":
                    job.status = "completed"
                    job.completed_at = datetime.now(timezone.utc)
                db.commit()

        if job_type == "discovery":
            return {"status": "completed", "eligible_files": all_eligible_count}

        # Phase 3: Concurrent Downloads / Excerpt Extraction for any remaining eligible files
        if remaining_file_ids and not _targets_reached():
            total_target_count = len(streamed_file_ids) + len(remaining_file_ids)
            with SafeHttpClient(
                rate_limit_rps=rate_limit_rps,
                timeout=settings.download_timeout_seconds,
                respect_robots_txt=respect_robots,
                allow_private=allow_private,
            ) as shared_client:
                with ThreadPoolExecutor(max_workers=concurrency) as executor:
                    future_map: Dict[Any, int] = {}
                    max_window = max(concurrency * 4, 16)
                    for fid in remaining_file_ids:
                        ctrl = _check_job_control_state(job_id)
                        if ctrl in {"paused", "cancelled"}:
                            final_status = ctrl
                            break
                        if _targets_reached():
                            break
                        while len(future_map) >= max_window:
                            done_now = [f for f in list(future_map.keys()) if f.done()]
                            if done_now:
                                for dfut in done_now:
                                    future_map.pop(dfut, None)
                                    _record_result(dfut.result(), total_elig_hint=total_target_count)
                            else:
                                time.sleep(0.05)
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
                            operating_mode=operating_mode,
                            extraction_config=extraction_cfg,
                        )
                        future_map[fut] = fid

                    for fut in as_completed(list(future_map.keys())):
                        future_map.pop(fut, None)
                        _record_result(fut.result(), total_elig_hint=total_target_count)
            _flush_job_stats(force=True, total_eligible_override=total_target_count)
        else:
            _flush_job_stats(force=True, total_eligible_override=max(all_eligible_count, len(streamed_file_ids)))

        file_ids = list(streamed_file_ids) + remaining_file_ids

        # Automatic cleanup of any leftover temporary files from this job
        if operating_mode == "excerpt_only":
            temp_root = get_temp_root(out_dir)
            for leftover in temp_root.glob(f"job_{job_id}_*"):
                leftover.unlink(missing_ok=True)
        cleanup_abandoned_temp_files(out_dir, max_age_seconds=3600)

        # Compute Section 14 target attainment & shortfall report (never counting failed/duplicate samples)
        shortfall_details: Dict[str, Any] = {}
        if collection_targets:
            shortfall_details["targets_configured"] = collection_targets
            shortfall_details["achieved"] = {
                "documents_processed": completed_count,
                "excerpts_accepted": excerpts_extracted_total,
                "words_collected": words_collected_total,
            }
            gaps: Dict[str, int] = {}
            if target_documents_limit and completed_count < int(target_documents_limit):
                gaps["documents_shortfall"] = int(target_documents_limit) - completed_count
            if target_excerpts_limit and excerpts_extracted_total < int(target_excerpts_limit):
                gaps["excerpts_shortfall"] = int(target_excerpts_limit) - excerpts_extracted_total
            if target_words_limit and words_collected_total < int(target_words_limit):
                gaps["words_shortfall"] = int(target_words_limit) - words_collected_total
            shortfall_details["shortfalls"] = gaps
            shortfall_details["target_met"] = len(gaps) == 0
            shortfall_details["excluded_causes"] = {
                "failed_downloads": failed_count,
                "duplicates_skipped": dup_count,
                "rejected_excerpts": excerpts_rejected_total,
            }

        with SessionLocal() as db:
            j = db.get(HarvestingJob, job_id)
            if j:
                if j.status in {"paused", "cancelled"}:
                    final_status = j.status
                else:
                    j.status = final_status
                j.current_stage = final_status
                j.shortfall_report = shortfall_details
                j.eta_seconds = 0 if final_status == "completed" else j.eta_seconds
                if final_status == "completed":
                    j.completed_at = datetime.now(timezone.utc)
                elif final_status == "paused":
                    j.paused_at = datetime.now(timezone.utc)
                db.commit()

        return {
            "status": final_status,
            "operating_mode": operating_mode,
            "total_eligible": len(file_ids),
            "completed": completed_count,
            "failed": failed_count,
            "duplicates": dup_count,
            "excerpts_extracted": excerpts_extracted_total,
            "excerpts_rejected": excerpts_rejected_total,
            "words_collected": words_collected_total,
            "bytes_transferred": bytes_total,
        }
    except Exception as exc:
        logger.exception("Harvesting job %s failed: %s", job_id, exc)
        cleanup_abandoned_temp_files(out_dir, max_age_seconds=1800)
        with SessionLocal() as db:
            j = db.get(HarvestingJob, job_id)
            if j:
                j.status = "failed"
                j.current_stage = "failed"
                j.error_summary = str(exc)
                j.completed_at = datetime.now(timezone.utc)
                db.commit()
        return {"status": "failed", "error": str(exc)}
