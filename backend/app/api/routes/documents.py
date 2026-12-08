from __future__ import annotations

import os
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log
from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DocumentFile,
    Institution,
    Repository,
    User,
)
from backend.app.schemas.schemas import BulkDownloadFilesRequest, BulkExportRequest
from backend.app.services.export_service import (
    collect_document_metadata_rows,
    export_metadata,
    serialize_submission_metadata,
)
from repository_adapters.base import ACADEMIC_DOCUMENT_FORMATS, is_non_document_asset

router = APIRouter(prefix="/api/documents", tags=["documents"])


def _apply_document_only_filter(q):
    """Restrict queries strictly to actual research documents (PDF, DOCX, DOC, TXT, RTF, ODT, EPUB, TEX).
    Always excludes images, thumbnails, DSpace license files, and extracted-text artifacts."""
    return q.filter(
        DocumentFile.is_supplementary == False,  # noqa: E712
        DocumentFile.detected_format.in_(ACADEMIC_DOCUMENT_FORMATS),
        or_(
            DocumentFile.mime_type.is_(None),
            ~func.lower(DocumentFile.mime_type).like("image/%"),
        ),
        ~func.lower(DocumentFile.original_filename).like("%.jpg"),
        ~func.lower(DocumentFile.original_filename).like("%.jpeg"),
        ~func.lower(DocumentFile.original_filename).like("%.png"),
        ~func.lower(DocumentFile.original_filename).like("%.gif"),
        ~func.lower(DocumentFile.original_filename).like("%.webp"),
        ~func.lower(DocumentFile.original_filename).like("%.svg"),
        ~func.lower(DocumentFile.original_filename).like("%.pdf.txt"),
        func.lower(DocumentFile.original_filename) != "license.txt",
        func.lower(DocumentFile.original_filename) != "licence.txt",
        func.lower(DocumentFile.original_filename) != "license_rdf",
    )


def _build_filtered_documents_query(
    db: Session,
    *,
    search: Optional[str] = None,
    repository_id: Optional[int] = None,
    repository_ids: Optional[List[int]] = None,
    institution_id: Optional[int] = None,
    download_status: Optional[str] = None,
    detected_format: Optional[str] = None,
    year: Optional[int] = None,
    ml_compatible_only: bool = False,
):
    q = (
        db.query(DocumentFile)
        .join(AcademicSubmission, AcademicSubmission.id == DocumentFile.submission_id)
        .join(Repository, Repository.id == DocumentFile.repository_id)
        .join(Institution, Institution.id == Repository.institution_id)
    )
    q = _apply_document_only_filter(q)
    if search:
        term = f"%{search.strip()}%"
        q = q.filter(
            or_(
                AcademicSubmission.title.ilike(term),
                AcademicSubmission.abstract.ilike(term),
                AcademicSubmission.doi.ilike(term),
                DocumentFile.original_filename.ilike(term),
                Institution.name.ilike(term),
            )
        )
    if repository_ids:
        q = q.filter(DocumentFile.repository_id.in_(repository_ids))
    elif repository_id:
        q = q.filter(DocumentFile.repository_id == repository_id)
    if institution_id:
        q = q.filter(Repository.institution_id == institution_id)
    if download_status:
        q = q.filter(DocumentFile.download_status == download_status)
    if detected_format:
        q = q.filter(DocumentFile.detected_format == detected_format.lower())
    if ml_compatible_only:
        q = q.filter(AcademicSubmission.rights_compatible_ml == True)  # noqa: E712
    if year:
        q = q.join(DateMetadata, DateMetadata.submission_id == AcademicSubmission.id).filter(
            DateMetadata.date_role == "publication",
            DateMetadata.year == year,
        )
    return q


def _resolve_verified_file_path(doc: DocumentFile) -> Path:
    if not doc or not doc.local_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downloaded file not available.")
    settings = get_settings()
    file_path = Path(doc.local_path).resolve()
    try:
        file_path.relative_to(settings.data_dir.resolve())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="File resides outside configured data directory.",
        ) from exc
    if not file_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found on disk.")
    return file_path


