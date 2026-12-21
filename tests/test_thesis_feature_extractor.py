from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.config import get_settings
from backend.app.core.security import create_access_token
from backend.app.db.session import SessionLocal
from backend.app.main import app
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DocumentFile,
    Institution,
    Repository,
    User,
)
from backend.app.services.document_feature_service import (
    THESIS_AI_DETECTOR_COLUMNS,
    THESIS_DOCUMENT_FEATURES_CSV_COLUMNS,
    run_bulk_document_feature_extraction,
)
from backend.app.services.stylometrics_service import (
    FEATURE_SCHEMA_VERSION,
    STYLOMETRIC_AI_CSV_COLUMNS,
    extract_linguistic_features,
    flatten_stylometric_and_ai_columns,
)


def _sample_kenyan_thesis_prose(variant: int = 1) -> str:
    if variant == 1:
        return (
            "The study sought to investigate the determinants of organisational behaviour and financial "
            "performance among small and medium enterprises in Nairobi County, Kenya. According to the "
            "findings, the descriptive research design enabled systematic analysis of the target population "
            "using stratified random sampling. Data was collected via structured questionnaires administered "
            "to finance managers across thirty commercial centres. Furthermore, the findings revealed that "
            "standardised governance practices significantly improved long-term sustainability (Kamau, 2018).\n\n"
            "In addition, it was observed that credit access remains pivotal for enterprise growth! "
            "However, why do many rural firms still face persistent constraints? Empirical regression modelling "
            "in Statistical Package for Social Sciences established that interest-rate volatility and "
            "collateral requirements jointly explained sixty-two percent of observed variance. Based on the "
            "findings, the study recommends that regulatory authorities prioritise inclusive financing "
            "programmes. This implies that coordinated policy interventions can foster resilient expansion "
            "across regional markets, although structural bottlenecks persist in under-served counties.\n\n"
            "Moreover, qualitative interviews corroborated the quantitative results. Senior administrators "
            "emphasised that institutional capacity, transparent auditing, and disciplined working-capital "
            "utilisation remain indispensable. It can be concluded that sustained enterprise competitiveness "
            "depends on both internal managerial competence and supportive macroeconomic conditions."
        )
    return (
        "This dissertation examines wireless sensor network routing protocols deployed across agricultural "
        "irrigation schemes in Nakuru and Kiambu counties. Short pulses conserve battery life. Yet erratic "
        "topography introduces severe multipath fading across terraced highlands, forcing adaptive duty-cycle "
        "recalibration during prolonged seasonal rains (Ochieng et al., 2017).\n\n"
        "Experimental telemetry logs collected over fourteen months demonstrated non-linear latency spikes "
        "whenever node density dropped below critical thresholds. Unlike purely theoretical simulations, "
        "field prototypes endured solar panel dust occlusion, intermittent GSM backhaul outages, and rodent "
        "cable damage. Consequently, fault-tolerant mesh topologies outperformed static star architectures "
        "by nearly thirty-eight percent on packet delivery ratio while maintaining acceptable energy budgets."
    )


def test_v4_stylometrics_computes_burstiness_entropy_and_kenyan_l2_markers():
    feats = extract_linguistic_features(_sample_kenyan_thesis_prose(1), use_spacy=False)
    assert feats["feature_schema_version"] == FEATURE_SCHEMA_VERSION == "4.0"
    flat = flatten_stylometric_and_ai_columns(feats)
    assert len(flat) == len(STYLOMETRIC_AI_CSV_COLUMNS)
    assert len(STYLOMETRIC_AI_CSV_COLUMNS) >= 130

    # Length & Burstiness checks
    assert flat["stylo_word_count"] > 150
    assert flat["ling_burstiness_cv"] > 0
    assert flat["ling_burstiness_fano_factor"] > 0
    assert 0.0 <= flat["ling_sentence_length_gini"] <= 1.0
    assert flat["ling_paragraph_length_cv"] >= 0.0

    # Perplexity / Entropy / Common-word coverage checks
    assert flat["ai_shannon_token_entropy"] > 4.0
    assert flat["ai_local_perplexity_proxy"] > 1.0
    assert 0.0 < flat["ai_common_word_coverage_ratio"] <= 1.0
    assert 0.0 < flat["ai_word_rarity_ratio"] < 1.0

    # Kenyan / Commonwealth British English & formulaic thesis framing markers
    assert flat["ke_british_spelling_per_1k"] > 0.0
    assert flat["ke_formulaic_thesis_phrases_per_1k"] > 0.0
    assert flat["ke_discourse_connective_total_per_1k"] > 0.0
    assert flat["ke_mean_clause_length_words"] > 0.0


