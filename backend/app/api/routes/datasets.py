from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.models.models import (
    DatasetLabel,
    DatasetMembership,
    ProcessingJob,
    ResearchDataset,
    User,
)
from backend.app.schemas.schemas import CreateDatasetRequest, ReviewLabelRequest
from workers.tasks import dispatch_dataset_build

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


def _serialize_dataset(ds: ResearchDataset) -> Dict[str, Any]:
    return {
        "id": ds.id,
        "name": ds.name,
        "version": ds.version,
        "description": ds.description,
        "status": ds.status,
        "filter_config": ds.filter_config,
        "text_processing_config": ds.text_processing_config,
        "split_config": ds.split_config,
        "cutoff_date": ds.cutoff_date,
        "random_seed": ds.random_seed,
        "software_version": ds.software_version,
        "total_documents": ds.total_documents,
        "total_paragraphs": ds.total_paragraphs,
        "total_excerpts": ds.total_excerpts or 0,
        "total_words": ds.total_words or 0,
        "export_dir": ds.export_dir,
        "has_manifest": bool(ds.manifest_path and Path(ds.manifest_path).exists()),
        "has_methodology": bool(ds.methodology_path and Path(ds.methodology_path).exists()),
        "created_at": ds.created_at.isoformat(),
        "updated_at": ds.updated_at.isoformat(),
    }


