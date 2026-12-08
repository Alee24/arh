from __future__ import annotations

from collections import defaultdict
import json
import os
import shutil
import statistics
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, safe_resolve_within
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DetectorResult,
    DocumentFile,
    DocumentSection,
    ExcerptRevision,
    ExtractedExcerpt,
    Institution,
    Repository,
    User,
)
from backend.app.schemas.schemas import (
    ExportExcerptsRequest,
    ExtractFromDocumentsRequest,
    ExtractionConfigSchema,
    LocalDirectoryProcessRequest,
    ReExtractExcerptRequest,
    ReviewExcerptRequest,
)
from backend.app.services.content_exclusion import anonymize_pii_text, detect_pii_in_text
from backend.app.services.corpus_pipeline import (
    DEFAULT_EXTRACTION_CONFIG,
    EXCERPT_CSV_COLUMNS,
    export_excerpts_dataset_bundle,
    get_temp_root,
    infer_discipline,
    infer_faculty,
    process_local_file_for_excerpts,
    serialize_excerpt_to_csv_row,
)
from backend.app.services.date_service import parse_academic_date
from backend.app.services.discovery_service import get_or_create_institution
from backend.app.services.excerpt_engine import count_words
from backend.app.services.file_validator import validate_downloaded_file
from backend.app.services.quality_dedup_service import compute_simhash64, compute_text_sha256, evaluate_excerpt_quality
from backend.app.services.research_export_service import (
    DETECTOR_TESTING_CSV_COLUMNS,
    RESEARCH_CSV_COLUMNS,
    build_excerpt_txt_filename,
    export_research_dataset_bundle,
    export_txt_zip_archive,
    format_document_code,
    import_detector_results_file,
    serialize_detector_testing_rows,
    serialize_excerpt_research_row,
)
from backend.app.services.stylometrics_service import (
    FEATURE_DIMENSIONS,
    STYLOMETRIC_AI_CSV_COLUMNS,
    extract_linguistic_features,
    extract_linguistic_features_batch,
    flatten_stylometric_and_ai_columns,
    is_current_feature_schema,
)

router = APIRouter(prefix="/api/excerpts", tags=["excerpts"])


def _unlink_path(p: str) -> None:
    try:
        path = Path(p)
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _serialize_excerpt(ex: ExtractedExcerpt, *, include_detail: bool = False) -> Dict[str, Any]:
    row = serialize_excerpt_to_csv_row(ex)
    feats = ex.linguistic_features if isinstance(ex.linguistic_features, dict) else {}
    ai_info = feats.get("ai_predictability") if isinstance(feats.get("ai_predictability"), dict) else {}
    burst_info = feats.get("sentence_length_burstiness") if isinstance(feats.get("sentence_length_burstiness"), dict) else {}
    read_info = feats.get("readability_scores") if isinstance(feats.get("readability_scores"), dict) else {}

    df_obj = ex.document_file
    has_original_file = bool(df_obj and df_obj.local_path and Path(df_obj.local_path).is_file())
    det_res = [
        {
            "id": dr.id,
            "detector_name": dr.detector_name,
            "detector_version": dr.detector_version,
            "ai_score": dr.ai_score,
            "predicted_label": dr.predicted_label,
            "classification_threshold": dr.classification_threshold,
            "detection_date": dr.detection_date,
            "detection_status": dr.detection_status,
            "notes": dr.notes,
        }
        for dr in (ex.detector_results or [])
    ]

    payload: Dict[str, Any] = {
        "id": ex.id,
        **row,
        "document_code": format_document_code(ex.document_file_id),
        "parent_passage_id": ex.parent_passage_id or ex.overlap_group_id or "",
        "text_file_path": ex.text_file_path or "",
        "date_flag": ex.date_flag or "",
        "has_original_file": has_original_file,
        "original_excerpt_text": ex.original_excerpt_text,
        "validation_status": ex.validation_status,
        "rejection_reasons": ex.rejection_reasons or [],
        "contamination_flags": ex.contamination_flags or [],
        "is_duplicate": ex.is_duplicate,
        "is_nested": ex.is_nested,
        "pii_detected": ex.pii_detected,
        "pii_types": ex.pii_types or [],
        "review_notes": ex.review_notes,
        "reviewed_at": ex.reviewed_at.isoformat() if ex.reviewed_at else None,
        "harvesting_job_id": ex.harvesting_job_id,
        "dataset_id": ex.dataset_id,
        "repository_id": ex.repository_id,
        "has_linguistic_features": bool(ex.linguistic_features),
        "ai_predictability_score": ai_info.get("ai_predictability_score"),
        "ai_predictability_pct": ai_info.get("ai_predictability_pct"),
        "ai_predictability_band": ai_info.get("ai_predictability_band"),
        "stylo_mattr": feats.get("mattr"),
        "stylo_mtld": feats.get("mtld"),
        "stylo_heylighen_formality_f": (feats.get("register_formality") or {}).get("heylighen_formality_f"),
        "ling_passive_voice_ratio": (feats.get("syntactic_complexity") or {}).get("passive_voice_ratio"),
        "ling_burstiness_index": burst_info.get("burstiness_index"),
        "ling_burstiness_cv": burst_info.get("coefficient_of_variation"),
        "ling_flesch_reading_ease": read_info.get("flesch_reading_ease"),
        "ai_shannon_token_entropy": ai_info.get("shannon_token_entropy"),
        "detector_results": det_res,
    }
    if include_detail:
        payload["quality_metrics"] = ex.quality_metrics or {}
        payload["linguistic_features"] = ex.linguistic_features
        payload["flat_features"] = flatten_stylometric_and_ai_columns(ex.linguistic_features)
        payload["feature_dimensions"] = FEATURE_DIMENSIONS
        payload["revisions"] = [
            {
                "id": rev.id,
                "action": rev.action,
                "previous_text": rev.previous_text,
                "new_text": rev.new_text,
                "previous_status": rev.previous_status,
                "new_status": rev.new_status,
                "notes": rev.notes,
                "created_at": rev.created_at.isoformat(),
            }
            for rev in sorted(ex.revisions, key=lambda r: r.created_at, reverse=True)
        ]
    return payload


