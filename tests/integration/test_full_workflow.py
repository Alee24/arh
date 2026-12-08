from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import SessionLocal, reset_engine
from backend.app.main import create_app
from backend.app.models.models import DocumentFile, HarvestingJob
from backend.app.services.download_engine import download_single_document
from repository_adapters.base import SafeHttpClient
from repository_adapters.detector import detect_repository_platform
from repository_adapters.registry import get_adapter
from tests.fixtures.mock_repositories import MockRepositoryServer, PDF_THESIS_2018


def test_platform_detection_across_all_repository_types():
    for mode, expected_platform in [
        ("dspace7", "dspace_7_8"),
        ("dspace6", "dspace_5_6"),
        ("invenio", "invenio_rdm"),
        ("oai", "oai_pmh"),
        ("custom_web", "custom_web"),
    ]:
        with MockRepositoryServer(mode=mode) as srv:
            with SafeHttpClient(rate_limit_rps=20.0, allow_private=True) as client:
                det = detect_repository_platform(srv.base_url, client)
                assert det.platform_type == expected_platform, f"Failed detecting {mode}: got {det.platform_type}"
                adapter = get_adapter(det, client)
                hier = adapter.discover_hierarchy()
                subs = list(adapter.iter_submissions())
                assert len(subs) >= 1
                assert len(hier.communities) + len(hier.collections) >= 1


