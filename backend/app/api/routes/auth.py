from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from backend.app.api.deps import SESSION_COOKIE_NAME, get_current_user, record_audit_log, require_roles
from backend.app.core.config import get_settings
from backend.app.core.security import create_access_token, hash_password, verify_password
from backend.app.db.session import get_db
from backend.app.models.models import User
from backend.app.schemas.schemas import (
    CreateUserRequest,
    LoginRequest,
    SetupAdminRequest,
    TokenResponse,
    UserOut,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _issue_session(
    response: Response,
    request: Request,
    user: User,
    *,
    remember_me: bool = True,
) -> TokenResponse:
    settings = get_settings()
    ttl_minutes = (
        max(settings.access_token_expire_minutes, settings.persistent_token_expire_minutes)
        if remember_me
        else max(settings.access_token_expire_minutes, 43200)
    )
    max_age = int(ttl_minutes * 60)
    token = create_access_token(
        str(user.id),
        user.role,
        {"email": user.email, "persistent": bool(remember_me)},
        expires_minutes=ttl_minutes,
    )
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=is_https,
        samesite="lax",
        path="/",
    )
    return TokenResponse(
        access_token=token,
        expires_in_seconds=max_age,
        user=UserOut.model_validate(user),
    )


@router.get("/status")
def auth_status(db: Session = Depends(get_db)) -> dict:
    user_count = db.query(User).count()
    return {"needs_initial_setup": user_count == 0, "user_count": user_count}


@router.post("/setup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def setup_initial_admin(
    payload: SetupAdminRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    if db.query(User).count() > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Initial administrator setup has already been completed.",
        )
    user = User(
        email=payload.email.lower().strip(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role="admin",
        is_active=True,
        last_login_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.flush()
    record_audit_log(
        db,
        user_id=user.id,
        action="auth.initial_admin_setup",
        resource_type="user",
        resource_id=str(user.id),
        request=request,
        details={"email": user.email},
    )
    db.commit()
    return _issue_session(response, request, user, remember_me=True)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    user = db.query(User).filter(User.email == payload.email.lower().strip()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        record_audit_log(
            db,
            user_id=user.id if user else None,
            action="auth.login_failed",
            resource_type="user",
            request=request,
            details={"email": payload.email.lower().strip()},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is disabled.")

    user.last_login_at = datetime.now(timezone.utc)
    record_audit_log(
        db,
        user_id=user.id,
        action="auth.login_success",
        resource_type="user",
        resource_id=str(user.id),
        request=request,
    )
    db.commit()
    return _issue_session(response, request, user, remember_me=payload.remember_me)


@router.post("/refresh", response_model=TokenResponse)
def refresh_session(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
) -> TokenResponse:
    """Sliding persistent session refresh: extends JWT and HttpOnly cookie by another 90 days."""
    return _issue_session(response, request, user, remember_me=True)


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me", response_model=UserOut)
def get_me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


@router.get("/users", response_model=List[UserOut])
def list_users(
    _admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> List[UserOut]:
    users = db.query(User).order_by(User.id.asc()).all()
    return [UserOut.model_validate(u) for u in users]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: CreateUserRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> UserOut:
    email = payload.email.lower().strip()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered.")
    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    db.flush()
    record_audit_log(
        db,
        user_id=admin.id,
        action="user.created",
        resource_type="user",
        resource_id=str(user.id),
        request=request,
        details={"email": email, "role": payload.role},
    )
    db.commit()
    return UserOut.model_validate(user)