@router.get("")
def list_datasets(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    rows = db.query(ResearchDataset).order_by(ResearchDataset.created_at.desc()).all()
    return [_serialize_dataset(r) for r in rows]


@router.get("/{dataset_id}")
def get_dataset(
    dataset_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ds = db.get(ResearchDataset, dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
    return _serialize_dataset(ds)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_dataset(
    payload: CreateDatasetRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    existing = (
        db.query(ResearchDataset)
        .filter(ResearchDataset.name == payload.name.strip(), ResearchDataset.version == payload.version.strip())
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Dataset '{payload.name}' version '{payload.version}' already exists.",
        )

    settings = get_settings()
    ds = ResearchDataset(
        name=payload.name.strip(),
        version=payload.version.strip(),
        description=payload.description,
        created_by_user_id=user.id,
        status="draft",
        filter_config=payload.filter_config,
        text_processing_config=payload.text_processing_config,
        split_config=payload.split_config,
        cutoff_date=payload.cutoff_date,
        random_seed=payload.random_seed,
        software_version=settings.app_version,
    )
    db.add(ds)
    db.flush()

    pjob_id = None
    if payload.auto_build:
        pjob = ProcessingJob(
            dataset_id=ds.id,
            created_by_user_id=user.id,
            job_type="build_dataset",
            status="queued",
            config={
                "filter_config": ds.filter_config,
                "text_processing_config": ds.text_processing_config,
                "split_config": ds.split_config,
            },
        )
        db.add(pjob)
        db.flush()
        pjob_id = pjob.id

    record_audit_log(
        db,
        user_id=user.id,
        action="dataset.created",
        resource_type="research_dataset",
        resource_id=str(ds.id),
        request=request,
        details={"name": ds.name, "version": ds.version},
    )
    db.commit()

    if payload.auto_build:
        dispatch_dataset_build(ds.id, processing_job_id=pjob_id)
        db.refresh(ds)

    return _serialize_dataset(ds)


@router.post("/{dataset_id}/build")
def trigger_dataset_build(
    dataset_id: int,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ds = db.get(ResearchDataset, dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
    pjob = ProcessingJob(
        dataset_id=ds.id,
        created_by_user_id=user.id,
        job_type="build_dataset",
        status="queued",
    )
    db.add(pjob)
    db.flush()
    record_audit_log(db, user_id=user.id, action="dataset.build_started", resource_type="research_dataset", resource_id=str(ds.id), request=request)
    db.commit()
    dispatch_dataset_build(ds.id, processing_job_id=pjob.id)
    db.refresh(ds)
    return _serialize_dataset(ds)


@router.get("/{dataset_id}/labels")
def list_dataset_labels(
    dataset_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    labels = (
        db.query(DatasetLabel)
        .filter(DatasetLabel.dataset_id == dataset_id)
        .order_by(DatasetLabel.id.asc())
        .all()
    )
    return [
        {
            "id": l.id,
            "dataset_id": l.dataset_id,
            "document_file_id": l.document_file_id,
            "submission_id": l.submission_id,
            "title": l.submission.title if l.submission else None,
            "label": l.label,
            "provenance_source": l.provenance_source,
            "evidence": l.evidence,
            "review_status": l.review_status,
            "review_notes": l.review_notes,
            "reviewed_at": l.reviewed_at.isoformat() if l.reviewed_at else None,
        }
        for l in labels
    ]


@router.patch("/{dataset_id}/labels/{label_id}")
def review_dataset_label(
    dataset_id: int,
    label_id: int,
    payload: ReviewLabelRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    lbl = (
        db.query(DatasetLabel)
        .filter(DatasetLabel.id == label_id, DatasetLabel.dataset_id == dataset_id)
        .first()
    )
    if not lbl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset label not found.")
    lbl.label = payload.label
    lbl.review_status = payload.review_status
    lbl.review_notes = payload.review_notes
    lbl.reviewed_by_user_id = user.id
    lbl.reviewed_at = datetime.now(timezone.utc)
    record_audit_log(
        db,
        user_id=user.id,
        action="dataset.label_reviewed",
        resource_type="dataset_label",
        resource_id=str(lbl.id),
        request=request,
        details={"label": payload.label, "review_status": payload.review_status},
    )
    db.commit()
    return {
        "id": lbl.id,
        "label": lbl.label,
        "review_status": lbl.review_status,
        "review_notes": lbl.review_notes,
        "reviewed_at": lbl.reviewed_at.isoformat() if lbl.reviewed_at else None,
    }


@router.get("/{dataset_id}/members")
def list_dataset_members(
    dataset_id: int,
    unit_level: str = "document",
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    rows = (
        db.query(DatasetMembership)
        .filter(DatasetMembership.dataset_id == dataset_id, DatasetMembership.unit_level == unit_level)
        .order_by(DatasetMembership.split.asc(), DatasetMembership.id.asc())
        .all()
    )
    return [
        {
            "id": m.id,
            "document_file_id": m.document_file_id,
            "submission_id": m.submission_id,
            "title": m.submission.title if m.submission else None,
            "split": m.split,
            "group_key": m.group_key,
            "unit_level": m.unit_level,
            "unit_count": m.unit_count,
            "duplicate_cluster_id": m.duplicate_cluster_id,
            "included": m.included,
            "exclusion_reason": m.exclusion_reason,
        }
        for m in rows
    ]


@router.get("/{dataset_id}/manifest")
def get_dataset_manifest(
    dataset_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ds = db.get(ResearchDataset, dataset_id)
    if not ds or not ds.manifest_path or not Path(ds.manifest_path).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset manifest not generated yet.")
    return json.loads(Path(ds.manifest_path).read_text(encoding="utf-8"))


@router.get("/{dataset_id}/methodology")
def get_dataset_methodology(
    dataset_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, str]:
    ds = db.get(ResearchDataset, dataset_id)
    if not ds or not ds.methodology_path or not Path(ds.methodology_path).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Methodology summary not generated yet.")
    return {"markdown": Path(ds.methodology_path).read_text(encoding="utf-8")}


@router.get("/{dataset_id}/download-bundle")
def download_dataset_bundle(
    dataset_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    ds = db.get(ResearchDataset, dataset_id)
    if not ds or not ds.export_dir or not Path(ds.export_dir).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset export directory not found.")
    export_root = Path(ds.export_dir).resolve()
    settings = get_settings()
    try:
        export_root.relative_to(settings.data_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid dataset directory.") from exc

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(export_root.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, arcname=str(file_path.relative_to(export_root)))
    buf.seek(0)
    filename = f"{ds.name.replace(' ', '_')}_v{ds.version}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
