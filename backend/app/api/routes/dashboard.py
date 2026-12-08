from __future__ import annotations

from pathlib import Path
import shutil
from collections import Counter
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user
from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DetectorResult,
    DocumentFile,
    ExtractedExcerpt,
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
    """Return all 17 Section 17 research dashboard metrics and distributions."""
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
    dup_doc_count = (
        db.query(func.count(DocumentFile.id))
        .filter(DocumentFile.is_duplicate == True)  # noqa: E712
        .scalar()
        or 0
    )
    storage_bytes = (
        db.query(func.coalesce(func.sum(DocumentFile.file_size_bytes), 0))
        .filter(DocumentFile.download_status == "completed", DocumentFile.local_path.isnot(None))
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

    # Excerpt corpus KPIs (Section 17)
    extracted_excerpts_count = (
        db.query(func.count(ExtractedExcerpt.id))
        .filter(ExtractedExcerpt.validation_status == "accepted")
        .scalar()
        or 0
    )
    rejected_excerpts_count = (
        db.query(func.count(ExtractedExcerpt.id))
        .filter(ExtractedExcerpt.validation_status == "rejected")
        .scalar()
        or 0
    )
    duplicate_excerpts_count = (
        db.query(func.count(ExtractedExcerpt.id))
        .filter(ExtractedExcerpt.is_duplicate == True)  # noqa: E712
        .scalar()
        or 0
    )
    total_collected_words = (
        db.query(func.coalesce(func.sum(ExtractedExcerpt.actual_word_count), 0))
        .filter(ExtractedExcerpt.validation_status == "accepted")
        .scalar()
        or 0
    )
    processed_docs_with_excerpts = (
        db.query(func.count(func.distinct(ExtractedExcerpt.document_file_id))).scalar() or 0
    )
    processed_documents_count = max(int(downloaded_count), int(processed_docs_with_excerpts))

    # Section 15 metrics: historical eligible docs, per-length counts, retained originals, temp storage
    eligible_historical_count = (
        db.query(func.count(func.distinct(DateMetadata.submission_id)))
        .filter(
            DateMetadata.date_role.in_(["publication", "accession", "submission", "availability"]),
            DateMetadata.year.isnot(None),
            DateMetadata.year < 2021,
        )
        .scalar()
        or 0
    )
    original_documents_retained = (
        db.query(func.count(DocumentFile.id))
        .filter(
            DocumentFile.download_status == "completed",
            DocumentFile.local_path.isnot(None),
            DocumentFile.is_supplementary == False,  # noqa: E712
        )
        .scalar()
        or 0
    )
    txt_files_count = (
        db.query(func.count(ExtractedExcerpt.id))
        .filter(
            ExtractedExcerpt.validation_status == "accepted",
            ExtractedExcerpt.text_file_path.isnot(None),
        )
        .scalar()
        or 0
    )
    imported_detector_results = db.query(func.count(DetectorResult.id)).scalar() or 0

    temp_storage_bytes = 0
    for sub_dir in (".arh_temp", ".arh_in_progress"):
        td = Path(settings.data_dir) / sub_dir
        if td.exists():
            for fp in td.rglob("*"):
                if fp.is_file():
                    try:
                        temp_storage_bytes += fp.stat().st_size
                    except OSError:
                        pass

    # Documents by publication year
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

    # Documents by institution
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

    # Documents by discipline
    disc_expr = func.coalesce(
        AcademicSubmission.academic_discipline,
        AcademicSubmission.department,
        "Multidisciplinary",
    )
    disc_rows = (
        db.query(disc_expr, func.count(AcademicSubmission.id))
        .group_by(disc_expr)
        .order_by(func.count(AcademicSubmission.id).desc())
        .limit(10)
        .all()
    )
    docs_by_discipline = [{"discipline": str(d), "count": int(c)} for d, c in disc_rows]

    # Documents by format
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

    # Excerpts by word length
    len_rows = (
        db.query(ExtractedExcerpt.target_word_count, func.count(ExtractedExcerpt.id))
        .filter(ExtractedExcerpt.validation_status == "accepted")
        .group_by(ExtractedExcerpt.target_word_count)
        .order_by(ExtractedExcerpt.target_word_count.asc())
        .all()
    )
    excerpts_by_length = [{"length": f"{int(L)} words", "count": int(c)} for L, c in len_rows]
    len_count_map = {int(L): int(c) for L, c in len_rows}

    # Excerpts by academic section
    sec_rows = (
        db.query(ExtractedExcerpt.section_name, func.count(ExtractedExcerpt.id))
        .filter(ExtractedExcerpt.validation_status == "accepted")
        .group_by(ExtractedExcerpt.section_name)
        .order_by(func.count(ExtractedExcerpt.id).desc())
        .limit(10)
        .all()
    )
    excerpts_by_section = [
        {"section": str(s).replace("_", " ").title(), "count": int(c)} for s, c in sec_rows
    ]

    # Text quality score distribution histogram
    q_scores = [
        float(r[0])
        for r in db.query(ExtractedExcerpt.quality_score).all()
        if r[0] is not None
    ]
    q_buckets = Counter()
    for qs in q_scores:
        if qs >= 0.90:
            q_buckets["0.90 - 1.00"] += 1
        elif qs >= 0.75:
            q_buckets["0.75 - 0.89"] += 1
        elif qs >= 0.55:
            q_buckets["0.55 - 0.74"] += 1
        else:
            q_buckets["< 0.55 (Rejected)"] += 1
    quality_distribution = [
        {"bucket": k, "count": q_buckets.get(k, 0)}
        for k in ("0.90 - 1.00", "0.75 - 0.89", "0.55 - 0.74", "< 0.55 (Rejected)")
    ]

    # Dataset split distribution
    split_rows = (
        db.query(func.coalesce(ExtractedExcerpt.dataset_split, "unassigned"), func.count(ExtractedExcerpt.id))
        .group_by(func.coalesce(ExtractedExcerpt.dataset_split, "unassigned"))
        .all()
    )
    split_distribution = [{"split": str(sp), "count": int(c)} for sp, c in split_rows]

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
            "operating_mode": j.operating_mode or "excerpt_only",
            "status": j.status,
            "total_eligible": j.total_eligible,
            "downloads_completed": j.downloads_completed,
            "downloads_failed": j.downloads_failed,
            "excerpts_extracted": j.excerpts_extracted or 0,
            "excerpts_rejected": j.excerpts_rejected or 0,
            "words_collected": j.words_collected or 0,
            "bytes_transferred": j.bytes_transferred,
            "download_speed_bps": j.download_speed_bps,
            "eta_seconds": j.eta_seconds,
            "current_stage": j.current_stage,
            "created_at": j.created_at.isoformat(),
        }
        for j in recent_jobs
    ]

    return {
        "metrics": {
            "registered_repositories": int(repo_count),
            "discovered_submissions": int(sub_count),
            "eligible_documents": int(eligible_count),
            "eligible_historical_documents": int(eligible_historical_count),
            "processed_documents": int(processed_documents_count),
            "downloaded_documents": int(downloaded_count),
            "original_documents_retained": int(original_documents_retained),
            "extracted_excerpts": int(extracted_excerpts_count),
            "extracted_100_words": len_count_map.get(100, 0),
            "extracted_250_words": len_count_map.get(250, 0),
            "extracted_500_words": len_count_map.get(500, 0),
            "extracted_1000_words": len_count_map.get(1000, 0),
            "txt_files_saved": int(txt_files_count),
            "imported_detector_results": int(imported_detector_results),
            "total_collected_words": int(total_collected_words),
            "rejected_samples": int(rejected_excerpts_count),
            "duplicate_samples": int(dup_doc_count + duplicate_excerpts_count),
            "failed_downloads": int(failed_count),
            "duplicate_documents": int(dup_doc_count),
            "total_storage_bytes": int(storage_bytes),
            "temp_storage_bytes": int(temp_storage_bytes),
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
        "documents_by_discipline": docs_by_discipline,
        "documents_by_format": docs_by_format,
        "excerpts_by_length": excerpts_by_length,
        "excerpts_by_section": excerpts_by_section,
        "quality_distribution": quality_distribution,
        "split_distribution": split_distribution,
        "recent_jobs": active_jobs,
    }