def _get_or_create_local_repository(db: Session, institution_name: str) -> Repository:
    inst = get_or_create_institution(db, institution_name or "Local Research Corpus")
    entry_url = f"local://uploads/{inst.id}"
    repo = db.query(Repository).filter(Repository.entry_url == entry_url).first()
    if not repo:
        repo = Repository(
            institution_id=inst.id,
            name=f"{inst.name} (Local Documents)",
            base_url=entry_url,
            entry_url=entry_url,
            scope_type="local_upload",
            platform_type="local_documents",
            discovery_strategy="local_upload",
            allowed_formats=["pdf", "docx", "doc", "txt", "rtf", "odt"],
            respect_robots_txt=False,
        )
        db.add(repo)
        db.flush()
    return repo


def _register_local_document_and_extract(
    db: Session,
    *,
    repo: Repository,
    file_path: Path,
    original_filename: str,
    title: Optional[str] = None,
    academic_discipline: Optional[str] = None,
    publication_date: Optional[str] = None,
    extraction_config: Dict[str, Any],
    delete_source_after: bool,
) -> Dict[str, Any]:
    val = validate_downloaded_file(
        file_path,
        allowed_formats=["pdf", "docx", "doc", "txt", "rtf", "odt"],
    )
    if not val.is_valid:
        if delete_source_after:
            file_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File '{original_filename}' rejected ({val.validation_status}): {val.error_message}",
        )

    ext_id = f"local-{val.sha256_checksum[:24]}"
    sub = (
        db.query(AcademicSubmission)
        .filter(AcademicSubmission.repository_id == repo.id, AcademicSubmission.external_id == ext_id)
        .first()
    )
    if not sub:
        sub = AcademicSubmission(
            repository_id=repo.id,
            external_id=ext_id,
            title=title or Path(original_filename).stem.replace("_", " ").strip() or original_filename,
            academic_discipline=academic_discipline,
            document_type="local_academic_document",
            submission_url=f"{repo.entry_url}/{ext_id}",
            rights_statement="Local researcher-supplied corpus document",
            rights_compatible_ml=True,
        )
        db.add(sub)
        db.flush()

    if publication_date:
        pd = parse_academic_date(publication_date, source_field="local_upload.publication_date")
        existing_dm = (
            db.query(DateMetadata)
            .filter(DateMetadata.submission_id == sub.id, DateMetadata.date_role == "publication")
            .first()
        )
        if not existing_dm:
            db.add(
                DateMetadata(
                    submission_id=sub.id,
                    date_role="publication",
                    raw_value=pd.raw_value,
                    normalized_iso=pd.normalized_iso,
                    year=pd.year,
                    month=pd.month,
                    day=pd.day,
                    precision=pd.precision,
                    source_field=pd.source_field,
                    provenance_note=pd.provenance_note,
                    is_ambiguous=pd.is_ambiguous,
                )
            )

    retained_path: Optional[str] = None
    working_path = file_path
    if not delete_source_after:
        settings = get_settings()
        dest_dir = settings.data_dir / "original_documents" / "Local_Uploads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{val.sha256_checksum[:12]}_{Path(original_filename).name}"
        if file_path.resolve() != dest.resolve():
            shutil.copy2(file_path, dest)
        retained_path = str(dest)
        working_path = dest

    dl_url = f"{repo.entry_url}/files/{val.sha256_checksum}"
    df = (
        db.query(DocumentFile)
        .filter(DocumentFile.submission_id == sub.id, DocumentFile.download_url == dl_url)
        .first()
    )
    if not df:
        df = DocumentFile(
            submission_id=sub.id,
            repository_id=repo.id,
            external_id=val.sha256_checksum[:24],
            original_filename=original_filename,
            download_url=dl_url,
            mime_type=val.mime_type,
            detected_format=val.detected_format,
            file_size_bytes=val.file_size_bytes,
            sha256_checksum=val.sha256_checksum,
            local_path=retained_path,
            download_status="completed",
            validation_status="valid",
            page_count=val.page_count,
            downloaded_at=datetime.now(timezone.utc),
        )
        db.add(df)
        db.flush()
    else:
        df.local_path = retained_path or df.local_path
        df.download_status = "completed"
        df.validation_status = "valid"

    db.commit()

    return process_local_file_for_excerpts(
        db,
        file_path=working_path,
        doc_file=df,
        submission=sub,
        repository=repo,
        extraction_config=extraction_config,
        delete_source_after=delete_source_after,
    )


