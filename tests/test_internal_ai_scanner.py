from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.security import create_access_token
from backend.app.db.session import SessionLocal
from backend.app.main import app
from backend.app.models.models import User
from backend.app.services.ai_scanner_service import INTERNAL_AI_CSV_COLUMNS, scan_text_internal_ai
from backend.app.services.document_feature_service import (
    THESIS_DOCUMENT_FEATURES_CSV_COLUMNS,
    THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS,
)


def _sample_thesis_text() -> str:
    return (
        "The study sought to investigate the determinants of organisational performance and financial "
        "sustainability among small and medium enterprises in Nairobi County, Kenya. Furthermore, "
        "according to the findings, the descriptive research design enabled systematic analysis of the "
        "target population using stratified random sampling. Data was collected through structured "
        "questionnaires administered across commercial centres in 2018. Consequently, the findings "
        "revealed that standardised governance frameworks significantly improved long-term resilience.\n\n"
        "Moreover, it was observed that institutional capacity plays a pivotal role in fostering "
        "sustainable development. Based on the findings, the study recommends that regulatory bodies "
        "prioritise inclusive credit programmes across regional markets. In conclusion, this implies "
        "that coordinated policy interventions underscore the importance of disciplined management "
        "practices across Kenyan public and private organisations."
    )


def test_internal_ai_scanner_statistical_mode_returns_drivers_and_passages():
    res = scan_text_internal_ai(_sample_thesis_text(), use_neural=False)
    assert 0.0 <= res["internal_ai_score_pct"] <= 100.0
    assert res["internal_ai_band"] in {"high_fp_risk", "moderate_fp_risk", "low_human_like"}
    assert res["chunks_analyzed"] >= 1
    assert len(res["top_flagged_passages"]) >= 1
    assert isinstance(res["false_positive_drivers"], list)


def test_upload_document_single_ai_scan_and_high_ai_false_positive_exports(tmp_path: Path):
    db = SessionLocal()
    try:
        user = db.query(User).first()
        if not user:
            user = User(
                email="aiscan_tester@example.com",
                full_name="AI Scan Tester",
                hashed_password="x",
                role="admin",
                is_active=True,
            )
            db.add(user)
            db.commit()
        token = create_access_token(subject=str(user.id), role=user.role)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    body_bytes = _sample_thesis_text().encode("utf-8")

    with TestClient(app) as client:
        # 1. Upload document directly on Thesis Feature Extractor page (with offline/statistical AI scan for fast unit test)
        r_up = client.post(
            "/api/features/upload-document",
            headers=headers,
            files=[("files", (f"2018_kenya_thesis_{tmp_path.name}.txt", body_bytes, "text/plain"))],
            data={
                "university": "University of Nairobi",
                "date_published": "2018-07-10",
                "discipline": "Business & Economics",
                "doc_type": "Master's Thesis",
                "run_ai_scan": "true",
                "use_neural": "false",
            },
        )
        assert r_up.status_code == 200
        up_data = r_up.json()
        assert up_data["uploaded_count"] == 1
        rec = up_data["results"][0]
        assert rec["status"] == "processed"
        assert rec["internal_ai_score_pct"] is not None
        doc_id = rec["document_file_id"]

        # 2. Single-document AI Score endpoint returns full breakdown & drivers
        r_ai = client.post(
            f"/api/features/documents/{doc_id}/ai-scan?force_rescan=false&use_neural=false",
            headers=headers,
        )
        assert r_ai.status_code == 200
        ai_data = r_ai.json()
        assert ai_data["document_file_id"] == doc_id
        assert ai_data["internal_ai_score_pct"] >= 0.0
        assert "top_flagged_passages" in ai_data["scan"]
        assert "false_positive_drivers" in ai_data["scan"]

        # 3. Export CSV with Internal AI Score columns ON vs OFF
        r_lnk_on = client.post(
            "/api/features/export-csv-link",
            headers=headers,
            json={"include_internal_ai": True},
        )
        assert r_lnk_on.status_code == 200
        assert r_lnk_on.json()["column_count"] == len(THESIS_DOCUMENT_FEATURES_WITH_INTERNAL_AI_CSV_COLUMNS)
        r_csv_on = client.get(r_lnk_on.json()["download_url"])
        rows_on = list(csv.DictReader(io.StringIO(r_csv_on.content.decode("utf-8-sig"))))
        for c in INTERNAL_AI_CSV_COLUMNS:
            assert c in rows_on[0]

        r_lnk_off = client.post(
            "/api/features/export-csv-link",
            headers=headers,
            json={"include_internal_ai": False},
        )
        assert r_lnk_off.status_code == 200
        assert r_lnk_off.json()["column_count"] == len(THESIS_DOCUMENT_FEATURES_CSV_COLUMNS)

        # 4. High-AI False-Positive focus exports (CSV + streaming ZIP64 of original files)
        r_hi_csv = client.post(
            "/api/features/export-csv-link",
            headers=headers,
            json={"include_internal_ai": True, "min_internal_ai_pct": 0.0},
        )
        assert r_hi_csv.status_code == 200
        assert r_hi_csv.json()["row_count"] >= 1

        r_hi_zip = client.post(
            "/api/features/high-ai-pdfs-ticket",
            headers=headers,
            json={"min_internal_ai_pct": 0.0},
        )
        assert r_hi_zip.status_code == 200
        tkt = r_hi_zip.json()
        assert tkt["file_count"] >= 1
        r_z = client.get(tkt["download_url"])
        assert r_z.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_z.content)) as zf:
            assert zf.testzip() is None
            assert any("pct_DOC_" in n for n in zf.namelist())
