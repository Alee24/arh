from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.config import get_settings
from backend.app.core.security import create_access_token, hash_password
from backend.app.db.base import Base
from backend.app.db.session import SessionLocal, reset_engine
from backend.app.main import create_app
from backend.app.models.models import (
    AcademicSubmission,
    Collection,
    Community,
    DocumentFile,
    Institution,
    Repository,
    User,
)


def _setup_isolated_env(tmp_path: Path, monkeypatch):
    """Run every destructive curation / wipe test inside a 100% isolated temporary
    SQLite database & temporary ARH_DATA_DIR so production Postgres & files are never touched."""
    db_file = tmp_path / "curation_test.db"
    data_dir = tmp_path / "datasets"
    logs_dir = tmp_path / "logs"
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ARH_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ARH_LOGS_DIR", str(logs_dir))
    monkeypatch.setenv("ARH_ALLOW_PRIVATE_NETWORKS", "true")
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    get_settings.cache_clear()

    eng = reset_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=eng)
    assert str(eng.url).startswith("sqlite"), "Refusing to run destructive test against non-SQLite DB!"
    return data_dir, create_app()


def _seed_admin(db) -> User:
    user = User(
        email="curation-admin@arh.test",
        full_name="Curation Admin",
        hashed_password=hash_password("StrongPass123!"),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def test_feature_extractor_filters_sorting_metadata_edit_and_bulk_delete(tmp_path: Path, monkeypatch):
    data_dir, test_app = _setup_isolated_env(tmp_path, monkeypatch)

    f_small_fee = data_dir / "test_fee_structure_40kb.pdf"
    f_small_abs = data_dir / "test_short_abstract_80kb.pdf"
    f_real_thesis = data_dir / "test_real_thesis_1500kb.pdf"
    f_small_fee.write_bytes(b"%PDF-1.4\n" + b"0" * (40 * 1024))
    f_small_abs.write_bytes(b"%PDF-1.4\n" + b"0" * (80 * 1024))
    f_real_thesis.write_bytes(b"%PDF-1.4\n" + b"0" * (1500 * 1024))

    db = SessionLocal()
    try:
        user = _seed_admin(db)
        inst = Institution(name="University of Nairobi", canonical_name="University of Nairobi", country="KE")
        db.add(inst)
        db.flush()
        repo = Repository(
            institution_id=inst.id,
            institution_canonical="University of Nairobi",
            name="UoN Curation Test Repo",
            base_url="https://erepository.uonbi.ac.ke/curation-test",
            normalized_base_url="https://erepository.uonbi.ac.ke/curation-test",
            entry_url="https://erepository.uonbi.ac.ke/curation-test",
            scope_type="repository",
            platform_type="dspace_7_8",
            discovery_strategy="rest_api",
        )
        db.add(repo)
        db.flush()

        specs = [
            ("Fee Structure 2023/2024", "fee_structure.pdf", f_small_fee, 40 * 1024, 180, 2023, False),
            ("Short Abstract Only", "abstract_only.pdf", f_small_abs, 80 * 1024, 320, 2019, True),
            ("Credit Risk Management in Kenyan Commercial Banks", "credit_risk_thesis.pdf", f_real_thesis, 1500 * 1024, 8500, 2018, True),
        ]
        doc_ids = []
        for idx, (title, fname, fpath, sz, wc, yr, is_acad) in enumerate(specs, start=1):
            sub = AcademicSubmission(
                repository_id=repo.id,
                external_id=f"curation-sub-{idx}",
                title=title,
                submission_url=f"https://erepository.uonbi.ac.ke/handle/11295/curation-{idx}",
                repo_year=yr,
                year_verified=yr,
                is_academic_scholarly=is_acad,
                discipline_stratum="Business & Economics",
                doc_type_normalized="Master's Thesis",
            )
            db.add(sub)
            db.flush()
            df = DocumentFile(
                submission_id=sub.id,
                repository_id=repo.id,
                external_id=f"curation-df-{idx}",
                original_filename=fname,
                download_url=f"https://erepository.uonbi.ac.ke/bitstream/{fname}",
                detected_format="pdf",
                file_size_bytes=sz,
                word_count=wc,
                view_a_word_count=wc,
                download_status="completed",
                local_path=str(fpath),
                eligibility_status="INCLUDED" if is_acad else "EXCLUDED",
            )
            db.add(df)
            db.flush()
            doc_ids.append(df.id)
        db.commit()
        repo_id = repo.id
        real_doc_id = doc_ids[2]
        token = create_access_token(subject=str(user.id), role=user.role)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(test_app) as client:
        # 1. Sort by file_size ascending -> 40KB first, 1500KB last
        r_sz = client.get(f"/api/features/documents?repository_id={repo_id}&sort_by=file_size&sort_dir=asc", headers=headers)
        assert r_sz.status_code == 200
        items = r_sz.json()["items"]
        assert len(items) == 3
        assert items[0]["file_size_bytes"] < items[1]["file_size_bytes"] < items[2]["file_size_bytes"]

        # 2. Sort by word_count descending -> 8500 words first
        r_wc = client.get(f"/api/features/documents?repository_id={repo_id}&sort_by=word_count&sort_dir=desc", headers=headers)
        assert r_wc.status_code == 200
        assert r_wc.json()["items"][0]["word_count"] == 8500

        # 3. Filter max_size_kb=100 -> isolates exactly the 2 small files (<100 KB)
        r_100 = client.get(f"/api/features/documents?repository_id={repo_id}&max_size_kb=100", headers=headers)
        assert r_100.status_code == 200
        assert r_100.json()["total"] == 2

        # 4. Filter non_academic_only=true -> isolates the fee structure
        r_junk = client.get(f"/api/features/documents?repository_id={repo_id}&non_academic_only=true", headers=headers)
        assert r_junk.status_code == 200
        assert r_junk.json()["total"] == 1
        assert "Fee Structure" in r_junk.json()["items"][0]["document_title"]

        # 5. Edit metadata directly on Feature Extractor
        r_edit = client.patch(
            f"/api/features/documents/{real_doc_id}/metadata",
            headers=headers,
            json={
                "document_title": "Credit Risk Management in Kenyan Tier-1 Banks (Edited)",
                "date_published": "2017-05-10",
                "discipline": "Computing & Engineering",
                "doc_type": "Doctoral Dissertation",
            },
        )
        assert r_edit.status_code == 200
        edited = r_edit.json()
        assert edited["year_published"] == 2017
        assert edited["discipline"] == "Computing & Engineering"
        assert edited["doc_type"] == "Doctoral Dissertation"

        # 6. Bulk-delete ALL documents matching max_size_kb=100 (DB + disk!)
        r_del = client.post(
            "/api/features/documents/bulk-delete",
            headers=headers,
            json={
                "delete_all_matching": True,
                "delete_disk_files": True,
                "repository_id": repo_id,
                "max_size_kb": 100,
            },
        )
        assert r_del.status_code == 200, r_del.text
        dres = r_del.json()
        assert dres["deleted_documents"] == 2
        assert dres["deleted_disk_files"] == 2
        assert not f_small_fee.exists()
        assert not f_small_abs.exists()
        assert f_real_thesis.exists()

        # Confirm only the clean 1.5MB thesis remains
        r_rem = client.get(f"/api/features/documents?repository_id={repo_id}", headers=headers)
        assert r_rem.json()["total"] == 1
        assert r_rem.json()["items"][0]["document_file_id"] == real_doc_id


def test_campaign_csv_url_import_community_selection_and_wipe_all_data(tmp_path: Path, monkeypatch):
    data_dir, test_app = _setup_isolated_env(tmp_path, monkeypatch)

    hf_cache = data_dir / "hf_models_cache"
    hf_cache.mkdir(parents=True, exist_ok=True)
    sentinel_model = hf_cache / "sentinel_keep.txt"
    sentinel_model.write_text("keep-me", encoding="utf-8")

    junk_file = data_dir / "old_export.zip"
    junk_file.write_bytes(b"zip-bytes")

    db = SessionLocal()
    try:
        user = _seed_admin(db)
        db.commit()
        token = create_access_token(subject=str(user.id), role=user.role)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(test_app) as client:
        # 1. Download CSV template
        r_tpl = client.get("/api/campaigns/repositories-csv-template", headers=headers)
        assert r_tpl.status_code == 200
        assert "university_name,repository_url" in r_tpl.text

        # 2. Add single university repository URL
        r_add = client.post(
            "/api/campaigns/add-repository",
            headers=headers,
            json={
                "url": "https://repository.riarauniversity.ac.ke",
                "university_name": "Riara University",
                "country": "KE",
                "probe_live": False,
            },
        )
        assert r_add.status_code == 201, r_add.text
        riara_id = r_add.json()["repository"]["repository_id"]

        # 3. Bulk CSV import of university URLs
        csv_body = (
            "university_name,repository_url,country\n"
            "Mount Kenya University,https://erepository.mku.ac.ke,KE\n"
            "USIU Africa,https://erepo.usiu.ac.ke,KE\n"
            "Riara University,https://repository.riarauniversity.ac.ke,KE\n"
        ).encode("utf-8")
        r_imp = client.post(
            "/api/campaigns/import-repositories-csv?probe_live=false",
            headers=headers,
            files={"file": ("universities.csv", csv_body, "text/csv")},
        )
        assert r_imp.status_code == 200, r_imp.text
        imp_data = r_imp.json()
        assert imp_data["imported_count"] == 2
        assert imp_data["reused_count"] == 1
        assert imp_data["error_count"] == 0

        # 4. Seed communities & save selected community/collection scope
        db = SessionLocal()
        try:
            comm = Community(repository_id=riara_id, external_id="comm_theses_1", name="Postgraduate Theses & Dissertations")
            db.add(comm)
            db.flush()
            coll = Collection(repository_id=riara_id, community_id=comm.id, external_id="coll_msc_1", name="MSc Computer Science", item_count=42)
            db.add(coll)
            db.commit()
        finally:
            db.close()

        r_save_sc = client.put(
            f"/api/campaigns/repositories/{riara_id}/selected-communities",
            headers=headers,
            json={
                "community_external_ids": ["comm_theses_1"],
                "collection_external_ids": ["coll_msc_1"],
            },
        )
        assert r_save_sc.status_code == 200
        assert r_save_sc.json()["selected_community_external_ids"] == ["comm_theses_1"]

        # Confirm presets endpoint surfaces custom_repositories + saved community selection
        r_pre = client.get("/api/campaigns/presets", headers=headers)
        assert r_pre.status_code == 200
        customs = r_pre.json()["custom_repositories"]
        riara_entry = next(x for x in customs if x["repository_id"] == riara_id)
        assert riara_entry["selected_community_external_ids"] == ["comm_theses_1"]

        # Create draft campaign scoped to selected communities
        r_camp = client.post(
            "/api/campaigns",
            headers=headers,
            json={
                "name": "Scoped Riara & MKU Campaign",
                "repository_ids": [riara_id],
                "auto_start": False,
                "target_total_docs": 50,
            },
        )
        assert r_camp.status_code == 201, r_camp.text
        camp_id = r_camp.json()["id"]
        assert r_camp.json()["progress_snapshot"]["selected_scopes_by_repo"][str(riara_id)]["community_external_ids"] == ["comm_theses_1"]

        # 5. Wipe All Data: reject wrong confirmation
        r_bad = client.post(
            "/api/settings/wipe-all-data",
            headers=headers,
            json={"confirmation": "wrong"},
        )
        assert r_bad.status_code == 400

        # 6. Wipe All Data (keeping repositories + HF model cache)
        r_wipe1 = client.post(
            "/api/settings/wipe-all-data",
            headers=headers,
            json={
                "confirmation": "WIPE ALL DATA",
                "delete_repositories": False,
                "delete_disk_files": True,
                "keep_hf_model_cache": True,
            },
        )
        assert r_wipe1.status_code == 200, r_wipe1.text
        w1 = r_wipe1.json()
        assert w1["status"] == "wiped"
        assert w1["deleted_counts"]["harvest_campaigns"] >= 1
        assert w1["repositories_preserved"] is True
        assert sentinel_model.exists(), "hf_models_cache must be preserved!"
        assert not junk_file.exists(), "old_export.zip must be cleaned!"

        # Campaign is gone, but Riara repo + admin user still exist
        assert client.get(f"/api/campaigns/{camp_id}", headers=headers).status_code == 404
        assert len(client.get("/api/repositories", headers=headers).json()) >= 1

        # 7. Wipe All Data including repositories (full blank slate)
        r_wipe2 = client.post(
            "/api/settings/wipe-all-data",
            headers=headers,
            json={
                "confirmation": "WIPE ALL DATA",
                "delete_repositories": True,
                "delete_disk_files": True,
                "keep_hf_model_cache": True,
            },
        )
        assert r_wipe2.status_code == 200, r_wipe2.text
        assert client.get("/api/repositories", headers=headers).json() == []
        # Admin login still works!
        assert client.get("/api/settings", headers=headers).status_code == 200