def _unlink_safe(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


@router.get("")
def list_documents(
    search: Optional[str] = None,
    repository_id: Optional[int] = None,
    institution_id: Optional[int] = None,
    download_status: Optional[str] = None,
    detected_format: Optional[str] = None,
    year: Optional[int] = None,
    ml_compatible_only: bool = False,
    page: int = 1,
    page_size: int = 25,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    page = max(page, 1)
    page_size = max(1, min(page_size, 200))

    q = _build_filtered_documents_query(
        db,
        search=search,
        repository_id=repository_id,
        institution_id=institution_id,
        download_status=download_status,
        detected_format=detected_format,
        year=year,
        ml_compatible_only=ml_compatible_only,
    )

    total = q.count()
    completed_total = q.filter(
        DocumentFile.download_status == "completed",
        DocumentFile.local_path.isnot(None),
    ).count()
    status_priority = case((DocumentFile.download_status == "completed", 0), else_=1)
    items = (
        q.order_by(status_priority.asc(), DocumentFile.updated_at.desc(), DocumentFile.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    rows = [serialize_submission_metadata(f.submission, f) for f in items]
    # Keep list response lean (omit large raw_metadata from table listing; returned in detail endpoint)
    for r in rows:
        r.pop("raw_metadata", None)
        r.pop("normalized_metadata", None)

    return {
        "total": total,
        "completed_total": completed_total,
        "page": page,
        "page_size": page_size,
        "total_pages": max((total + page_size - 1) // page_size, 1),
        "items": rows,
    }


@router.get("/{doc_id}")
def get_document_detail(
    doc_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    doc = db.get(DocumentFile, doc_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    data = serialize_submission_metadata(doc.submission, doc)
    data.update(
        {
            "validation_status": doc.validation_status,
            "is_supplementary": doc.is_supplementary,
            "is_duplicate": doc.is_duplicate,
            "duplicate_of_file_id": doc.duplicate_of_file_id,
            "page_count": doc.page_count,
            "word_count": doc.word_count,
            "char_count": doc.char_count,
            "detected_language": doc.detected_language,
            "extraction_quality_score": doc.extraction_quality_score,
            "used_ocr": doc.used_ocr,
            "last_error": doc.last_error,
            "extracted_text_preview": (
                Path(doc.extracted_text_path).read_text(encoding="utf-8", errors="replace")[:4000]
                if doc.extracted_text_path and Path(doc.extracted_text_path).exists()
                else None
            ),
        }
    )
    return data


@router.get("/{doc_id}/preview")
def preview_document_file(
    doc_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(DocumentFile, doc_id)
    file_path = _resolve_verified_file_path(doc)
    return FileResponse(
        path=str(file_path),
        media_type=doc.mime_type or "application/octet-stream",
        filename=file_path.name,
        content_disposition_type="inline",
    )


@router.get("/{doc_id}/download")
def download_single_document_file(
    doc_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.get(DocumentFile, doc_id)
    file_path = _resolve_verified_file_path(doc)
    record_audit_log(
        db,
        user_id=user.id,
        action="documents.file_downloaded",
        resource_type="document_file",
        resource_id=str(doc.id),
        request=request,
        details={"filename": file_path.name, "size_bytes": doc.file_size_bytes},
    )
    db.commit()
    return FileResponse(
        path=str(file_path),
        media_type=doc.mime_type or "application/octet-stream",
        filename=file_path.name,
        content_disposition_type="attachment",
    )


@router.post("/download-files")
def download_bulk_document_files(
    payload: BulkDownloadFilesRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Package actual harvested academic document files (PDF, DOCX, DOC, TXT, RTF, ODT, EPUB)
    into a disk-backed streaming ZIP archive. Never includes images, thumbnails, or metadata files.
    Uses ZIP_STORED (zero redundant re-compression of PDFs/DOCXs) and streams from a
    temporary file so large corpora never exhaust server RAM.
    """
    settings = get_settings()
    data_root = settings.data_dir.resolve()

    if payload.document_ids and not payload.download_all_matching:
        docs = (
            _apply_document_only_filter(db.query(DocumentFile))
            .filter(
                DocumentFile.id.in_(payload.document_ids),
                DocumentFile.download_status == "completed",
                DocumentFile.local_path.isnot(None),
            )
            .order_by(DocumentFile.id.asc())
            .all()
        )
    else:
        q = _build_filtered_documents_query(
            db,
            search=payload.search,
            repository_id=payload.repository_id,
            repository_ids=payload.repository_ids,
            institution_id=payload.institution_id,
            download_status="completed",
            detected_format=payload.detected_format,
            year=payload.year,
            ml_compatible_only=payload.ml_compatible_only,
        ).filter(DocumentFile.local_path.isnot(None))
        docs = q.order_by(DocumentFile.id.asc()).all()

    if not docs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No successfully downloaded document files match your selection.",
        )

    tmp_fd, tmp_zip_path = tempfile.mkstemp(prefix="arh_files_", suffix=".zip")
    os.close(tmp_fd)

    included_count = 0
    total_bytes = 0
    seen_arcnames: set[str] = set()
    seen_realpaths: set[str] = set()

    try:
        with zipfile.ZipFile(tmp_zip_path, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for doc in docs:
                if not doc.local_path:
                    continue
                real_path = Path(doc.local_path).resolve()
                try:
                    rel_path = real_path.relative_to(data_root)
                except ValueError:
                    continue
                if not real_path.is_file():
                    continue
                if is_non_document_asset(real_path.name, None, doc.mime_type):
                    continue
                real_key = str(real_path)
                if real_key in seen_realpaths:
                    continue
                seen_realpaths.add(real_key)

                arcname = rel_path.as_posix() if payload.preserve_folders else real_path.name
                if arcname in seen_arcnames:
                    stem = Path(arcname).stem
                    suffix = Path(arcname).suffix
                    parent = Path(arcname).parent.as_posix()
                    candidate = f"{stem}_{doc.id}{suffix}"
                    arcname = f"{parent}/{candidate}" if parent and parent != "." else candidate
                seen_arcnames.add(arcname)

                zf.write(real_path, arcname=arcname)
                fsize = real_path.stat().st_size
                total_bytes += fsize
                included_count += 1

            if included_count == 0:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Selected documents were not found on server storage.",
                )
    except Exception:
        _unlink_safe(tmp_zip_path)
        raise

    record_audit_log(
        db,
        user_id=user.id,
        action="documents.bulk_files_downloaded",
        resource_type="document_file",
        request=request,
        details={
            "file_count": included_count,
            "total_bytes": total_bytes,
            "repository_id": payload.repository_id,
            "download_all_matching": payload.download_all_matching,
        },
    )
    db.commit()

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    scope_tag = "all_repositories"
    if payload.repository_ids and len(payload.repository_ids) == 1:
        repo = db.get(Repository, payload.repository_ids[0])
        if repo and repo.name:
            slug = re.sub(r"[^A-Za-z0-9]+", "_", repo.name).strip("_")[:48]
            scope_tag = slug or f"repo_{payload.repository_ids[0]}"
    elif payload.repository_ids and len(payload.repository_ids) > 1:
        scope_tag = f"{len(payload.repository_ids)}_repositories"
    elif payload.repository_id:
        repo = db.get(Repository, payload.repository_id)
        if repo and repo.name:
            slug = re.sub(r"[^A-Za-z0-9]+", "_", repo.name).strip("_")[:48]
            scope_tag = slug or f"repo_{payload.repository_id}"
        else:
            scope_tag = f"repo_{payload.repository_id}"
    download_name = f"{scope_tag}_documents_{ts}.zip"

    return FileResponse(
        path=tmp_zip_path,
        media_type="application/zip",
        filename=download_name,
        content_disposition_type="attachment",
        background=BackgroundTask(_unlink_safe, tmp_zip_path),
    )


@router.post("/export")
def export_documents_metadata(
    payload: BulkExportRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    rows = collect_document_metadata_rows(
        db,
        document_ids=payload.document_ids,
        repository_id=payload.repository_id,
    )
    content, media_type, ext = export_metadata(rows, payload.format)
    record_audit_log(
        db,
        user_id=user.id,
        action="documents.metadata_exported",
        resource_type="document_file",
        request=request,
        details={"format": ext, "record_count": len(rows)},
    )
    db.commit()
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="arh_metadata_export.{ext}"'},
    )