def test_document_feature_extractor_csv_export_and_5_detector_import_roundtrip(tmp_path: Path):
    settings = get_settings()
    work_dir = settings.data_dir.resolve() / f"test_feat_{tmp_path.name}"
    work_dir.mkdir(parents=True, exist_ok=True)

    va1 = work_dir / "view_a_1.txt"
    va2 = work_dir / "view_a_2.txt"
    va1.write_text(_sample_kenyan_thesis_prose(1), encoding="utf-8")
    va2.write_text(_sample_kenyan_thesis_prose(2), encoding="utf-8")

    pdf1 = work_dir / "2018_uon_sme_governance.pdf"
    pdf2 = work_dir / "2017_jkuat_wsn_irrigation.pdf"
    pdf1.write_bytes(b"%PDF-1.4\nplaceholder1")
    pdf2.write_bytes(b"%PDF-1.4\nplaceholder2")

    db = SessionLocal()
    try:
        user = db.query(User).first()
        if not user:
            user = User(
                email="feat_tester@example.com",
                full_name="Feature Tester",
                hashed_password="x",
                role="admin",
                is_active=True,
            )
            db.add(user)
            db.flush()

        inst = Institution(name=f"University of Nairobi {tmp_path.name}", country="Kenya")
        db.add(inst)
        db.flush()

        repo = Repository(
            institution_id=inst.id,
            institution_canonical="University of Nairobi",
            name="UoN Feature Test Repo",
            entry_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            base_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            normalized_base_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            platform_type="dspace_7_8",
            discovery_strategy="rest_api",
        )
        db.add(repo)
        db.flush()

        s1 = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"feat-s1-{tmp_path.name}",
            title="Organisational Behaviour and SME Performance in Nairobi",
            discipline_stratum="Business & Economics",
            doc_type_normalized="Master's Thesis",
            author_pseudonym_id="AUTH_FEAT00000001",
            repo_year=2018,
            year_verified=2018,
            provenance_status="VERIFIED_PRE_CUTOFF",
            submission_url="https://erepository.uonbi.ac.ke/handle/11295/700001",
        )
        s2 = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"feat-s2-{tmp_path.name}",
            title="Adaptive Wireless Sensor Routing for Irrigation Schemes",
            discipline_stratum="Computing & Engineering",
            doc_type_normalized="Doctoral Dissertation",
            author_pseudonym_id="AUTH_FEAT00000002",
            repo_year=2017,
            year_verified=2017,
            provenance_status="VERIFIED_PRE_CUTOFF",
            submission_url="https://erepository.uonbi.ac.ke/handle/11295/700002",
        )
        db.add_all([s1, s2])
        db.flush()

        db.add_all([
            DateMetadata(submission_id=s1.id, date_role="publication", raw_value="2018-06-14", normalized_iso="2018-06-14", year=2018, precision="day", source_field="dc.date.issued"),
            DateMetadata(submission_id=s2.id, date_role="publication", raw_value="2017-11-02", normalized_iso="2017-11-02", year=2017, precision="day", source_field="dc.date.issued"),
        ])

        df1 = DocumentFile(
            submission_id=s1.id,
            repository_id=repo.id,
            original_filename=pdf1.name,
            download_url="https://erepository.uonbi.ac.ke/bitstreams/701/content",
            mime_type="application/pdf",
            detected_format="pdf",
            download_status="completed",
            local_path=str(pdf1),
            view_a_path=str(va1),
            file_size_bytes=pdf1.stat().st_size,
            eligibility_status="INCLUDED",
        )
        df2 = DocumentFile(
            submission_id=s2.id,
            repository_id=repo.id,
            original_filename=pdf2.name,
            download_url="https://erepository.uonbi.ac.ke/bitstreams/702/content",
            mime_type="application/pdf",
            detected_format="pdf",
            download_status="completed",
            local_path=str(pdf2),
            view_a_path=str(va2),
            file_size_bytes=pdf2.stat().st_size,
            eligibility_status="INCLUDED",
        )
        db.add_all([df1, df2])
        db.commit()

        repo_id = repo.id
        df1_id, df2_id = df1.id, df2.id
        token = create_access_token(subject=str(user.id), role=user.role)
    finally:
        db.close()

    # 1. Run bulk document feature extraction
    job_res = run_bulk_document_feature_extraction(repository_id=repo_id, use_spacy=False)
    assert job_res["status"] == "completed"
    assert job_res["extracted"] == 2
    assert job_res["failed"] == 0

    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        # 2. Export Master CSV via signed link & verify exact columns + blank 5 AI detector slots
        r_link = client.post(
            "/api/features/export-csv-link",
            headers=headers,
            json={"repository_id": repo_id, "include_internal_ai": False},
        )
        assert r_link.status_code == 200
        link_data = r_link.json()
        assert link_data["row_count"] == 2
        assert link_data["column_count"] == len(THESIS_DOCUMENT_FEATURES_CSV_COLUMNS)

        r_csv = client.get(link_data["download_url"])
        assert r_csv.status_code == 200
        rows = list(csv.DictReader(io.StringIO(r_csv.content.decode("utf-8-sig"))))
        assert len(rows) == 2
        assert list(rows[0].keys()) == THESIS_DOCUMENT_FEATURES_CSV_COLUMNS
        assert rows[0]["file_name"] == "2018_uon_sme_governance.pdf"
        assert rows[0]["university"] == "University of Nairobi"
        assert rows[0]["date_published"] == "2018-06-14"
        assert float(rows[0]["ling_burstiness_cv"]) > 0
        assert float(rows[0]["ke_formulaic_thesis_phrases_per_1k"]) > 0
        for det_col in THESIS_AI_DETECTOR_COLUMNS:
            assert det_col in rows[0]
            assert rows[0][det_col] == ""  # Never fabricated!

        # 3. Re-import filled CSV with all 5 AI detector predictions (Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks)
        filled_csv = (
            "doc_id,file_name,drillbit_ai_pct,turnitin_ai_pct,gptzero_ai_pct,quillbot_ai_pct,copyleaks_ai_pct,detector_notes\n"
            f"DOC_{df1_id:06d},2018_uon_sme_governance.pdf,42%,38,65.5,50,72.0,High formulaic Kenyan framing\n"
            f"DOC_{df2_id:06d},2017_jkuat_wsn_irrigation.pdf,4,0,8.5,10,5.0,Low FP technical prose\n"
        ).encode("utf-8")

        r_imp = client.post(
            "/api/features/import-detector-csv?threshold_pct=20",
            headers=headers,
            files={"file": ("filled_detectors.csv", filled_csv, "text/csv")},
        )
        assert r_imp.status_code == 200
        imp = r_imp.json()
        assert imp["matched_updated"] == 2

        # 4. Verify report shows 50% FPR across all 5 detectors & codebook downloads cleanly
        r_rep = client.get(f"/api/features/report?repository_id={repo_id}", headers=headers)
        assert r_rep.status_code == 200
        rep = r_rep.json()
        assert rep["current_v4_documents"] == 2
        assert rep["documents_with_detector_scores"] == 2
        det_map = {d["key"]: d for d in rep["detectors"]}
        for k in ("drillbit", "turnitin", "gptzero", "quillbot", "copyleaks"):
            assert det_map[k]["scored_count"] == 2
            assert det_map[k]["false_positive_rate_pct"] == 50.0

        r_cb = client.get("/api/features/codebook-csv", headers=headers)
        assert r_cb.status_code == 200
        assert "drillbit_ai_pct" in r_cb.content.decode("utf-8-sig")
        assert "ke_formulaic_thesis_phrases_per_1k" in r_cb.content.decode("utf-8-sig")
