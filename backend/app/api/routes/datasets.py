from __future__ import annotations

import csv
import io
import json
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token
from backend.app.db.session import get_db
from backend.app.models.models import (
    AcademicSubmission,
    DatasetLabel,
    DatasetMembership,
    DetectorResult,
    DocumentFile,
    ExtractedExcerpt,
    ProcessingJob,
    ResearchDataset,
    User,
)
from backend.app.schemas.schemas import CreateDatasetRequest, ReviewLabelRequest
from backend.app.services.dataset_service import BUNDLE_ZIP_NAME, ensure_dataset_bundle_zip
from backend.app.services.discovery_service import get_submission_dates_map
from backend.app.services.stylometrics_service import (
    FEATURE_DIMENSIONS,
    STYLOMETRIC_AI_CSV_COLUMNS,
    compute_false_positive_feature_comparison,
    flatten_stylometric_and_ai_columns,
)
from workers.tasks import dispatch_dataset_build

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


def _estimate_export_zip_info(ds: ResearchDataset) -> Tuple[bool, int]:
    if not ds.export_dir:
        return False, 0
    ed = Path(ds.export_dir)
    if not ed.exists():
        return False, 0
    zip_file = ed / BUNDLE_ZIP_NAME
    if zip_file.is_file():
        return True, int(zip_file.stat().st_size)
    # Estimate directory size if ZIP not cached yet
    total = 0
    try:
        for p in ed.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
    except OSError:
        pass
    return total > 0, int(total)


def _serialize_dataset(ds: ResearchDataset) -> Dict[str, Any]:
    has_zip, zip_size = _estimate_export_zip_info(ds)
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
        "has_zip_bundle": has_zip,
        "zip_size_bytes": zip_size,
        "has_manifest": bool(ds.manifest_path and Path(ds.manifest_path).exists()),
        "has_methodology": bool(ds.methodology_path and Path(ds.methodology_path).exists()),
        "created_at": ds.created_at.isoformat(),
        "updated_at": ds.updated_at.isoformat(),
    }


def _resolve_dataset_excerpts(db: Session, ds: ResearchDataset) -> List[ExtractedExcerpt]:
    """Load all accepted excerpts belonging to a ResearchDataset's repository scope."""
    filter_cfg = ds.filter_config or {}
    repo_ids = filter_cfg.get("repository_ids") or []
    q = db.query(ExtractedExcerpt).filter(ExtractedExcerpt.validation_status == "accepted")
    if repo_ids:
        q = q.filter(ExtractedExcerpt.repository_id.in_(repo_ids))
    return q.order_by(
        ExtractedExcerpt.document_file_id.asc(),
        ExtractedExcerpt.target_word_count.asc(),
        ExtractedExcerpt.id.asc(),
    ).all()


def _is_flagged_ai_detector_result(dr: DetectorResult, ai_threshold: float = 0.50) -> Optional[bool]:
    """Determine whether an external AI detector falsely flagged this pre-AI human excerpt as AI."""
    lbl = (dr.predicted_label or "").strip().lower()
    if lbl:
        if any(tok in lbl for tok in ("ai", "generated", "machine", "bot", "gpt", "llm", "synthetic", "mixed")):
            if "human" not in lbl or "mixed" in lbl or "mostly_ai" in lbl:
                return True
        if any(tok in lbl for tok in ("human", "original", "real", "authentic")):
            return False
    if dr.ai_score is not None:
        thr = float(dr.classification_threshold) if dr.classification_threshold is not None else ai_threshold
        # Support both [0, 1] and [0, 100] detector scales cleanly
        score = float(dr.ai_score)
        if score > 1.0 and thr <= 1.0:
            score = score / 100.0
        return score >= thr
    return None


def _serialize_detector_result(dr: DetectorResult, ai_threshold: float = 0.50) -> Dict[str, Any]:
    return {
        "id": dr.id,
        "detector_name": dr.detector_name,
        "detector_version": dr.detector_version,
        "ai_score": dr.ai_score,
        "predicted_label": dr.predicted_label,
        "classification_threshold": dr.classification_threshold,
        "detection_date": dr.detection_date,
        "detection_status": dr.detection_status,
        "notes": dr.notes,
        "is_false_positive": _is_flagged_ai_detector_result(dr, ai_threshold=ai_threshold),
    }