def test_end_to_end_harvest_resume_export_and_reproducible_dataset(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "test_arh.db"
    data_dir = tmp_path / "datasets"
    logs_dir = tmp_path / "logs"

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ARH_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ARH_LOGS_DIR", str(logs_dir))
    monkeypatch.setenv("ARH_ALLOW_PRIVATE_NETWORKS", "true")
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    get_settings.cache_clear()

    eng = reset_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=eng)

    app = create_app()
    client = TestClient(app)

    # 1. Initial admin account setup
    st = client.get("/api/auth/status").json()
    assert st["needs_initial_setup"] is True

    setup_res = client.post(
        "/api/auth/setup",
        json={"email": "lead@uonbi.ac.ke", "full_name": "Dr. Lead Researcher", "password": "SecurePassword123!"},
    )
    assert setup_res.status_code == 201
    token = setup_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    with MockRepositoryServer(mode="dspace7") as srv:
        # 2. Probe repository URL & preview hierarchy
        probe = client.post("/api/repositories/probe", json={"url": srv.base_url}, headers=headers)
        assert probe.status_code == 200
        probe_data = probe.json()
        assert probe_data["detection"]["platform_type"] == "dspace_7_8"
        assert len(probe_data["hierarchy"]["communities"]) == 1
        assert len(probe_data["hierarchy"]["collections"]) == 1

        # 3. Register repository
        reg = client.post(
            "/api/repositories",
            json={
                "entry_url": srv.base_url,
                "institution_name": "University of Nairobi",
                "concurrency_limit": 2,
                "rate_limit_rps": 15.0,
                "allowed_formats": ["pdf"],
                "include_supplementary": False,
            },
            headers=headers,
        )
        assert reg.status_code == 201
        repo_id = reg.json()["id"]

        # 4. Discover submissions (tests 2-page pagination!)
        disc = client.post(f"/api/repositories/{repo_id}/discover", headers=headers)
        assert disc.status_code == 200
        assert disc.json()["submissions_discovered"] == 4

        # 5. Preview eligible documents published before 2021-01-01 (should exclude 2023 thesis!)
        preview = client.post(
            f"/api/repositories/{repo_id}/preview-eligible",
            json={
                "date_filter": {
                    "date_field": "publication",
                    "published_before": "2021-01-01",
                    "exclude_missing_or_ambiguous": True,
                },
                "allowed_formats": ["pdf"],
                "include_supplementary": False,
            },
            headers=headers,
        )
        assert preview.status_code == 200
        assert preview.json()["total_eligible_submissions"] == 3  # 2018, 2020, 2019-05 (2023 excluded!)

        # 6. Test interrupted download recovery (.part Range resume) before full job
        with SessionLocal() as db:
            first_doc = db.query(DocumentFile).filter(DocumentFile.original_filename == "consensus_2018.pdf").first()
            assert first_doc is not None
            temp_job = HarvestingJob(repository_id=repo_id, job_type="harvest", status="running")
            db.add(temp_job)
            db.commit()
            part_dir = data_dir / ".arh_in_progress"
            part_dir.mkdir(parents=True, exist_ok=True)
            # Write first 120 bytes as an interrupted partial download
            (part_dir / f"file_{first_doc.id}.part").write_bytes(PDF_THESIS_2018[:120])
            res_resume = download_single_document(
                job_id=temp_job.id,
                document_file_id=first_doc.id,
                output_base_dir=data_dir,
                date_field="publication",
                allowed_formats=["pdf"],
                rate_limit_rps=15.0,
                respect_robots_txt=True,
                max_retries=2,
                timeout_seconds=15,
                max_file_size_bytes=50 * 1024 * 1024,
                allow_private=True,
                operating_mode="full_download",
            )
            assert res_resume["status"] == "completed"
            assert Path(res_resume["local_path"]).exists()
            assert "University_of_Nairobi" in res_resume["local_path"]
            assert "2018/03/2018-03-15_" in res_resume["local_path"]

        # 7. Launch harvesting job via API (processes remaining files: 2020 PDF succeeds, duplicate skipped, HTML fake PDF fails!)
        job_res = client.post(
            "/api/jobs",
            json={
                "repository_id": repo_id,
                "job_type": "harvest",
                "operating_mode": "full_download",
                "date_filter_config": {"date_field": "publication", "published_before": "2021-01-01"},
                "allowed_formats": ["pdf"],
                "include_supplementary": False,
                "concurrency": 2,
                "rate_limit_rps": 15.0,
            },
            headers=headers,
        )
        assert job_res.status_code == 201
        job_data = job_res.json()
        assert job_data["status"] == "completed"
        assert job_data["downloads_completed"] >= 2
        assert job_data["duplicates_skipped"] == 1
        assert job_data["downloads_failed"] == 1  # fake HTML error page masquerading as PDF caught!

        # Verify failed attempts report captured invalid_html_error
        attempts = client.get(f"/api/jobs/{job_data['id']}/attempts?only_failed=true", headers=headers).json()
        assert len(attempts) >= 1
        assert any("invalid_html_error" in (a["error_message"] or "") for a in attempts)

        # 8. Incremental rescan should not duplicate records
        inc = client.post(f"/api/repositories/{repo_id}/discover?incremental=true", headers=headers)
        assert inc.status_code == 200

        # 9. Export metadata in CSV, JSON, and JSONL
        for fmt in ("csv", "json", "jsonl"):
            exp = client.post("/api/documents/export", json={"format": fmt}, headers=headers)
            assert exp.status_code == 200
            assert len(exp.text) > 50

        # 10. Generate reproducible ML Research Dataset with 2021-01-01 cutoff
        ds_res = client.post(
            "/api/datasets",
            json={
                "name": "Pre2021_Academic_Corpus",
                "version": "1.0.0",
                "cutoff_date": "2021-01-01",
                "random_seed": 42,
                "filter_config": {"require_before_cutoff": True},
                "text_processing_config": {
                    "remove_references": True,
                    "remove_appendices": True,
                    "remove_repetitive_headers": True,
                    "min_quality_score": 0.1,
                    "min_word_count": 10,
                    "paragraph_min_words": 10,
                    "deduplication": "near",
                    "drop_duplicates": True,
                    "export_paragraphs": True,
                },
                "split_config": {"group_by": "author", "train_ratio": 0.6, "val_ratio": 0.2, "test_ratio": 0.2},
                "auto_build": True,
            },
            headers=headers,
        )
        assert ds_res.status_code == 201
        ds = ds_res.json()
        assert ds["status"] == "ready"
        assert ds["total_documents"] == 2
        assert ds["has_manifest"] is True
        assert ds["has_methodology"] is True

        # Check provisional candidate_human labels & perform manual review override
        labels = client.get(f"/api/datasets/{ds['id']}/labels", headers=headers).json()
        assert len(labels) == 2
        assert all(l["label"] == "candidate_human" for l in labels)

        rev = client.patch(
            f"/api/datasets/{ds['id']}/labels/{labels[0]['id']}",
            json={"label": "verified_human", "review_status": "approved", "review_notes": "Checked archive deposit log"},
            headers=headers,
        )
        assert rev.status_code == 200
        assert rev.json()["label"] == "verified_human"

        # Check manifest, methodology, and ZIP bundle download
        manifest = client.get(f"/api/datasets/{ds['id']}/manifest", headers=headers).json()
        assert manifest["dataset_version"] == "1.0.0"
        assert manifest["random_seed"] == 42
        assert len(manifest["document_checksums"]) == 2

        meth = client.get(f"/api/datasets/{ds['id']}/methodology", headers=headers).json()
        assert "candidate_human" in meth["markdown"]

        bundle = client.get(f"/api/datasets/{ds['id']}/download-bundle", headers=headers)
        assert bundle.status_code == 200
        assert bundle.headers["content-type"] == "application/zip"

        # Dashboard summary check
        dash = client.get("/api/dashboard/summary", headers=headers).json()
        assert dash["metrics"]["registered_repositories"] == 1
        assert dash["metrics"]["downloaded_documents"] >= 2
        assert dash["metrics"]["research_datasets"] == 1
