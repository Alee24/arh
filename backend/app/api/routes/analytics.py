from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token
from backend.app.db.session import get_db
from backend.app.models.models import ThesisAnalyticsRun, User
from backend.app.services.ethics_templates_service import get_researcher_profile
from backend.app.services.thesis_analytics_service import (
    DETECTOR_CATALOG,
    THESIS_FEATURE_FAMILIES,
    _collect_analytics_rows,
    compute_pilot_concordance,
    run_chapter_4_5_thesis_analytics,
)
from backend.app.services.thesis_manuscript_service import (
    generate_chapter_4_5_manuscript,
    generate_google_colab_package,
    generate_supervisor_defense_guide,
)

router = APIRouter(prefix="/api/analytics", tags=["thesis-analytics"])


class RunAnalyticsRequest(BaseModel):
    target_detector: str = Field(default="internal_ensemble")
    fp_threshold_pct: float = Field(default=50.0, ge=5.0, le=95.0)
    approach: str = Field(default="approach_b")  # approach_b | approach_a
    repository_id: Optional[int] = None
    campaign_id: Optional[int] = None
    included_only: bool = False
    random_seed: int = Field(default=42, ge=0, le=999999)


def _create_analytics_dl_token(user: User, run_code: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "scope": f"analytics_bundle:{run_code}",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def _authorize_analytics_dl(request: Request, run_code: str, dl_token: Optional[str], db: Session) -> User:
    token = dl_token
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    try:
        payload = decode_access_token(token)
        uid = int(payload.get("sub", "0"))
    except (SecurityError, ValueError, TypeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired download token.")
    user = db.get(User, uid)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user.")
    return user


def _serialize_run(run: ThesisAnalyticsRun, include_full: bool = True) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": run.id,
        "run_code": run.run_code,
        "title": run.title,
        "target_detector": run.target_detector,
        "fp_threshold_pct": run.fp_threshold_pct,
        "approach": run.approach,
        "status": run.status,
        "random_seed": run.random_seed,
        "sample_size_n": run.sample_size_n,
        "fp_events_k": run.fp_events_k,
        "scope": run.scope_json,
        "has_bundle": bool(run.bundle_zip_path and Path(run.bundle_zip_path).is_file()),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }
    if include_full:
        out["objective1"] = run.objective1_json
        out["objective2"] = run.objective2_json
        out["objective3"] = run.objective3_json
        out["summary_markdown"] = run.summary_markdown
    return out


@router.get("/detectors")
def get_analytics_catalog(_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {
        "detectors": DETECTOR_CATALOG,
        "feature_families": [
            {"family": k, "feature_count": len(v), "features": v}
            for k, v in THESIS_FEATURE_FAMILIES.items()
        ],
    }


@router.get("/concordance")
def get_pilot_concordance(
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Compute live Pilot Commercial Concordance & Calibration metrics (Spearman rho,
    Pearson r, MAE, RMSE, Binary Agreement %, Cohen's kappa) comparing Open-Source
    Commercial-Style Replications against any real commercial scores imported/entered."""
    rows = _collect_analytics_rows(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
        include_ai_reference=False,
    )
    return {
        "total_human_docs": len(rows),
        "concordance": compute_pilot_concordance(rows),
    }


@router.post("/run")
def execute_chapter_4_5_analytics(
    payload: RunAnalyticsRequest,
    request: Request,
    user: User = Depends(require_roles("admin", "researcher")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    valid_keys = {d["key"] for d in DETECTOR_CATALOG}
    if payload.target_detector not in valid_keys:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown detector '{payload.target_detector}'. Valid: {sorted(valid_keys)}",
        )
    if payload.approach not in {"approach_b", "approach_a"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="approach must be 'approach_b' (detector false-positive prediction) or 'approach_a' (human vs AI).",
        )

    run = run_chapter_4_5_thesis_analytics(
        db,
        target_detector=payload.target_detector,
        fp_threshold_pct=payload.fp_threshold_pct,
        approach=payload.approach,
        repository_id=payload.repository_id,
        campaign_id=payload.campaign_id,
        included_only=payload.included_only,
        random_seed=payload.random_seed,
        user_id=user.id,
    )
    record_audit_log(
        db,
        user_id=user.id,
        action="analytics.ch4_5_run_completed",
        resource_type="thesis_analytics_run",
        resource_id=run.run_code,
        request=request,
        details={
            "target_detector": payload.target_detector,
            "fp_threshold_pct": payload.fp_threshold_pct,
            "approach": payload.approach,
            "sample_size_n": run.sample_size_n,
            "fp_events_k": run.fp_events_k,
        },
    )
    db.commit()
    return _serialize_run(run, include_full=True)


@router.get("/runs")
def list_analytics_runs(
    limit: int = 20,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    runs = (
        db.query(ThesisAnalyticsRun)
        .order_by(ThesisAnalyticsRun.created_at.desc())
        .limit(max(1, min(limit, 100)))
        .all()
    )
    return {
        "total": len(runs),
        "items": [_serialize_run(r, include_full=False) for r in runs],
        "latest": _serialize_run(runs[0], include_full=True) if runs else None,
    }


@router.get("/runs/{run_code}")
def get_analytics_run(
    run_code: str,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analytics run not found.")
    return _serialize_run(run, include_full=True)


@router.post("/runs/{run_code}/bundle-link")
def create_analytics_bundle_link(
    run_code: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run or not run.bundle_zip_path or not Path(run.bundle_zip_path).is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Publication bundle not found for this run.")
    tok = _create_analytics_dl_token(user, run_code)
    p = Path(run.bundle_zip_path)
    return {
        "download_url": f"/api/analytics/runs/{run_code}/bundle?dl_token={tok}",
        "filename": p.name,
        "size_bytes": p.stat().st_size,
    }


@router.get("/runs/{run_code}/bundle")
def download_analytics_bundle(
    run_code: str,
    request: Request,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    _authorize_analytics_dl(request, run_code, dl_token, db)
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run or not run.bundle_zip_path or not Path(run.bundle_zip_path).is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Publication bundle not found.")
    p = Path(run.bundle_zip_path)
    return FileResponse(
        path=str(p),
        media_type="application/zip",
        filename=p.name,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/runs/{run_code}/generate-chapters")
def generate_chapters_artifact(
    run_code: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Generate (or regenerate) a complete APA 7th Word (.docx) Chapter 4 & Chapter 5
    thesis manuscript directly from the empirical data of this run."""
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analytics run not found.")
    profile = get_researcher_profile(db)
    res = generate_chapter_4_5_manuscript(
        db,
        run,
        researcher_name=profile.get("researcher_name") or user.full_name or "MSc Candidate",
        thesis_title=profile.get("thesis_title") or "A Linguistic and Stylometric Analysis of False Positives in AI-Generated Text Detection Within Kenyan Academic Writing",
        institution=profile.get("institution") or "Riara University",
    )
    tok = _create_analytics_dl_token(user, run_code)
    record_audit_log(
        db,
        user_id=user.id,
        action="analytics.chapters_generated",
        resource_type="thesis_analytics_run",
        resource_id=run_code,
        request=request,
        details={"filename": res["filename"], "size_bytes": res["size_bytes"]},
    )
    db.commit()
    return {
        "run_code": run_code,
        "filename": res["filename"],
        "size_bytes": res["size_bytes"],
        "markdown": res["markdown"],
        "download_url": f"/api/analytics/runs/{run_code}/artifact/chapters_docx?dl_token={tok}",
    }


@router.post("/runs/{run_code}/defense-guide")
def generate_defense_guide_artifact(
    run_code: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Generate the Supervisor's Complete Viva Defense & Chapter 4/5 Interpretation Guide (.docx + .md)."""
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analytics run not found.")
    res = generate_supervisor_defense_guide(db, run)
    tok = _create_analytics_dl_token(user, run_code)
    record_audit_log(
        db,
        user_id=user.id,
        action="analytics.defense_guide_generated",
        resource_type="thesis_analytics_run",
        resource_id=run_code,
        request=request,
        details={"filename": res["filename"], "size_bytes": res["size_bytes"]},
    )
    db.commit()
    return {
        "run_code": run_code,
        "filename": res["filename"],
        "size_bytes": res["size_bytes"],
        "markdown": res["markdown"],
        "download_url": f"/api/analytics/runs/{run_code}/artifact/defense_guide_docx?dl_token={tok}",
    }


@router.post("/runs/{run_code}/colab-package")
def generate_colab_artifact(
    run_code: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Generate the Step-by-Step Google Colab Notebook (.ipynb) AND Companion Printable Walkthrough (.docx)."""
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analytics run not found.")
    res = generate_google_colab_package(run)
    tok = _create_analytics_dl_token(user, run_code)
    record_audit_log(
        db,
        user_id=user.id,
        action="analytics.colab_package_generated",
        resource_type="thesis_analytics_run",
        resource_id=run_code,
        request=request,
        details={"ipynb_filename": res["ipynb_filename"], "guide_docx_filename": res["guide_docx_filename"]},
    )
    db.commit()
    return {
        "run_code": run_code,
        "ipynb_filename": res["ipynb_filename"],
        "ipynb_size_bytes": res["ipynb_size_bytes"],
        "ipynb_download_url": f"/api/analytics/runs/{run_code}/artifact/colab_ipynb?dl_token={tok}",
        "guide_docx_filename": res["guide_docx_filename"],
        "guide_docx_size_bytes": res["guide_docx_size_bytes"],
        "guide_docx_download_url": f"/api/analytics/runs/{run_code}/artifact/colab_guide_docx?dl_token={tok}",
    }


@router.get("/runs/{run_code}/artifact/{kind}")
def download_analytics_artifact(
    run_code: str,
    kind: str,
    request: Request,
    dl_token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    _authorize_analytics_dl(request, run_code, dl_token, db)
    run = db.query(ThesisAnalyticsRun).filter(ThesisAnalyticsRun.run_code == run_code).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analytics run not found.")

    settings = get_settings()
    out_dir = settings.data_dir / "thesis_analytics_bundles" / run.run_code

    artifact_map = {
        "chapters_docx": (
            out_dir / f"Chapter_4_5_Thesis_Manuscript_{run.run_code}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        "defense_guide_docx": (
            out_dir / f"Supervisor_Viva_Defense_Guide_{run.run_code}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        "colab_ipynb": (
            out_dir / f"ARH_Chapter4_Google_Colab_{run.run_code}.ipynb",
            "application/x-ipynb+json",
        ),
        "colab_guide_docx": (
            out_dir / f"Google_Colab_StepByStep_Guide_{run.run_code}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    }
    if kind not in artifact_map:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown artifact kind '{kind}'.")

    path, media_type = artifact_map[kind]
    if not path.is_file():
        # Auto-generate on demand if missing
        if kind == "chapters_docx":
            profile = get_researcher_profile(db)
            generate_chapter_4_5_manuscript(
                db,
                run,
                researcher_name=profile.get("researcher_name") or "MSc Candidate",
                thesis_title=profile.get("thesis_title") or "A Linguistic and Stylometric Analysis of False Positives in AI-Generated Text Detection Within Kenyan Academic Writing",
                institution=profile.get("institution") or "Riara University",
            )
        elif kind == "defense_guide_docx":
            generate_supervisor_defense_guide(db, run)
        else:
            generate_google_colab_package(run)

    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requested artifact could not be generated.")

    return FileResponse(
        path=str(path),
        media_type=media_type,
        filename=path.name,
        headers={"Cache-Control": "no-store"},
    )
