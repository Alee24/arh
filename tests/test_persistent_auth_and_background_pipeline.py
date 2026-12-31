from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "isolated_bg_auth.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ARH_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    monkeypatch.setenv("ARH_AI_SCANNER_OFFLINE_FALLBACK", "true")

    from backend.app.core.config import get_settings

    get_settings.cache_clear()
    from backend.app.db.base import Base
    from backend.app.db.session import SessionLocal, reset_engine
    import backend.app.models  # noqa: F401

    eng = reset_engine(f"sqlite:///{db_file}")
    assert str(eng.url).startswith("sqlite"), f"Safety guard failed: {eng.url}"
    Base.metadata.create_all(bind=eng)

    from backend.app.core.security import hash_password
    from backend.app.models.models import AcademicSubmission, DocumentFile, Institution, Repository, User

    db = SessionLocal()
    user = User(
        email="alex@riara.ac.ke",
        full_name="Alex Researcher",
        password_hash=hash_password("SecurePass123!"),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.flush()

    inst = Institution(name="University of Nairobi", canonical_name="University of Nairobi", country="Kenya")
    db.add(inst)
    db.flush()

    repo = Repository(
        institution_id=inst.id,
        institution_canonical="University of Nairobi",
        name="UoN Digital Repository",
        base_url="https://erepository.uonbi.ac.ke",
        entry_url="https://erepository.uonbi.ac.ke",
    )
    db.add(repo)
    db.flush()

    sub = AcademicSubmission(
        repository_id=repo.id,
        external_id="handle:11295/bgtest1",
        submission_url="https://erepository.uonbi.ac.ke/handle/11295/bgtest1",
        title="Formal Academic Prose in Pre-2021 Kenyan Dissertations",
        year_verified=2018,
        repo_year=2018,
        provenance_status="VERIFIED_PRE_CUTOFF",
    )
    db.add(sub)
    db.flush()

    txt_file = data_dir / "thesis_sample_1.txt"
    txt_file.write_text(
        (
            "Chapter One: Introduction. This study sought to investigate the methodological and linguistic "
            "characteristics of postgraduate theses submitted at Kenyan public universities prior to 2021. "
            "The findings revealed that formal institutional framing, structured methodological reporting, "
            "and British academic orthography are pervasive across disciplines. Furthermore, statistical "
            "evaluation of sentence length variance and lexical diversity demonstrates consistent patterns "
            "characteristic of authentic human academic scholarship in East African higher education. "
        )
        * 12,
        encoding="utf-8",
    )

    doc = DocumentFile(
        submission_id=sub.id,
        repository_id=repo.id,
        download_url="https://erepository.uonbi.ac.ke/bitstream/1/thesis_sample_1.txt",
        original_filename="thesis_sample_1.txt",
        detected_format="txt",
        mime_type="text/plain",
        local_path=str(txt_file),
        file_size_bytes=txt_file.stat().st_size,
        download_status="completed",
        eligibility_status="INCLUDED",
    )
    db.add(doc)
    db.commit()
    db.close()

    from backend.app.main import create_app

    client = TestClient(create_app())
    return client


def test_persistent_login_cookie_and_sliding_refresh(isolated_env: TestClient):
    client = isolated_env

    # 1. Login with remember_me=True sets 90-day JWT + HttpOnly cookie
    r_login = client.post(
        "/api/auth/login",
        json={"email": "alex@riara.ac.ke", "password": "SecurePass123!", "remember_me": True},
    )
    assert r_login.status_code == 200, r_login.text
    body = r_login.json()
    assert body["access_token"]
    assert body["expires_in_seconds"] >= 90 * 86400 - 60
    assert "arh_session" in client.cookies

    # 2. Authenticate purely via HttpOnly cookie (even without Authorization Bearer header!)
    r_me = client.get("/api/auth/me")
    assert r_me.status_code == 200
    assert r_me.json()["email"] == "alex@riara.ac.ke"

    # 3. Sliding refresh extends session and returns fresh JWT + user
    r_ref = client.post("/api/auth/refresh")
    assert r_ref.status_code == 200
    assert r_ref.json()["access_token"]
    assert r_ref.json()["expires_in_seconds"] >= 90 * 86400 - 60

    # 4. Logout clears the persistent cookie
    r_out = client.post("/api/auth/logout")
    assert r_out.status_code == 200
    r_me_after = client.get("/api/auth/me")
    assert r_me_after.status_code == 401


def test_background_pipeline_auto_runner_and_stop_controls(isolated_env: TestClient):
    client = isolated_env
    r_login = client.post(
        "/api/auth/login",
        json={"email": "alex@riara.ac.ke", "password": "SecurePass123!", "remember_me": True},
    )
    assert r_login.status_code == 200
    headers = {"Authorization": f"Bearer {r_login.json()['access_token']}"}

    # 1. Inspect initial background runner status: 1 doc pending both features & AI scan
    r_bg = client.get("/api/features/background-runner", headers=headers)
    assert r_bg.status_code == 200, r_bg.text
    bg = r_bg.json()
    assert bg["auto_feature_extraction"] is True
    assert bg["auto_ai_scan"] is True
    assert bg["counts"]["total_downloaded"] == 1
    assert bg["counts"]["features_pending"] == 1
    assert bg["counts"]["ai_pending"] == 1

    # 2. Trigger background feature extraction -> runs & completes
    r_ext = client.post("/api/features/extract", headers=headers, json={"use_spacy": False})
    assert r_ext.status_code == 200, r_ext.text

    # 3. Trigger background AI scan (offline deterministic fallback in unit test) -> runs & completes
    r_ai = client.post("/api/features/ai-scan", headers=headers, json={"use_neural": False})
    assert r_ai.status_code == 200, r_ai.text

    # 4. Verify counts show 0 pending and persistent status survives
    r_bg2 = client.get("/api/features/background-runner", headers=headers)
    assert r_bg2.status_code == 200
    bg2 = r_bg2.json()
    assert bg2["counts"]["features_completed"] == 1
    assert bg2["counts"]["features_pending"] == 0
    assert bg2["counts"]["ai_completed"] == 1
    assert bg2["counts"]["ai_pending"] == 0
    assert bg2["feature_job"]["status"] == "completed"
    assert bg2["ai_scan_job"]["status"] == "completed"

    # 5. Stop controls cleanly pause desired_running and auto toggles
    r_stop_f = client.post("/api/features/extract/stop", headers=headers)
    assert r_stop_f.status_code == 200
    assert r_stop_f.json()["status"] == "stopping"

    r_stop_a = client.post("/api/features/ai-scan/stop", headers=headers)
    assert r_stop_a.status_code == 200
    assert r_stop_a.json()["status"] == "stopping"

    r_bg3 = client.get("/api/features/background-runner", headers=headers)
    assert r_bg3.json()["auto_feature_extraction"] is False
    assert r_bg3.json()["auto_ai_scan"] is False

    # 6. Re-enable auto-background via PUT /api/features/background-runner
    r_put = client.put(
        "/api/features/background-runner",
        headers=headers,
        json={"auto_feature_extraction": True, "auto_ai_scan": True, "kick_now": False},
    )
    assert r_put.status_code == 200
    assert r_put.json()["auto_feature_extraction"] is True
    assert r_put.json()["auto_ai_scan"] is True
