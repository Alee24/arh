#!/usr/bin/env python3
"""Initialize ARH database directories and optional bootstrap admin account from env."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.core.config import get_settings
from backend.app.core.security import hash_password
from backend.app.db.base import Base
from backend.app.db.session import SessionLocal, engine
from backend.app.models.models import User


def main() -> None:
    settings = get_settings()
    settings.ensure_directories()
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        count = db.query(User).count()
        if count == 0 and settings.init_admin_email and settings.init_admin_password:
            user = User(
                email=settings.init_admin_email.lower().strip(),
                full_name=settings.init_admin_name.strip(),
                password_hash=hash_password(settings.init_admin_password),
                role="admin",
                is_active=True,
            )
            db.add(user)
            db.commit()
            print(f"[ARH init_db] Created bootstrap admin user: {user.email}")
        else:
            print(f"[ARH init_db] Ready. Existing users: {count}.")


if __name__ == "__main__":
    main()
