from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log
from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, decode_access_token
from backend.app.db.session import get_db
from backend.app.models.models import User
from backend.app.services.ethics_templates_service import (
    CORE_ETHICS_TEMPLATES,
    generate_ethics_document,
    get_researcher_profile,
    list_active_universities,
    save_researcher_profile,
)

router = APIRouter(prefix="/api/ethics", tags=["ethics-approvals"])


class ResearcherProfileUpdate(BaseModel):
    researcher_name: Optional[str] = None
    student_reg_no: Optional[str] = None
    national_id_no: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    postal_address: Optional[str] = None
    institution: Optional[str] = None
    school_department: Optional[str] = None
    degree_programme: Optional[str] = None
    supervisor_1: Optional[str] = None
    supervisor_2: Optional[str] = None
    thesis_title: Optional[str] = None
    study_period: Optional[str] = None
    corpus_cutoff_note: Optional[str] = None


class EthicsDownloadLinkRequest(BaseModel):
    doc_key: str
    university_name: Optional[str] = None
    repository_url: Optional[str] = None
    doc_count: int = 0


def _create_ethics_dl_token(user: User, doc_key: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "scope": f"ethics_doc:{doc_key}",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def _authorize_ethics_dl(request: Request, dl_token: Optional[str], db: Session) -> User:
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


@router.get("/profile")
def get_profile(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, str]:
    return get_researcher_profile(db)


@router.put("/profile")
def update_profile(
    payload: ResearcherProfileUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, str]:
    updated = save_researcher_profile(db, payload.model_dump(exclude_none=True), user_id=user.id)
    record_audit_log(
        db,
        user_id=user.id,
        action="ethics.profile_updated",
        resource_type="application_setting",
        resource_id="ethics_researcher_profile",
        request=request,
        details={"researcher_name": updated.get("researcher_name"), "institution": updated.get("institution")},
    )
    db.commit()
    return updated


@router.get("/templates")
def list_ethics_templates(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    profile = get_researcher_profile(db)
    universities = list_active_universities(db)
    return {
        "profile": profile,
        "core_templates": CORE_ETHICS_TEMPLATES,
        "universities": universities,
        "total_documents_ready": len(CORE_ETHICS_TEMPLATES) + len(universities),
    }


@router.post("/download-link")
def create_ethics_download_link(
    payload: EthicsDownloadLinkRequest,
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    valid_keys = {t["key"] for t in CORE_ETHICS_TEMPLATES} | {"university_letter", "all_zip"}
    if payload.doc_key not in valid_keys:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown template key '{payload.doc_key}'.")

    tok = _create_ethics_dl_token(user, payload.doc_key)
    params: Dict[str, Any] = {"dl_token": tok}
    if payload.university_name:
        params["university_name"] = payload.university_name
    if payload.repository_url:
        params["repository_url"] = payload.repository_url
    if payload.doc_count:
        params["doc_count"] = payload.doc_count
    return {
        "download_url": f"/api/ethics/download/{payload.doc_key}?{urlencode(params)}",
    }


@router.get("/download/{doc_key}")
def download_ethics_document(
    doc_key: str,
    request: Request,
    dl_token: Optional[str] = None,
    university_name: Optional[str] = None,
    repository_url: Optional[str] = None,
    doc_count: int = 0,
    db: Session = Depends(get_db),
):
    _authorize_ethics_dl(request, dl_token, db)
    try:
        data, filename, media_type = generate_ethics_document(
            db,
            doc_key,
            university_name=university_name,
            repository_url=repository_url,
            doc_count=doc_count,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
