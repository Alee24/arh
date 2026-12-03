from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import or_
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
from backend.app.schemas.schemas import BulkExportRequest
from backend.app.services.export_service import (
    collect_document_metadata_rows,
    export_metadata,
    serialize_submission_metadata,
)

router = APIRouter(prefix="/api/documents", tags=["documents"])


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

    q = (
        db.query(DocumentFile)
        .join(AcademicSubmission, AcademicSubmission.id == DocumentFile.submission_id)
        .join(Repository, Repository.id == DocumentFile.repository_id)
        .join(Institution, Institution.id == Repository.institution_id)
    )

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
    if repository_id:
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

    total = q.count()
    items = (
        q.order_by(DocumentFile.updated_at.desc(), DocumentFile.id.desc())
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
    if not doc or not doc.local_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downloaded file not available.")
    settings = get_settings()
    file_path = Path(doc.local_path).resolve()
    try:
        file_path.relative_to(settings.data_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="File resides outside configured data directory.") from exc
    if not file_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found on disk.")
    return FileResponse(
        path=str(file_path),
        media_type=doc.mime_type or "application/octet-stream",
        filename=file_path.name,
        content_disposition_type="inline",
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