@router.get("")
def list_excerpts(
    search: Optional[str] = None,
    repository_id: Optional[int] = None,
    harvesting_job_id: Optional[int] = None,
    dataset_id: Optional[int] = None,
    target_word_count: Optional[int] = None,
    section_name: Optional[str] = None,
    validation_status: Optional[str] = None,
    verification_status: Optional[str] = None,
    authorship_label: Optional[str] = None,
    language: Optional[str] = None,
    min_quality: Optional[float] = None,
    duplicates_only: bool = False,
    page: int = 1,
    page_size: int = 25,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    page = max(1, page)
    page_size = max(1, min(page_size, 200))

    q = db.query(ExtractedExcerpt).join(AcademicSubmission, AcademicSubmission.id == ExtractedExcerpt.submission_id)
    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.filter(
            or_(
                ExtractedExcerpt.excerpt_text.ilike(term),
                ExtractedExcerpt.sample_id.ilike(term),
                AcademicSubmission.title.ilike(term),
                ExtractedExcerpt.section_name.ilike(term),
            )
        )
    if repository_id:
        q = q.filter(ExtractedExcerpt.repository_id == repository_id)
    if harvesting_job_id:
        q = q.filter(ExtractedExcerpt.harvesting_job_id == harvesting_job_id)
    if dataset_id:
        q = q.filter(ExtractedExcerpt.dataset_id == dataset_id)
    if target_word_count:
        q = q.filter(ExtractedExcerpt.target_word_count == target_word_count)
    if section_name:
        q = q.filter(ExtractedExcerpt.section_name == section_name)
    if validation_status:
        q = q.filter(ExtractedExcerpt.validation_status == validation_status)
    if verification_status:
        q = q.filter(ExtractedExcerpt.verification_status == verification_status)
    if authorship_label:
        q = q.filter(ExtractedExcerpt.authorship_label == authorship_label)
    if language:
        q = q.filter(ExtractedExcerpt.language == language)
    if min_quality is not None:
        q = q.filter(ExtractedExcerpt.quality_score >= min_quality)
    if duplicates_only:
        q = q.filter(ExtractedExcerpt.is_duplicate == True)  # noqa: E712

    total = q.count()
    accepted_count = q.filter(ExtractedExcerpt.validation_status == "accepted").count()
    rejected_count = q.filter(ExtractedExcerpt.validation_status == "rejected").count()
    items = (
        q.order_by(ExtractedExcerpt.created_at.desc(), ExtractedExcerpt.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "total": total,
        "accepted_total": accepted_count,
        "rejected_total": rejected_count,
        "page": page,
        "page_size": page_size,
        "total_pages": max((total + page_size - 1) // page_size, 1),
        "items": [_serialize_excerpt(e) for e in items],
    }


@router.get("/feature-catalog")
def get_stylometric_feature_catalog(
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Return the full catalog of stylometric, linguistic & information-theoretic features."""
    return {
        "total_features": len(STYLOMETRIC_AI_CSV_COLUMNS),
        "columns": STYLOMETRIC_AI_CSV_COLUMNS,
        "dimensions": FEATURE_DIMENSIONS,
    }


@router.get("/by-document")
def list_excerpts_by_document(
    search: Optional[str] = None,
    repository_id: Optional[int] = None,
    target_word_count: Optional[int] = None,
    validation_status: Optional[str] = "accepted",
    page: int = 1,
    page_size: int = 20,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Return excerpts grouped by their source academic document, with all created word lengths
    (100w, 250w, 500w, 1000w), stylometric summaries, and any imported external AI detector scores."""
    q = db.query(ExtractedExcerpt).join(AcademicSubmission, AcademicSubmission.id == ExtractedExcerpt.submission_id)
    if validation_status:
        q = q.filter(ExtractedExcerpt.validation_status == validation_status)
    if repository_id:
        q = q.filter(ExtractedExcerpt.repository_id == repository_id)
    if target_word_count:
        q = q.filter(ExtractedExcerpt.target_word_count == target_word_count)
    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.filter(
            or_(
                AcademicSubmission.title.ilike(term),
                ExtractedExcerpt.sample_id.ilike(term),
                ExtractedExcerpt.section_name.ilike(term),
                ExtractedExcerpt.excerpt_text.ilike(term),
            )
        )

    all_rows = q.order_by(ExtractedExcerpt.document_file_id.desc(), ExtractedExcerpt.target_word_count.asc()).all()
    by_doc: Dict[int, List[ExtractedExcerpt]] = defaultdict(list)
    for ex in all_rows:
        by_doc[ex.document_file_id].append(ex)

    docs_out: List[Dict[str, Any]] = []
    for doc_id, doc_exs in by_doc.items():
        rep = doc_exs[0]
        serialized = [_serialize_excerpt(e, include_detail=False) for e in doc_exs]
        mtld_vals = [float(x["stylo_mtld"]) for x in serialized if isinstance(x.get("stylo_mtld"), (int, float))]
        burst_vals = [float(x["ling_burstiness_cv"]) for x in serialized if isinstance(x.get("ling_burstiness_cv"), (int, float))]
        form_vals = [float(x["stylo_heylighen_formality_f"]) for x in serialized if isinstance(x.get("stylo_heylighen_formality_f"), (int, float))]
        pass_vals = [float(x["ling_passive_voice_ratio"]) for x in serialized if isinstance(x.get("ling_passive_voice_ratio"), (int, float))]
        ent_vals = [float(x["ai_shannon_token_entropy"]) for x in serialized if isinstance(x.get("ai_shannon_token_entropy"), (int, float))]
        pred_vals = [float(x["ai_predictability_pct"]) for x in serialized if isinstance(x.get("ai_predictability_pct"), (int, float))]

        docs_out.append(
            {
                "document_file_id": doc_id,
                "document_code": format_document_code(doc_id),
                "title": serialized[0].get("document_title") or f"Document #{doc_id}",
                "institution": serialized[0].get("institution") or "",
                "academic_discipline": serialized[0].get("academic_discipline") or "",
                "publication_date": serialized[0].get("publication_date") or "",
                "submission_url": serialized[0].get("submission_url") or "",
                "has_original_file": serialized[0].get("has_original_file", False),
                "word_lengths": sorted({int(e.target_word_count) for e in doc_exs}),
                "excerpt_count": len(serialized),
                "doc_stylo_summary": {
                    "mtld": round(statistics.fmean(mtld_vals), 2) if mtld_vals else None,
                    "burstiness_cv": round(statistics.fmean(burst_vals), 3) if burst_vals else None,
                    "heylighen_formality_f": round(statistics.fmean(form_vals), 1) if form_vals else None,
                    "passive_voice_pct": round(statistics.fmean(pass_vals) * 100.0, 1) if pass_vals else None,
                    "shannon_token_entropy": round(statistics.fmean(ent_vals), 2) if ent_vals else None,
                    "ai_predictability_pct": round(statistics.fmean(pred_vals), 1) if pred_vals else None,
                },
                "excerpts": serialized,
            }
        )

    total_docs = len(docs_out)
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    start = (page - 1) * page_size
    return {
        "total_documents": total_docs,
        "total_excerpts": len(all_rows),
        "feature_count": len(STYLOMETRIC_AI_CSV_COLUMNS),
        "page": page,
        "page_size": page_size,
        "total_pages": max((total_docs + page_size - 1) // page_size, 1),
        "items": docs_out[start : start + page_size],
    }


@router.get("/sections/{document_file_id}")
def list_document_sections(
    document_file_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    rows = (
        db.query(DocumentSection)
        .filter(DocumentSection.document_file_id == document_file_id)
        .order_by(DocumentSection.id.asc())
        .all()
    )
    return [
        {
            "id": s.id,
            "section_name": s.section_name,
            "section_category": s.section_category,
            "chapter_name": s.chapter_name,
            "heading_text": s.heading_text,
            "start_page": s.start_page,
            "end_page": s.end_page,
            "word_count": s.word_count,
            "confidence_score": s.confidence_score,
            "is_eligible_body": s.is_eligible_body,
            "exclusion_reason": s.exclusion_reason,
            "detection_signals": s.detection_signals,
        }
        for s in rows
    ]


@router.get("/{excerpt_id}")
def get_excerpt_detail(
    excerpt_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    ex = db.get(ExtractedExcerpt, excerpt_id)
    if not ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Excerpt not found.")
    return _serialize_excerpt(ex, include_detail=True)


@router.patch("/{excerpt_id}/review")
def review_excerpt(
    excerpt_id: int,
    payload: ReviewExcerptRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Approve, reject, or manually review/edit an excerpt while preserving original_excerpt_text
    and recording full modification history in excerpt_revisions (Section 19)."""
    ex = db.get(ExtractedExcerpt, excerpt_id)
    if not ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Excerpt not found.")

    prev_text = ex.excerpt_text
    prev_status = ex.verification_status
    action = payload.verification_status

    if payload.excerpt_text is not None and payload.excerpt_text.strip() != ex.excerpt_text:
        new_txt = payload.excerpt_text.strip()
        ex.excerpt_text = new_txt
        ex.actual_word_count = count_words(new_txt)
        ex.text_sha256 = compute_text_sha256(new_txt)
        ex.simhash64 = compute_simhash64(new_txt)
        pii_found, pii_types = detect_pii_in_text(new_txt)
        ex.pii_detected = pii_found
        ex.pii_types = pii_types
        ex.anonymized_text = anonymize_pii_text(new_txt) if pii_found else new_txt
        qres = evaluate_excerpt_quality(new_txt, ocr_used=ex.ocr_used, ocr_confidence=ex.ocr_confidence)
        ex.quality_score = qres.quality_score
        ex.quality_metrics = qres.metrics
        ex.linguistic_features = None  # invalidate cached features
        action = "edit"

    ex.verification_status = payload.verification_status
    if payload.authorship_label:
        ex.authorship_label = payload.authorship_label
    if payload.verification_status == "approved":
        ex.validation_status = "accepted"
    elif payload.verification_status == "rejected":
        ex.validation_status = "rejected"

    ex.reviewed_by_user_id = user.id
    ex.reviewed_at = datetime.now(timezone.utc)
    ex.review_notes = payload.review_notes

    db.add(
        ExcerptRevision(
            excerpt_id=ex.id,
            user_id=user.id,
            action=action,
            previous_text=prev_text if prev_text != ex.excerpt_text else None,
            new_text=ex.excerpt_text if prev_text != ex.excerpt_text else None,
            previous_status=prev_status,
            new_status=ex.verification_status,
            notes=payload.review_notes,
        )
    )
    record_audit_log(
        db,
        user_id=user.id,
        action=f"excerpt.{action}",
        resource_type="extracted_excerpt",
        resource_id=ex.sample_id,
        request=request,
        details={"verification_status": ex.verification_status, "authorship_label": ex.authorship_label},
    )
    db.commit()
    db.refresh(ex)
    return _serialize_excerpt(ex, include_detail=True)


@router.post("/{excerpt_id}/features")
def compute_excerpt_stylometric_features(
    excerpt_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Compute and cache all 20 Section 16 linguistic & stylometric features for an excerpt."""
    ex = db.get(ExtractedExcerpt, excerpt_id)
    if not ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Excerpt not found.")
    feats = extract_linguistic_features(ex.excerpt_text)
    ex.linguistic_features = feats
    db.commit()
    return {"sample_id": ex.sample_id, "features": feats}


@router.post("/{excerpt_id}/re-extract")
def re_extract_excerpt(
    excerpt_id: int,
    payload: ReExtractExcerptRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Re-extract an excerpt from its retained original document using new parameters."""
    ex = db.get(ExtractedExcerpt, excerpt_id)
    if not ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Excerpt not found.")
    df = ex.document_file
    if not df or not df.local_path or not Path(df.local_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Original source document was deleted (Mode A excerpt-only). Re-harvest with retention or re-upload to re-extract.",
        )

    cfg = dict(DEFAULT_EXTRACTION_CONFIG)
    cfg.update(
        {
            "word_lengths": [payload.target_word_count],
            "excerpts_per_document": 1,
            "extraction_strategy": payload.extraction_strategy,
            "extraction_method": payload.extraction_method,
            "random_seed": payload.random_seed,
            "eligible_sections": payload.eligible_sections,
        }
    )
    res = process_local_file_for_excerpts(
        db,
        file_path=Path(df.local_path),
        doc_file=df,
        submission=ex.submission,
        repository=ex.repository,
        harvesting_job_id=ex.harvesting_job_id,
        extraction_config=cfg,
        delete_source_after=False,
    )
    db.add(
        ExcerptRevision(
            excerpt_id=ex.id,
            user_id=user.id,
            action="re_extract",
            previous_status=ex.verification_status,
            new_status=ex.verification_status,
            notes=f"Re-extracted {payload.target_word_count}w via {payload.extraction_strategy} (seed={payload.random_seed}); new samples: {res['sample_ids']}",
        )
    )
    record_audit_log(
        db,
        user_id=user.id,
        action="excerpt.re_extracted",
        resource_type="extracted_excerpt",
        resource_id=ex.sample_id,
        request=request,
        details=res,
    )
    db.commit()
    return res


@router.post("/local-upload")
async def upload_local_documents_for_extraction(
    request: Request,
    files: List[UploadFile] = File(...),
    institution_name: str = Form("Local Research Corpus"),
    academic_discipline: Optional[str] = Form(None),
    publication_date: Optional[str] = Form(None),
    extraction_config_json: str = Form("{}"),
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Mode D: Upload one or more local PDF/DOCX/TXT documents for bulk academic excerpt extraction."""
    try:
        raw_cfg = json.loads(extraction_config_json) if extraction_config_json else {}
        validated_cfg = ExtractionConfigSchema(**raw_cfg).model_dump()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid extraction_config_json: {exc}") from exc

    repo = _get_or_create_local_repository(db, institution_name)
    temp_root = get_temp_root()
    retain = bool(validated_cfg.get("retain_original_documents", False))

    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for upload in files:
        fname = Path(upload.filename or f"upload_{uuid.uuid4().hex[:8]}.pdf").name
        tmp_path = temp_root / f"upload_{uuid.uuid4().hex[:10]}_{fname}"
        try:
            with tmp_path.open("wb") as out:
                while True:
                    chunk = await upload.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            res = _register_local_document_and_extract(
                db,
                repo=repo,
                file_path=tmp_path,
                original_filename=fname,
                academic_discipline=academic_discipline,
                publication_date=publication_date,
                extraction_config=validated_cfg,
                delete_source_after=(not retain),
            )
            results.append({"filename": fname, **res})
        except HTTPException as exc:
            tmp_path.unlink(missing_ok=True)
            errors.append({"filename": fname, "error": exc.detail})
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            errors.append({"filename": fname, "error": str(exc)})
        finally:
            await upload.close()
            if not retain:
                tmp_path.unlink(missing_ok=True)

    record_audit_log(
        db,
        user_id=user.id,
        action="excerpts.local_upload",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details={"files_processed": len(results), "errors": len(errors), "retain_originals": retain},
    )
    db.commit()

    return {
        "repository_id": repo.id,
        "files_processed": len(results),
        "total_excerpts_created": sum(r["excerpts_created"] for r in results),
        "total_excerpts_accepted": sum(r["excerpts_accepted"] for r in results),
        "total_words_collected": sum(r["words_collected"] for r in results),
        "results": results,
        "errors": errors,
    }


@router.post("/local-directory")
def process_local_directory_for_extraction(
    payload: LocalDirectoryProcessRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Mode D: Process all PDF/DOCX/TXT documents inside a validated subdirectory of data_dir."""
    settings = get_settings()
    try:
        target_dir = safe_resolve_within(settings.data_dir, payload.directory_path)
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not target_dir.exists() or not target_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Directory not found under datasets/: {payload.directory_path}")

    repo = _get_or_create_local_repository(db, payload.institution_name)
    cfg = payload.extraction_config.model_dump()
    allowed_exts = {".pdf", ".docx", ".doc", ".txt", ".rtf", ".odt"}
    candidates = [p for p in sorted(target_dir.rglob("*")) if p.is_file() and p.suffix.lower() in allowed_exts][:500]

    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for p in candidates:
        try:
            res = _register_local_document_and_extract(
                db,
                repo=repo,
                file_path=p,
                original_filename=p.name,
                academic_discipline=payload.academic_discipline,
                publication_date=payload.publication_date,
                extraction_config=cfg,
                delete_source_after=False,  # Never delete researcher's own pre-existing local directory files
            )
            results.append({"filename": p.name, **res})
        except Exception as exc:
            errors.append({"filename": p.name, "error": str(exc)})

    record_audit_log(
        db,
        user_id=user.id,
        action="excerpts.local_directory",
        resource_type="repository",
        resource_id=str(repo.id),
        request=request,
        details={"directory": payload.directory_path, "files_processed": len(results), "errors": len(errors)},
    )
    db.commit()

    return {
        "repository_id": repo.id,
        "files_found": len(candidates),
        "files_processed": len(results),
        "total_excerpts_created": sum(r["excerpts_created"] for r in results),
        "total_excerpts_accepted": sum(r["excerpts_accepted"] for r in results),
        "total_words_collected": sum(r["words_collected"] for r in results),
        "results": results,
        "errors": errors,
    }


@router.post("/extract-from-documents")
def extract_excerpts_from_existing_documents(
    payload: ExtractFromDocumentsRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Run intelligent academic segmentation and excerpt extraction across already-downloaded documents."""
    q = db.query(DocumentFile).filter(
        DocumentFile.download_status == "completed",
        DocumentFile.local_path.isnot(None),
        DocumentFile.is_supplementary == False,  # noqa: E712
    )
    if payload.document_ids:
        q = q.filter(DocumentFile.id.in_(payload.document_ids))
    if payload.repository_id:
        q = q.filter(DocumentFile.repository_id == payload.repository_id)

    docs = q.order_by(DocumentFile.id.asc()).limit(250).all()
    if not docs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No downloaded documents found to extract excerpts from.")

    cfg = payload.extraction_config.model_dump()
    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for df in docs:
        fp = Path(df.local_path)
        if not fp.is_file():
            continue
        try:
            res = process_local_file_for_excerpts(
                db,
                file_path=fp,
                doc_file=df,
                submission=df.submission,
                repository=df.submission.repository if df.submission else None,
                extraction_config=cfg,
                delete_source_after=False,
            )
            results.append(res)
        except Exception as exc:
            errors.append({"document_file_id": df.id, "error": str(exc)})

    record_audit_log(
        db,
        user_id=user.id,
        action="excerpts.extracted_from_documents",
        resource_type="document_file",
        request=request,
        details={"documents_processed": len(results), "errors": len(errors)},
    )
    db.commit()

    return {
        "documents_processed": len(results),
        "total_excerpts_created": sum(r["excerpts_created"] for r in results),
        "total_excerpts_accepted": sum(r["excerpts_accepted"] for r in results),
        "total_excerpts_rejected": sum(r["excerpts_rejected"] for r in results),
        "total_words_collected": sum(r["words_collected"] for r in results),
        "results": results,
        "errors": errors,
    }


@router.get("/{excerpt_id}/txt")
def download_excerpt_txt(
    excerpt_id: int,
    filename_style: str = "doc_id",
    anonymize_filename: bool = False,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download an individual pure-prose UTF-8 .txt file containing ONLY the extracted academic prose
    (no titles, author names, headers, metadata, or word counts — Section 9 & 16)."""
    ex = db.get(ExtractedExcerpt, excerpt_id)
    if not ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Excerpt not found.")
    fname = build_excerpt_txt_filename(
        ex,
        filename_style="with_title" if filename_style == "with_title" else "doc_id",
        anonymize_filenames=anonymize_filename,
    )
    pure_prose = (ex.excerpt_text or "").strip() + "\n"
    return Response(
        content=pure_prose.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/detector-results/import")
async def import_external_detector_results(
    file: UploadFile = File(...),
    request: Request = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
):
    """Import completed external AI detector results (CSV/JSONL) and link them to samples via sample_id (Section 12)."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")
    res = import_detector_results_file(
        db,
        raw_bytes=raw,
        filename=file.filename or "detector_results.csv",
        user_id=user.id,
    )
    if request is not None:
        record_audit_log(
            db,
            user_id=user.id,
            action="excerpts.detector_results_imported",
            resource_type="detector_result",
            request=request,
            details=res,
        )
        db.commit()
    return res


@router.post("/compute-all-features")
def compute_all_stylometrics_and_ai_scores(
    repository_id: Optional[int] = None,
    force_recompute: bool = False,
    request: Request = None,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
):
    """Batch-compute and persist v2.0 stylometric, linguistic & AI predictability features
    for all extracted excerpts (or a single repository)."""
    q = db.query(ExtractedExcerpt)
    if repository_id:
        q = q.filter(ExtractedExcerpt.repository_id == repository_id)
    rows = q.order_by(ExtractedExcerpt.id.asc()).all()
    to_compute = rows if force_recompute else [r for r in rows if not is_current_feature_schema(r.linguistic_features)]
    if to_compute:
        batch_feats = extract_linguistic_features_batch([r.excerpt_text for r in to_compute])
        for ex, feats in zip(to_compute, batch_feats):
            ex.linguistic_features = feats
        db.commit()
    if request is not None:
        record_audit_log(
            db,
            user_id=user.id,
            action="excerpts.features_backfilled",
            resource_type="extracted_excerpt",
            request=request,
            details={"repository_id": repository_id, "computed": len(to_compute), "total": len(rows)},
        )
        db.commit()
    return {"total_excerpts": len(rows), "computed_count": len(to_compute), "already_current": len(rows) - len(to_compute)}


@router.post("/export")
def export_excerpts_endpoint(
    payload: ExportExcerptsRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export excerpts in CSV (46-column schema), JSONL, Parquet, linguistic features CSV,
    or complete Section 14 ZIP dataset bundle (human_candidates/, manifests/, reports/, optional original_documents/).
    Supports multi-repository selection (repository_ids) and automatic excerpt extraction for any
    downloaded documents in scope that have not yet been extracted (auto_extract_missing=True)."""
    repo_ids: Optional[List[int]] = None
    if payload.repository_ids:
        repo_ids = [int(r) for r in payload.repository_ids if int(r) > 0]
    elif payload.repository_id:
        repo_ids = [int(payload.repository_id)]

    # Automatically extract excerpts ONLY for genuinely unprocessed downloaded documents
    # (skipping any file already extracted, already segmented, or already parsed with <100 words),
    # capped so CSV downloads stay instantaneous (<2s) and never hit HTTP timeouts.
    if payload.auto_extract_missing:
        already_extracted_ids = {
            r[0] for r in db.query(ExtractedExcerpt.document_file_id).distinct().all()
        }
        already_segmented_ids = {
            r[0] for r in db.query(DocumentSection.document_file_id).distinct().all()
        }
        already_processed_ids = already_extracted_ids | already_segmented_ids

        doc_q = db.query(DocumentFile).filter(
            DocumentFile.download_status == "completed",
            DocumentFile.local_path.isnot(None),
            DocumentFile.is_supplementary == False,  # noqa: E712
            DocumentFile.word_count.is_(None),
        )
        if repo_ids:
            doc_q = doc_q.filter(DocumentFile.repository_id.in_(repo_ids))
        missing_docs = [
            d for d in doc_q.order_by(DocumentFile.id.asc()).all()
            if d.id not in already_processed_ids
            and d.local_path
            and (d.file_size_bytes or 0) <= 10 * 1024 * 1024
            and Path(d.local_path).is_file()
        ][:10]
        if missing_docs:
            extract_cfg = dict(DEFAULT_EXTRACTION_CONFIG)
            extract_cfg["word_lengths"] = payload.word_lengths or [100, 250, 500, 1000]
            extract_cfg["random_seed"] = payload.random_seed
            extract_cfg["enable_ocr"] = False
            for df in missing_docs:
                try:
                    process_local_file_for_excerpts(
                        db,
                        file_path=Path(df.local_path),
                        doc_file=df,
                        submission=df.submission,
                        repository=df.submission.repository if df.submission else None,
                        extraction_config=extract_cfg,
                        delete_source_after=False,
                    )
                except Exception:
                    continue

    q = db.query(ExtractedExcerpt)
    if payload.excerpt_ids:
        q = q.filter(ExtractedExcerpt.id.in_([int(i) for i in payload.excerpt_ids if int(i) > 0]))
    if repo_ids:
        q = q.filter(ExtractedExcerpt.repository_id.in_(repo_ids))
    if payload.harvesting_job_id:
        q = q.filter(ExtractedExcerpt.harvesting_job_id == payload.harvesting_job_id)
    if payload.dataset_id:
        q = q.filter(ExtractedExcerpt.dataset_id == payload.dataset_id)
    if payload.target_word_count:
        q = q.filter(ExtractedExcerpt.target_word_count == payload.target_word_count)
    if payload.section_name:
        q = q.filter(ExtractedExcerpt.section_name == payload.section_name)
    if payload.verification_status:
        q = q.filter(ExtractedExcerpt.verification_status == payload.verification_status)

    all_matching = q.order_by(ExtractedExcerpt.id.asc()).all()
    if payload.validation_status:
        accepted = [e for e in all_matching if e.validation_status == payload.validation_status]
        rejected = [e for e in all_matching if e.validation_status != payload.validation_status]
    else:
        accepted = [e for e in all_matching if e.validation_status == "accepted"]
        rejected = [e for e in all_matching if e.validation_status == "rejected"]

    if not accepted and not rejected:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No extracted excerpts found for the selected repositories yet. Harvest or download documents first.",
        )

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = payload.dataset_name.replace(" ", "_")
    target_rows = accepted if accepted else all_matching

    # Fast dedicated Section 9 / 10 / 11 / 12 exports (pure TXT ZIP, Detector Testing CSV, Research 38-col CSV, Research Bundle ZIP)
    if payload.format == "txt_zip":
        fd, zip_path = tempfile.mkstemp(prefix="arh_txt_archive_", suffix=".zip")
        os.close(fd)
        export_txt_zip_archive(
            target_rows,
            zip_path=Path(zip_path),
            group_by=payload.txt_group_by,
            filename_style=payload.filename_style,
            anonymize_filenames=payload.anonymize_filenames or payload.anonymize,
        )
        record_audit_log(
            db,
            user_id=user.id,
            action="excerpts.txt_zip_exported",
            resource_type="extracted_excerpt",
            request=request,
            details={"count": len(target_rows), "group_by": payload.txt_group_by, "anonymized": payload.anonymize_filenames or payload.anonymize},
        )
        db.commit()
        return FileResponse(
            path=zip_path,
            media_type="application/zip",
            filename=f"{slug}_txt_{payload.txt_group_by}_{ts}.zip",
            background=BackgroundTask(_unlink_path, zip_path),
        )

    if payload.format in {"research_csv", "detector_csv", "research_bundle_zip"}:
        tmp_dir = Path(tempfile.mkdtemp(prefix="arh_research_export_"))
        try:
            export_research_dataset_bundle(
                db,
                export_root=tmp_dir,
                dataset_name=payload.dataset_name,
                dataset_version=payload.dataset_version,
                excerpts=target_rows,
                rejected_excerpts=rejected,
                filename_style=payload.filename_style,
                anonymize_filenames=payload.anonymize_filenames or payload.anonymize,
                retain_original_documents=payload.retain_original_documents,
                historical_cutoff_date=payload.historical_cutoff_date,
            )
            record_audit_log(
                db,
                user_id=user.id,
                action="excerpts.exported",
                resource_type="extracted_excerpt",
                request=request,
                details={"format": payload.format, "count": len(target_rows), "repository_ids": repo_ids},
            )
            db.commit()

            if payload.format == "research_csv":
                target = tmp_dir / "research_dataset" / "exports" / "combined_dataset.csv"
                return FileResponse(
                    path=str(target),
                    media_type="text/csv; charset=utf-8",
                    filename=f"{slug}_research_dataset_{ts}.csv",
                    background=BackgroundTask(_unlink_path, str(tmp_dir)),
                )
            if payload.format == "detector_csv":
                target = tmp_dir / "research_dataset" / "exports" / "detector_testing_dataset.csv"
                return FileResponse(
                    path=str(target),
                    media_type="text/csv; charset=utf-8",
                    filename=f"{slug}_detector_testing_dataset_{ts}.csv",
                    background=BackgroundTask(_unlink_path, str(tmp_dir)),
                )
            # Full Section 10 research_dataset/ ZIP tree
            fd, zip_path = tempfile.mkstemp(prefix="arh_research_bundle_", suffix=".zip")
            os.close(fd)
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                for item in sorted(tmp_dir.rglob("*")):
                    if item.is_file():
                        zf.write(item, arcname=item.relative_to(tmp_dir).as_posix())
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return FileResponse(
                path=zip_path,
                media_type="application/zip",
                filename=f"{slug}_research_dataset_v{payload.dataset_version}_{ts}.zip",
                background=BackgroundTask(_unlink_path, zip_path),
            )
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

    # Include full stylometric, linguistic & AI predictability columns by default (features are cached
    # in PostgreSQL and batched via spaCy nlp.pipe() so exports stay fast and cleanly laid out).
    compute_features = (
        payload.include_linguistic_features
        or payload.format in {"features_csv", "document_summary_csv"}
    )

    tmp_dir = Path(tempfile.mkdtemp(prefix="arh_export_"))
    try:
        export_excerpts_dataset_bundle(
            db,
            export_dir=tmp_dir,
            dataset_name=payload.dataset_name,
            dataset_version=payload.dataset_version,
            excerpts=accepted if accepted else all_matching,
            rejected_excerpts=rejected,
            split_config={
                "train_ratio": payload.train_ratio,
                "val_ratio": payload.val_ratio,
                "test_ratio": payload.test_ratio,
                "group_by": payload.split_group_by,
                "holdout_institutions": payload.holdout_institutions,
            },
            anonymize=payload.anonymize,
            include_linguistic_features=compute_features,
            include_document_summary=payload.format in {"document_summary_csv", "zip"},
            retain_original_documents=payload.retain_original_documents,
            group_by_export=payload.group_by_export,
            random_seed=payload.random_seed,
        )

        record_audit_log(
            db,
            user_id=user.id,
            action="excerpts.exported",
            resource_type="extracted_excerpt",
            request=request,
            details={"format": payload.format, "count": len(accepted), "repository_ids": repo_ids, "anonymize": payload.anonymize},
        )
        db.commit()

        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        slug = payload.dataset_name.replace(" ", "_")

        if payload.format == "csv":
            target = tmp_dir / "human_candidates" / "combined_dataset.csv"
            return FileResponse(
                path=str(target),
                media_type="text/csv; charset=utf-8",
                filename=f"{slug}_v{payload.dataset_version}_{ts}.csv",
                background=BackgroundTask(_unlink_path, str(tmp_dir)),
            )
        if payload.format == "jsonl":
            target = tmp_dir / "human_candidates" / "combined_dataset.jsonl"
            return FileResponse(
                path=str(target),
                media_type="application/x-ndjson; charset=utf-8",
                filename=f"{slug}_v{payload.dataset_version}_{ts}.jsonl",
                background=BackgroundTask(_unlink_path, str(tmp_dir)),
            )
        if payload.format == "parquet":
            target = tmp_dir / "human_candidates" / "combined_dataset.parquet"
            if not target.exists():
                raise HTTPException(status_code=500, detail="Parquet export unavailable (pyarrow not installed).")
            return FileResponse(
                path=str(target),
                media_type="application/octet-stream",
                filename=f"{slug}_v{payload.dataset_version}_{ts}.parquet",
                background=BackgroundTask(_unlink_path, str(tmp_dir)),
            )
        if payload.format == "document_summary_csv":
            target = tmp_dir / "human_candidates" / "document_level_stylometrics_ai.csv"
            if not target.exists():
                raise HTTPException(status_code=404, detail="No document-level stylometric summary available for selected repositories.")
            return FileResponse(
                path=str(target),
                media_type="text/csv; charset=utf-8",
                filename=f"{slug}_per_document_stylometrics_ai_{ts}.csv",
                background=BackgroundTask(_unlink_path, str(tmp_dir)),
            )
        if payload.format == "features_csv":
            target = tmp_dir / "human_candidates" / "linguistic_features.csv"
            if not target.exists():
                raise HTTPException(status_code=404, detail="No linguistic features available for selected excerpts.")
            return FileResponse(
                path=str(target),
                media_type="text/csv; charset=utf-8",
                filename=f"{slug}_linguistic_features_{ts}.csv",
                background=BackgroundTask(_unlink_path, str(tmp_dir)),
            )

        # Full ZIP dataset bundle
        fd, zip_path = tempfile.mkstemp(prefix="arh_dataset_bundle_", suffix=".zip")
        os.close(fd)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            for item in sorted(tmp_dir.rglob("*")):
                if item.is_file():
                    zf.write(item, arcname=item.relative_to(tmp_dir).as_posix())
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return FileResponse(
            path=zip_path,
            media_type="application/zip",
            filename=f"{slug}_v{payload.dataset_version}_{ts}.zip",
            background=BackgroundTask(_unlink_path, zip_path),
        )
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