def _create_scoped_download_token(user: User, dataset_id: int, expires_minutes: int = 15) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "scope": "dataset_download",
        "dataset_id": int(dataset_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def _authorize_dataset_download(request: Request, dataset_id: int, dl_token: Optional[str], db: Session) -> User:
    token_str: Optional[str] = None
    is_dl_token = False
    if dl_token:
        token_str = dl_token.strip()
        is_dl_token = True
    else:
        auth_hdr = request.headers.get("authorization") or ""
        if auth_hdr.lower().startswith("bearer "):
            token_str = auth_hdr[7:].strip()
    if not token_str:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    try:
        payload = decode_access_token(token_str)
    except SecurityError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    if is_dl_token:
        if payload.get("scope") != "dataset_download" or int(payload.get("dataset_id", -1)) != int(dataset_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Download token does not match dataset.")
    user_id = int(payload.get("sub", 0))
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user.")
    return user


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


@router.get("/{dataset_id}/documents-excerpts")
def list_dataset_documents_excerpts(
    dataset_id: int,
    search: Optional[str] = None,
    word_length: Optional[int] = None,
    detector_status: str = Query(default="all", pattern="^(all|flagged_ai|human|untested)$"),
    page: int = 1,
    page_size: int = 20,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Return every source document in this dataset grouped with all excerpts created from it,
    all 124 stylometric/linguistic features per excerpt, and any imported external AI detector scores."""
    ds = db.get(ResearchDataset, dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")

    excerpts = _resolve_dataset_excerpts(db, ds)
    ex_ids = [e.id for e in excerpts]

    # Batch-load external detector results for these excerpts
    det_by_ex: Dict[int, List[DetectorResult]] = defaultdict(list)
    if ex_ids:
        for dr in (
            db.query(DetectorResult)
            .filter(DetectorResult.excerpt_id.in_(ex_ids))
            .order_by(DetectorResult.id.desc())
            .all()
        ):
            det_by_ex[dr.excerpt_id].append(dr)

    # Group excerpts by source document
    by_doc: Dict[int, List[ExtractedExcerpt]] = defaultdict(list)
    for ex in excerpts:
        if word_length and int(ex.target_word_count) != int(word_length):
            continue
        by_doc[ex.document_file_id].append(ex)

    term = (search or "").strip().lower()
    doc_cards: List[Dict[str, Any]] = []

    for doc_id, doc_excerpts in by_doc.items():
        rep = doc_excerpts[0]
        sub: Optional[AcademicSubmission] = rep.submission
        df: Optional[DocumentFile] = rep.document_file
        repo = rep.repository
        inst = repo.institution if repo else None
        inst_name = inst.name if inst else (repo.name if repo else "Unknown Institution")
        title = sub.title if sub else (df.original_filename if df else f"Document #{doc_id}")
        dates = get_submission_dates_map(sub) if sub else {}
        pub_d = dates.get("publication") or dates.get("accession") or dates.get("submission") or dates.get("availability")
        pub_year = pub_d.year if pub_d else None
        pub_iso = pub_d.normalized_iso if pub_d else None

        if term:
            haystack = f"{title} {inst_name} {sub.academic_discipline if sub else ''} {' '.join(e.sample_id for e in doc_excerpts)}".lower()
            if term not in haystack:
                continue

        serialized_excerpts: List[Dict[str, Any]] = []
        flagged_ai_count = 0
        tested_count = 0
        mtld_vals: List[float] = []
        burst_vals: List[float] = []
        formality_vals: List[float] = []
        passive_vals: List[float] = []
        entropy_vals: List[float] = []
        ai_pred_vals: List[float] = []

        for ex in sorted(doc_excerpts, key=lambda x: (x.target_word_count, x.id)):
            flat = flatten_stylometric_and_ai_columns(ex.linguistic_features)
            dets = [_serialize_detector_result(d) for d in det_by_ex.get(ex.id, [])]
            has_fp = any(d["is_false_positive"] is True for d in dets)
            has_tn = any(d["is_false_positive"] is False for d in dets) and not has_fp
            if dets:
                tested_count += 1
            if has_fp:
                flagged_ai_count += 1

            for bucket, key in (
                (mtld_vals, "stylo_mtld"),
                (burst_vals, "ling_burstiness_cv"),
                (formality_vals, "stylo_heylighen_formality_f"),
                (passive_vals, "ling_passive_voice_ratio"),
                (entropy_vals, "ai_shannon_token_entropy"),
                (ai_pred_vals, "ai_predictability_pct"),
            ):
                v = flat.get(key)
                if isinstance(v, (int, float)):
                    bucket.append(float(v))

            serialized_excerpts.append(
                {
                    "id": ex.id,
                    "sample_id": ex.sample_id,
                    "parent_passage_id": ex.parent_passage_id,
                    "section_name": ex.section_name,
                    "start_page": ex.start_page,
                    "end_page": ex.end_page,
                    "target_word_count": ex.target_word_count,
                    "actual_word_count": ex.actual_word_count,
                    "excerpt_text": ex.excerpt_text,
                    "quality_score": ex.quality_score,
                    "language": ex.language,
                    "text_file_path": ex.text_file_path,
                    "dataset_split": ex.dataset_split,
                    "ai_predictability_pct": flat.get("ai_predictability_pct"),
                    "flat_features": flat,
                    "detector_results": dets,
                    "is_false_positive": True if has_fp else (False if has_tn else None),
                }
            )

        if detector_status == "flagged_ai" and flagged_ai_count == 0:
            continue
        if detector_status == "human" and not (tested_count > 0 and flagged_ai_count == 0):
            continue
        if detector_status == "untested" and tested_count > 0:
            continue

        doc_cards.append(
            {
                "document_file_id": doc_id,
                "submission_id": sub.id if sub else None,
                "title": title,
                "institution": inst_name,
                "academic_discipline": sub.academic_discipline if sub else None,
                "document_type": sub.document_type if sub else None,
                "publication_year": pub_year,
                "publication_date": pub_iso,
                "submission_url": sub.submission_url if sub else None,
                "has_original_file": bool(df and df.local_path and Path(df.local_path).is_file()),
                "authorship_basis": f"Pre-AI Human Corpus ({pub_year})" if (pub_year and pub_year < 2021) else (f"Historical Corpus ({pub_year})" if pub_year else "Historical Repository Document"),
                "word_lengths_available": sorted({int(e.target_word_count) for e in doc_excerpts}),
                "excerpt_count": len(serialized_excerpts),
                "tested_count": tested_count,
                "flagged_ai_count": flagged_ai_count,
                "doc_stylo_summary": {
                    "mtld": round(statistics.fmean(mtld_vals), 2) if mtld_vals else None,
                    "burstiness_cv": round(statistics.fmean(burst_vals), 3) if burst_vals else None,
                    "heylighen_formality_f": round(statistics.fmean(formality_vals), 1) if formality_vals else None,
                    "passive_voice_ratio": round(statistics.fmean(passive_vals) * 100.0, 1) if passive_vals else None,
                    "shannon_token_entropy": round(statistics.fmean(entropy_vals), 2) if entropy_vals else None,
                    "ai_predictability_pct": round(statistics.fmean(ai_pred_vals), 1) if ai_pred_vals else None,
                },
                "excerpts": serialized_excerpts,
            }
        )

    # Sort documents with false positives first, then by excerpt count descending
    doc_cards.sort(key=lambda d: (-d["flagged_ai_count"], -d["excerpt_count"], d["title"].lower()))

    total_docs = len(doc_cards)
    total_excerpts = sum(d["excerpt_count"] for d in doc_cards)
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    start = (page - 1) * page_size
    sliced = doc_cards[start : start + page_size]

    return {
        "dataset_id": ds.id,
        "dataset_name": ds.name,
        "total_documents": total_docs,
        "total_excerpts": total_excerpts,
        "feature_count": len(STYLOMETRIC_AI_CSV_COLUMNS),
        "feature_dimensions": FEATURE_DIMENSIONS,
        "page": page,
        "page_size": page_size,
        "items": sliced,
    }


def _build_false_positive_analysis_payload(
    db: Session,
    ds: ResearchDataset,
    *,
    detector_name: Optional[str] = None,
    word_length: Optional[int] = None,
    ai_threshold: float = 0.50,
) -> Dict[str, Any]:
    excerpts = _resolve_dataset_excerpts(db, ds)
    if word_length:
        excerpts = [e for e in excerpts if int(e.target_word_count) == int(word_length)]

    ex_ids = [e.id for e in excerpts]
    det_q = db.query(DetectorResult).filter(DetectorResult.excerpt_id.in_(ex_ids)) if ex_ids else None
    all_dets = det_q.order_by(DetectorResult.id.desc()).all() if det_q is not None else []
    detectors_present = sorted({d.detector_name for d in all_dets if d.detector_name})

    det_by_ex: Dict[int, List[DetectorResult]] = defaultdict(list)
    for d in all_dets:
        if detector_name and detector_name != "all" and d.detector_name != detector_name:
            continue
        det_by_ex[d.excerpt_id].append(d)

    flat_rows: List[Dict[str, Any]] = []
    tested_count = 0
    fp_count = 0
    tn_count = 0

    for ex in excerpts:
        flat = flatten_stylometric_and_ai_columns(ex.linguistic_features)
        dets = det_by_ex.get(ex.id, [])
        fp_flag: Optional[bool] = None
        if dets:
            flags = [_is_flagged_ai_detector_result(d, ai_threshold=ai_threshold) for d in dets]
            valid_flags = [f for f in flags if f is not None]
            if valid_flags:
                tested_count += 1
                fp_flag = any(valid_flags)
                if fp_flag:
                    fp_count += 1
                else:
                    tn_count += 1
        flat_rows.append(
            {
                "excerpt_id": ex.id,
                "sample_id": ex.sample_id,
                "target_word_count": ex.target_word_count,
                "section_name": ex.section_name or "body",
                "is_false_positive": fp_flag,
                **flat,
            }
        )

    mode = "external_detectors"
    if fp_count < 2 or tn_count < 2:
        # Exploratory fallback before external AI detector CSV is imported:
        # Compare top-quartile vs bottom-quartile local statistical predictability so the researcher
        # can already inspect which stylometric dimensions separate high-predictability vs low-predictability prose!
        mode = "exploratory_predictability_quartiles"
        scored = [r for r in flat_rows if isinstance(r.get("ai_predictability_score"), (int, float))]
        scored.sort(key=lambda r: float(r["ai_predictability_score"]))
        q_n = max(2, len(scored) // 4)
        for r in flat_rows:
            r["is_false_positive"] = None
        if len(scored) >= 4:
            for r in scored[:q_n]:
                r["is_false_positive"] = False
            for r in scored[-q_n:]:
                r["is_false_positive"] = True
        fp_count_eff = sum(1 for r in flat_rows if r["is_false_positive"] is True)
        tn_count_eff = sum(1 for r in flat_rows if r["is_false_positive"] is False)
    else:
        fp_count_eff = fp_count
        tn_count_eff = tn_count

    top_drivers = compute_false_positive_feature_comparison(flat_rows, group_key="is_false_positive")

    # Breakdown by word length & section
    by_len: Dict[int, Dict[str, int]] = defaultdict(lambda: {"total": 0, "tested": 0, "fp": 0})
    by_sec: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "tested": 0, "fp": 0})
    for r in flat_rows:
        wc = int(r["target_word_count"])
        sec = str(r["section_name"])
        by_len[wc]["total"] += 1
        by_sec[sec]["total"] += 1
        if r["is_false_positive"] is not None:
            by_len[wc]["tested"] += 1
            by_sec[sec]["tested"] += 1
            if r["is_false_positive"] is True:
                by_len[wc]["fp"] += 1
                by_sec[sec]["fp"] += 1

    len_breakdown = [
        {
            "word_length": wc,
            "total": st["total"],
            "tested": st["tested"],
            "false_positives": st["fp"],
            "fp_rate_pct": round((st["fp"] / st["tested"]) * 100.0, 2) if st["tested"] > 0 else 0.0,
        }
        for wc, st in sorted(by_len.items())
    ]
    sec_breakdown = [
        {
            "section_name": sec,
            "total": st["total"],
            "tested": st["tested"],
            "false_positives": st["fp"],
            "fp_rate_pct": round((st["fp"] / st["tested"]) * 100.0, 2) if st["tested"] > 0 else 0.0,
        }
        for sec, st in sorted(by_sec.items(), key=lambda kv: -kv[1]["total"])
    ]

    return {
        "dataset_id": ds.id,
        "dataset_name": ds.name,
        "mode": mode,
        "detector_filter": detector_name or "all",
        "detectors_present": detectors_present,
        "summary": {
            "total_excerpts": len(flat_rows),
            "tested_excerpts": tested_count,
            "false_positives_count": fp_count_eff,
            "true_negatives_count": tn_count_eff,
            "false_positive_rate_pct": round((fp_count / tested_count) * 100.0, 2) if tested_count > 0 else None,
            "feature_count": len(STYLOMETRIC_AI_CSV_COLUMNS),
            "compared_feature_count": len(top_drivers),
        },
        "top_drivers": top_drivers,
        "by_word_length": len_breakdown,
        "by_section": sec_breakdown,
        "feature_dimensions": FEATURE_DIMENSIONS,
    }


@router.get("/{dataset_id}/false-positive-analysis")
def get_dataset_false_positive_analysis(
    dataset_id: int,
    detector_name: Optional[str] = None,
    word_length: Optional[int] = None,
    ai_threshold: float = 0.50,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Compare all 120+ stylometric & linguistic features between pre-AI human excerpts
    falsely flagged as AI vs those correctly classified as Human."""
    ds = db.get(ResearchDataset, dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
    return _build_false_positive_analysis_payload(
        db, ds, detector_name=detector_name, word_length=word_length, ai_threshold=ai_threshold
    )


@router.get("/{dataset_id}/export-fp-comparison-csv")
def export_dataset_fp_comparison_csv(
    dataset_id: int,
    detector_name: Optional[str] = None,
    word_length: Optional[int] = None,
    ai_threshold: float = 0.50,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Download the ranked False-Positive Stylometric Feature Comparison table as CSV."""
    ds = db.get(ResearchDataset, dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
    data = _build_false_positive_analysis_payload(
        db, ds, detector_name=detector_name, word_length=word_length, ai_threshold=ai_threshold
    )
    cols = [
        "feature",
        "dimension_label",
        "fp_count",
        "tn_count",
        "fp_mean",
        "fp_sd",
        "tn_mean",
        "tn_sd",
        "mean_diff",
        "cohens_d",
        "abs_cohens_d",
        "effect_magnitude",
        "direction",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for row in data["top_drivers"]:
        writer.writerow(row)
    fname = f"{ds.name.replace(' ', '_')}_false_positive_feature_comparison.csv"
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/{dataset_id}/export-stylometric-matrix")
def export_dataset_stylometric_matrix_csv(
    dataset_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export the complete thesis analysis matrix: 1 row per excerpt with provenance metadata,
    ALL 124 stylometric/linguistic/information-theoretic features, AND imported external detector
    results (detector_name, ai_score, predicted_label, is_false_positive) ready for R/Python/SPSS."""
    ds = db.get(ResearchDataset, dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")

    excerpts = _resolve_dataset_excerpts(db, ds)
    ex_ids = [e.id for e in excerpts]
    det_by_ex: Dict[int, List[DetectorResult]] = defaultdict(list)
    if ex_ids:
        for d in db.query(DetectorResult).filter(DetectorResult.excerpt_id.in_(ex_ids)).order_by(DetectorResult.id.desc()).all():
            det_by_ex[d.excerpt_id].append(d)

    meta_cols = [
        "sample_id",
        "document_id",
        "document_title",
        "institution",
        "academic_discipline",
        "publication_year",
        "publication_date",
        "section_name",
        "target_word_count",
        "actual_word_count",
        "language",
        "quality_score",
        "authorship_label",
        "dataset_split",
        "external_detector_name",
        "external_detector_ai_score",
        "external_detector_predicted_label",
        "is_false_positive",
        "all_external_detectors_json",
    ]
    all_cols = meta_cols + STYLOMETRIC_AI_CSV_COLUMNS

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=all_cols, extrasaction="ignore")
    writer.writeheader()
    for ex in excerpts:
        sub = ex.submission
        repo = ex.repository
        inst = repo.institution if repo else None
        dates = get_submission_dates_map(sub) if sub else {}
        pub_d = dates.get("publication") or dates.get("accession") or dates.get("submission") or dates.get("availability")
        dets = det_by_ex.get(ex.id, [])
        primary_det = dets[0] if dets else None
        fp_flag = _is_flagged_ai_detector_result(primary_det) if primary_det else ""
        row = {
            "sample_id": ex.sample_id,
            "document_id": ex.document_file_id,
            "document_title": sub.title if sub else "",
            "institution": inst.name if inst else (repo.name if repo else ""),
            "academic_discipline": sub.academic_discipline if sub else "",
            "publication_year": pub_d.year if (pub_d and pub_d.year) else "",
            "publication_date": pub_d.normalized_iso if (pub_d and pub_d.normalized_iso) else "",
            "section_name": ex.section_name or "",
            "target_word_count": ex.target_word_count,
            "actual_word_count": ex.actual_word_count,
            "language": ex.language or "",
            "quality_score": ex.quality_score,
            "authorship_label": ex.authorship_label,
            "dataset_split": ex.dataset_split or "",
            "external_detector_name": primary_det.detector_name if primary_det else "",
            "external_detector_ai_score": primary_det.ai_score if (primary_det and primary_det.ai_score is not None) else "",
            "external_detector_predicted_label": primary_det.predicted_label if (primary_det and primary_det.predicted_label) else "",
            "is_false_positive": fp_flag if fp_flag != "" else "",
            "all_external_detectors_json": json.dumps(
                [
                    {
                        "detector": d.detector_name,
                        "ai_score": d.ai_score,
                        "label": d.predicted_label,
                        "is_fp": _is_flagged_ai_detector_result(d),
                    }
                    for d in dets
                ],
                ensure_ascii=False,
            ) if dets else "",
            **flatten_stylometric_and_ai_columns(ex.linguistic_features),
        }
        writer.writerow(row)

    fname = f"{ds.name.replace(' ', '_')}_v{ds.version}_full_stylometric_matrix.csv"
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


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


@router.post("/{dataset_id}/download-token")
def create_dataset_download_token(
    dataset_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Prepare/verify the cached dataset ZIP archive on disk and return a short-lived signed
    download URL so the browser streams large 100+ MB ZIP bundles directly to disk with
    native progress tracking and zero browser memory freeze."""
    ds = db.get(ResearchDataset, dataset_id)
    if not ds or not ds.export_dir or not Path(ds.export_dir).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset export directory not found.")
    export_root = Path(ds.export_dir).resolve()
    settings = get_settings()
    try:
        export_root.relative_to(settings.data_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid dataset directory.") from exc

    zip_path = ensure_dataset_bundle_zip(export_root)
    token = _create_scoped_download_token(user, dataset_id=ds.id, expires_minutes=15)
    filename = f"{ds.name.replace(' ', '_')}_v{ds.version}.zip"
    return {
        "download_url": f"/api/datasets/{ds.id}/download-bundle?dl_token={token}",
        "filename": filename,
        "size_bytes": int(zip_path.stat().st_size),
    }


@router.get("/{dataset_id}/download-bundle")
def download_dataset_bundle(
    dataset_id: int,
    request: Request,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
) -> FileResponse:
    """Stream the cached dataset ZIP bundle directly from disk via FileResponse (zero RAM buffering)."""
    _authorize_dataset_download(request, dataset_id, dl_token, db)
    ds = db.get(ResearchDataset, dataset_id)
    if not ds or not ds.export_dir or not Path(ds.export_dir).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset export directory not found.")
    export_root = Path(ds.export_dir).resolve()
    settings = get_settings()
    try:
        export_root.relative_to(settings.data_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid dataset directory.") from exc

    zip_path = ensure_dataset_bundle_zip(export_root)
    filename = f"{ds.name.replace(' ', '_')}_v{ds.version}.zip"
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=filename,
    )
