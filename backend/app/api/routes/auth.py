from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, record_audit_log, require_roles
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


@router.get("/status")
def auth_status(db: Session = Depends(get_db)) -> dict:
    user_count = db.query(User).count()
    return {"needs_initial_setup": user_count == 0, "user_count": user_count}


@router.post("/setup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def setup_initial_admin(
    payload: SetupAdminRequest,
    request: Request,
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
    token = create_access_token(str(user.id), user.role, {"email": user.email})
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> TokenResponse:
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
    token = create_access_token(str(user.id), user.role, {"email": user.email})
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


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
