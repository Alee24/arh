from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "isolated_manuscript_ethics.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ARH_DATA_DIR", str(data_dir))
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")

    from backend.app.core.config import get_settings

    get_settings.cache_clear()
    from backend.app.db.base import Base
    from backend.app.db.session import SessionLocal, reset_engine
    import backend.app.models  # noqa: F401

    eng = reset_engine(f"sqlite:///{db_file}")
    assert str(eng.url).startswith("sqlite"), f"Safety guard failed: {eng.url}"
    Base.metadata.create_all(bind=eng)

    from backend.app.core.security import create_access_token, hash_password
    from backend.app.models.models import (
        AcademicSubmission,
        DocumentFile,
        Institution,
        Repository,
        ThesisAnalyticsRun,
        User,
    )

    db = SessionLocal()
    user = User(
        email="researcher@riara.ac.ke",
        full_name="Alex Researcher",
        password_hash=hash_password("TestPass123!"),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.flush()

    i1 = Institution(name="University of Nairobi", canonical_name="University of Nairobi", country="Kenya")
    i2 = Institution(name="Strathmore University", canonical_name="Strathmore University", country="Kenya")
    db.add_all([i1, i2])
    db.flush()

    r1 = Repository(
        institution_id=i1.id,
        name="University of Nairobi IR",
        base_url="https://erepository.uonbi.ac.ke",
        entry_url="https://erepository.uonbi.ac.ke",
        institution_canonical="University of Nairobi",
    )
    r2 = Repository(
        institution_id=i2.id,
        name="Strathmore SU-Plus",
        base_url="https://su-plus.strathmore.edu",
        entry_url="https://su-plus.strathmore.edu",
        institution_canonical="Strathmore University",
    )
    db.add_all([r1, r2])
    db.flush()

    sub = AcademicSubmission(
        repository_id=r1.id,
        external_id="handle:11295/99999",
        submission_url="https://erepository.uonbi.ac.ke/handle/11295/99999",
        title="Empirical Study of Formal Prose in Kenyan Theses",
        year_verified=2018,
        repo_year=2018,
        discipline_stratum="Computing & Engineering",
        doc_type_normalized="Master's Thesis",
        provenance_status="VERIFIED_PRE_CUTOFF",
    )
    db.add(sub)
    db.flush()

    pdf_p = data_dir / "sample_thesis.txt"
    pdf_p.write_text("This study sought to examine formal academic writing across Kenyan universities.", encoding="utf-8")
    doc = DocumentFile(
        submission_id=sub.id,
        repository_id=r1.id,
        download_url="https://erepository.uonbi.ac.ke/bitstream/1/sample.pdf",
        original_filename="sample_thesis.pdf",
        detected_format="pdf",
        mime_type="application/pdf",
        local_path=str(pdf_p),
        file_size_bytes=204800,
        download_status="completed",
        eligibility_status="INCLUDED",
        word_count=1200,
        internal_ai_score_pct=62.5,
        internal_ai_band="High FP Risk",
        internal_ai_scan_json={
            "combined_score_pct": 62.5,
            "roberta_ai_pct": 74.0,
            "fast_detectgpt_pct": 51.0,
        },
        stylometric_features={
            "stylo_avg_sentence_length": 24.5,
            "ling_burstiness_cv": 0.31,
            "stylo_heylighen_formality_f": 73.2,
        },
    )
    db.add(doc)

    # Create a representative ThesisAnalyticsRun including null VIF (testing Objective 2 edge case too!)
    run = ThesisAnalyticsRun(
        run_code="RUN_TEST_20260101",
        title="Test Empirical Run",
        target_detector="internal_ensemble",
        fp_threshold_pct=50.0,
        approach="approach_b",
        status="completed",
        random_seed=42,
        sample_size_n=120,
        fp_events_k=36,
        created_by_user_id=user.id,
        objective1_json={
            "total_human_corpus_n": 120,
            "target_detector": "internal_ensemble",
            "hypothesis_h01": {"decision": "REJECT H01", "summary": "FPR differed significantly across detectors."},
            "detector_benchmark_table": [
                {
                    "key": "internal_ensemble",
                    "label": "ARH Internal Ensemble",
                    "category": "open_source",
                    "threshold_pct": 50.0,
                    "n_valid": 120,
                    "fp_count": 36,
                    "fpr_pct": 30.0,
                    "wilson_ci_low": 22.5,
                    "wilson_ci_high": 38.7,
                    "specificity_pct": 70.0,
                    "mean_score_pct": 41.2,
                    "sd_score_pct": 18.4,
                    "median_score_pct": 38.0,
                    "iqr_score_pct": 24.5,
                }
            ],
            "cochran_q": {"q_statistic": 18.4, "p_value": 0.0004, "df": 3, "n_paired_docs": 120},
            "mcnemar_pairwise": [
                {
                    "detector_a": "RoBERTa-AI",
                    "detector_b": "Fast-DetectGPT",
                    "n_paired": 120,
                    "fpr_diff_pp": 12.5,
                    "b_only_a_fp": 20,
                    "c_only_b_fp": 5,
                    "p_raw": 0.004,
                    "p_holm": 0.012,
                    "significant_005": True,
                }
            ],
            "subgroup_fpr": {
                "university": [
                    {"group": "University of Nairobi", "n_valid": 70, "fp_count": 21, "fpr_pct": 30.0, "wilson_ci_low": 20.5, "wilson_ci_high": 41.5},
                    {"group": "Strathmore University", "n_valid": 50, "fp_count": 15, "fpr_pct": 30.0, "wilson_ci_low": 19.1, "wilson_ci_high": 43.8},
                ]
            },
        },
        objective2_json={
            "n_fp": 36,
            "n_tn": 84,
            "target_detector": "internal_ensemble",
            "fp_threshold_pct": 50.0,
            "hypothesis_h02": {"decision": "REJECT H02", "summary": "Stylometric features significantly differentiated FPs from TNs."},
            "univariate_table": [
                {
                    "feature": "ling_burstiness_cv",
                    "label": "Sentence Length Burstiness (CV)",
                    "family": "Burstiness & Sentence Length",
                    "fp_mean": 0.31,
                    "fp_sd": 0.08,
                    "tn_mean": 0.48,
                    "tn_sd": 0.11,
                    "cliffs_delta": -0.45,
                    "cliffs_ci_low": -0.61,
                    "cliffs_ci_high": -0.28,
                    "hedges_g": -0.82,
                    "mann_whitney_p": 0.0002,
                    "primary_q_fdr": 0.0014,
                    "significant_fdr_005": True,
                    "direction": "Lower in FPs",
                }
            ],
            "vif_table": [
                {"feature": "ling_burstiness_cv", "label": "Burstiness CV", "vif": 2.15, "status": "Acceptable (<5)"},
                {"feature": "collinear_feat", "label": "Collinear Feature", "vif": None, "status": "Severe Collinearity"},
            ],
            "adjusted_regression": {
                "method": "L2-penalized Logistic Regression",
                "predictors": [
                    {
                        "predictor": "ling_burstiness_cv",
                        "label": "Burstiness CV",
                        "is_confounder": False,
                        "beta": -0.78,
                        "odds_ratio": 0.458,
                        "or_ci_low": 0.29,
                        "or_ci_high": 0.72,
                        "p_value": 0.0008,
                        "significant_005": True,
                    }
                ],
            },
        },
        objective3_json={
            "status": "completed",
            "cv_strategy": "5-fold StratifiedGroupKFold (author_id)",
            "best_model_key": "random_forest",
            "best_model_label": "Random Forest",
            "shap_method": "Out-of-Fold TreeSHAP",
            "hypothesis_h03": {"decision": "REJECT H03", "summary": "Removing Burstiness & Perplexity reduced ROC-AUC significantly."},
            "models": [
                {
                    "key": "random_forest",
                    "label": "Random Forest",
                    "n_features": 28,
                    "roc_auc": 0.8421,
                    "pr_auc": 0.7105,
                    "f1": 0.6842,
                    "balanced_accuracy": 0.7610,
                    "precision": 0.6500,
                    "recall": 0.7222,
                    "brier_score": 0.1620,
                }
            ],
            "shap_global": [
                {
                    "feature": "ling_burstiness_cv",
                    "label": "Sentence Length Burstiness (CV)",
                    "family": "Burstiness & Sentence Length",
                    "mean_abs_shap": 0.142,
                    "perm_auc_drop": 0.064,
                    "feature_shap_spearman": -0.58,
                    "direction": "Lower value increases FP risk",
                }
            ],
            "shap_families": [
                {"family": "Burstiness & Sentence Length", "share_pct": 34.5, "feature_count": 4},
                {"family": "Perplexity & LM Signals", "share_pct": 29.2, "feature_count": 6},
            ],
            "ablation_results": [
                {
                    "config_type": "baseline",
                    "config_name": "Full Feature Set (Baseline)",
                    "n_features": 28,
                    "roc_auc": 0.8421,
                    "delta_roc_auc": 0.0,
                    "delta_roc_ci_low": 0.0,
                    "delta_roc_ci_high": 0.0,
                    "pr_auc": 0.7105,
                    "f1": 0.6842,
                    "mcnemar_p_holm": 1.0,
                },
                {
                    "config_type": "leave_one_group_out",
                    "config_name": "Without Burstiness & Sentence Length",
                    "n_features": 24,
                    "roc_auc": 0.7790,
                    "delta_roc_auc": -0.0631,
                    "delta_roc_ci_low": -0.095,
                    "delta_roc_ci_high": -0.031,
                    "pr_auc": 0.6310,
                    "f1": 0.6012,
                    "mcnemar_p_holm": 0.008,
                },
            ],
        },
        summary_markdown="# Test Run Summary\nSample markdown summary.",
    )
    db.add(run)
    db.commit()

    token = create_access_token(subject=str(user.id), role=user.role)
    db.close()

    from backend.app.main import create_app

    client = TestClient(create_app())
    headers = {"Authorization": f"Bearer {token}"}
    return client, headers, run.run_code


def test_stop_ai_scan_and_persistent_snapshots(isolated_env):
    client, headers, _ = isolated_env

    # 1. Stop AI Scan endpoint succeeds cleanly
    r_stop = client.post("/api/features/ai-scan/stop?job_id=test_job_123", headers=headers)
    assert r_stop.status_code == 200, r_stop.text
    assert r_stop.json()["status"] == "stopping"
    assert r_stop.json()["job_id"] == "test_job_123"

    # 2. Save Snapshot Now creates a durable 289-column CSV
    r_save = client.post("/api/features/ai-scan/snapshots/save-now?label=unit_test", headers=headers)
    assert r_save.status_code == 200, r_save.text
    meta = r_save.json()
    assert meta["filename"].endswith(".csv")
    assert meta["row_count"] == 1
    assert meta["size_bytes"] > 100

    # 3. List Snapshots shows the saved file with signed download_url
    r_list = client.get("/api/features/ai-scan/snapshots", headers=headers)
    assert r_list.status_code == 200
    snaps = r_list.json()["snapshots"]
    assert len(snaps) >= 1
    assert snaps[0]["filename"] == meta["filename"]

    # 4. Download Snapshot via signed URL returns CSV content
    r_dl = client.get(snaps[0]["download_url"])
    assert r_dl.status_code == 200
    assert "internal_ai_score_pct" in r_dl.text
    assert "Empirical Study of Formal Prose in Kenyan Theses" in r_dl.text


def test_chapters_defense_guide_and_colab_generators(isolated_env):
    client, headers, run_code = isolated_env

    # 1. Generate Chapter 4 & 5 APA Word Manuscript
    r_ch = client.post(f"/api/analytics/runs/{run_code}/generate-chapters", headers=headers)
    assert r_ch.status_code == 200, r_ch.text
    ch = r_ch.json()
    assert ch["filename"].endswith(".docx")
    assert "CHAPTER FOUR" in ch["markdown"].upper()
    assert "CHAPTER FIVE" in ch["markdown"].upper()
    r_ch_dl = client.get(ch["download_url"])
    assert r_ch_dl.status_code == 200
    doc_ch = Document(io.BytesIO(r_ch_dl.content))
    full_ch_text = "\n".join(p.text for p in doc_ch.paragraphs)
    assert "CHAPTER FOUR" in full_ch_text.upper()
    assert "CHAPTER FIVE" in full_ch_text.upper()
    assert len(doc_ch.tables) >= 4

    # 2. Generate Supervisor's Viva Defense Guide
    r_gd = client.post(f"/api/analytics/runs/{run_code}/defense-guide", headers=headers)
    assert r_gd.status_code == 200, r_gd.text
    gd = r_gd.json()
    assert gd["filename"].endswith(".docx")
    r_gd_dl = client.get(gd["download_url"])
    assert r_gd_dl.status_code == 200
    doc_gd = Document(io.BytesIO(r_gd_dl.content))
    full_gd_text = "\n".join(p.text for p in doc_gd.paragraphs)
    assert "VIVA" in full_gd_text.upper() or "DEFENSE" in full_gd_text.upper()
    assert "ROC-AUC" in full_gd_text or any("ROC-AUC" in c.text for t in doc_gd.tables for row in t.rows for c in row.cells)

    # 3. Generate Google Colab Notebook (.ipynb) & Companion Guide (.docx)
    r_cb = client.post(f"/api/analytics/runs/{run_code}/colab-package", headers=headers)
    assert r_cb.status_code == 200, r_cb.text
    cb = r_cb.json()
    assert cb["ipynb_filename"].endswith(".ipynb")
    assert cb["guide_docx_filename"].endswith(".docx")

    r_nb = client.get(cb["ipynb_download_url"])
    assert r_nb.status_code == 200
    nb = json.loads(r_nb.content.decode("utf-8"))
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) >= 12
    assert any("StratifiedGroupKFold" in "".join(c["source"]) for c in nb["cells"])

    r_cbg = client.get(cb["guide_docx_download_url"])
    assert r_cbg.status_code == 200
    doc_cbg = Document(io.BytesIO(r_cbg.content))
    assert any("COLAB" in p.text.upper() for p in doc_cbg.paragraphs)


def test_ethics_profile_templates_university_letters_and_zip(isolated_env):
    client, headers, _ = isolated_env

    # 1. Update Researcher Profile
    r_put = client.put(
        "/api/ethics/profile",
        headers=headers,
        json={
            "researcher_name": "Alex Kiprotich",
            "student_reg_no": "MSC/CS/2024/0099",
            "supervisor_1": "Dr. Jane Wanjiku",
            "email": "alex.kiprotich@riarauniversity.ac.ke",
        },
    )
    assert r_put.status_code == 200, r_put.text
    assert r_put.json()["researcher_name"] == "Alex Kiprotich"

    # 2. List Templates & Dynamic Universities
    r_list = client.get("/api/ethics/templates", headers=headers)
    assert r_list.status_code == 200
    body = r_list.json()
    assert len(body["core_templates"]) == 5
    uni_names = {u["university_name"] for u in body["universities"]}
    assert "University of Nairobi" in uni_names
    assert "Strathmore University" in uni_names

    # 3. Download NACOSTI Pack & Verify Auto-Filled Name + Reg No
    r_link = client.post("/api/ethics/download-link", headers=headers, json={"doc_key": "nacosti_pack"})
    assert r_link.status_code == 200
    r_nac = client.get(r_link.json()["download_url"])
    assert r_nac.status_code == 200
    nac_doc = Document(io.BytesIO(r_nac.content))
    nac_text = "\n".join(p.text for p in nac_doc.paragraphs)
    assert "Alex Kiprotich" in nac_text
    assert "MSC/CS/2024/0099" in nac_text
    assert "NACOSTI" in nac_text

    # 4. Download Per-University Permission Letter for University of Nairobi
    r_ul = client.post(
        "/api/ethics/download-link",
        headers=headers,
        json={
            "doc_key": "university_letter",
            "university_name": "University of Nairobi",
            "repository_url": "https://erepository.uonbi.ac.ke",
            "doc_count": 1,
        },
    )
    assert r_ul.status_code == 200
    r_uon = client.get(r_ul.json()["download_url"])
    assert r_uon.status_code == 200
    uon_doc = Document(io.BytesIO(r_uon.content))
    uon_text = "\n".join(p.text for p in uon_doc.paragraphs)
    assert "University of Nairobi" in uon_text
    assert "https://erepository.uonbi.ac.ke" in uon_text
    assert "Alex Kiprotich" in uon_text

    # 5. Download All-in-One ZIP Pack
    r_zl = client.post("/api/ethics/download-link", headers=headers, json={"doc_key": "all_zip"})
    assert r_zl.status_code == 200
    r_zip = client.get(r_zl.json()["download_url"])
    assert r_zip.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r_zip.content))
    names = zf.namelist()
    assert len(names) == 5 + len(body["universities"])
    assert any("NACOSTI" in n for n in names)
    assert any("University_of_Nairobi" in n for n in names)
    assert any("Strathmore_University" in n for n in names)
