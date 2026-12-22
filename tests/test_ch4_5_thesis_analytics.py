from __future__ import annotations

import io
import zipfile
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
from backend.app.services.ai_scanner_service import (
    INTERNAL_AI_CSV_COLUMNS as SCANNER_AI_COLS,
    scan_text_internal_ai,
)
from backend.app.services.document_feature_service import (
    INTERNAL_AI_CSV_COLUMNS as FEATURE_AI_COLS,
)
from backend.app.services.stylometrics_service import extract_linguistic_features


def test_internal_ai_csv_columns_synced_and_bidirectional_explainability():
    assert SCANNER_AI_COLS == FEATURE_AI_COLS
    for required in (
        "internal_roberta_ai_pct",
        "internal_roberta_openai_pct",
        "internal_roberta_academic_pct",
        "internal_fast_detectgpt_ai_pct",
        "internal_binoculars_ai_pct",
        "internal_binoculars_ratio",
        "internal_detect_lrr_ai_pct",
        "internal_detect_lrr_score",
        "internal_neural_perplexity",
        "internal_gltr_top10_pct",
        "explain_perplexity_level",
        "explain_burstiness_level",
        "explain_top_ai_pushing_features",
        "explain_top_human_pulling_features",
    ):
        assert required in SCANNER_AI_COLS

    text = (
        "The study sought to examine the determinants of organisational performance across Kenyan public universities. "
        "Furthermore, according to the findings, structured institutional frameworks significantly enhanced compliance. "
        "Moreover, based on the findings, the study recommends rigorous methodological governance across all faculties. "
        "In contrast, field notes from rural Kisumu cooperatives revealed messy, unpredictable local trade dynamics — "
        "with farmers juggling M-Pesa liquidity, erratic rainfall, and informal credit circles!"
    )
    res = scan_text_internal_ai(text, use_neural=False)
    assert res["score_explanation_summary"]
    assert len(res["feature_contributions"]) >= 12
    assert len(res["model_scores"]) >= 1
    assert isinstance(res["csv_explain_columns"], dict)
    assert "explain_burstiness_level" in res["csv_explain_columns"]


def test_chapter_4_5_thesis_analytics_full_pipeline_and_publication_zip(tmp_path: Path):
    settings = get_settings()
    work_dir = settings.data_dir.resolve() / f"test_ch4_{tmp_path.name}"
    work_dir.mkdir(parents=True, exist_ok=True)

    db = SessionLocal()
    try:
        user = db.query(User).first()
        if not user:
            user = User(
                email="ch4_tester@example.com",
                full_name="Ch4 Tester",
                password_hash="x",
                role="admin",
                is_active=True,
            )
            db.add(user)
            db.flush()

        inst = Institution(name=f"UoN Ch4 {tmp_path.name}", canonical_name="University of Nairobi", country="Kenya")
        db.add(inst)
        db.flush()

        repo = Repository(
            institution_id=inst.id,
            institution_canonical="University of Nairobi",
            name="UoN Ch4 Test Repo",
            entry_url=f"https://erepository.uonbi.ac.ke/ch4_{tmp_path.name}",
            base_url=f"https://erepository.uonbi.ac.ke/ch4_{tmp_path.name}",
            normalized_base_url=f"https://erepository.uonbi.ac.ke/ch4_{tmp_path.name}",
            platform_type="dspace_7_8",
            discovery_strategy="rest_api",
        )
        db.add(repo)
        db.flush()

        # Seed 24 diverse pre-2021 Kenyan academic documents (10 high-AI false positives, 14 low-AI true negatives)
        disciplines = ["Business & Economics", "Computing & Engineering", "Natural & Health Sciences", "Humanities, Education & Social Sciences"]
        doc_types = ["Master's Thesis", "Doctoral Dissertation", "Undergraduate Project"]

        doc_ids = []
        for i in range(24):
            is_fp = i < 10
            if is_fp:
                prose = (
                    f"The study sought to examine the structured determinants of institutional compliance in County {i}. "
                    "Furthermore, according to the findings, the descriptive research design enabled systematic evaluation. "
                    "Moreover, the findings revealed that standardised administrative frameworks significantly improved outcomes. "
                    "Consequently, based on the findings, the study recommends uniform operational governance across organisations. "
                    "In addition, it was observed that formal accountability structures consistently reinforce institutional stability. "
                ) * 4
                rob_v1 = 72.0 + (i % 5) * 4.0
                rob_oa = 58.0 + (i % 4) * 5.0
                rob_ac = 2.0 + (i % 3)
                fd_pct = 45.0 + (i % 5) * 4.0
                bino_pct = 62.0 + (i % 4) * 3.0
                lrr_pct = 55.0 + (i % 4) * 3.0
                ppl = 34.0 + (i % 5) * 2.5
                curv = 0.8 + (i % 4) * 0.3
                ens = 60.0 + (i % 5) * 3.5
            else:
                prose = (
                    f"Why did smallholder dairy co-operatives in Rift Valley village {i} struggle during 2017? "
                    "Field interviews painted an unexpectedly tangled picture! Some farmers delivered barely four litres; "
                    "others transported sixty litres on battered motorcycles along muddy feeder tracks before sunrise. "
                    "Veterinary officers complained bitterly about delayed county stipends, erratic vaccine cold-chains, "
                    "and bitter wrangles inside local management boards — realities rarely captured in glossy ministerial reports. "
                ) * 4
                rob_v1 = 6.0 + (i % 6) * 2.5
                rob_oa = 8.0 + (i % 5) * 2.0
                rob_ac = 0.5 + (i % 3) * 0.4
                fd_pct = 8.0 + (i % 5) * 2.0
                bino_pct = 12.0 + (i % 5) * 2.5
                lrr_pct = 15.0 + (i % 4) * 2.0
                ppl = 74.0 + (i % 6) * 4.5
                curv = -3.2 + (i % 4) * 0.3
                ens = 11.0 + (i % 5) * 2.5

            pdf_p = work_dir / f"doc_{i:02d}.pdf"
            pdf_p.write_bytes(b"%PDF-1.4\nplaceholder")
            va_p = work_dir / f"va_{i:02d}.txt"
            va_p.write_text(prose, encoding="utf-8")

            sub = AcademicSubmission(
                repository_id=repo.id,
                external_id=f"ch4-sub-{tmp_path.name}-{i}",
                title=f"Kenyan Thesis Empirical Sample {i}",
                discipline_stratum=disciplines[i % len(disciplines)],
                doc_type_normalized=doc_types[i % len(doc_types)],
                author_pseudonym_id=f"AUTH_CH4_{i:06d}",
                repo_year=2015 + (i % 6),
                year_verified=2015 + (i % 6),
                provenance_status="VERIFIED_PRE_CUTOFF",
                submission_url=f"https://erepository.uonbi.ac.ke/handle/11295/ch4_{i}",
            )
            db.add(sub)
            db.flush()

            db.add(
                DateMetadata(
                    submission_id=sub.id,
                    date_role="publication",
                    raw_value=f"{2015 + (i % 6)}-05-01",
                    normalized_iso=f"{2015 + (i % 6)}-05-01",
                    year=2015 + (i % 6),
                    precision="day",
                    source_field="dc.date.issued",
                )
            )

            feats = extract_linguistic_features(prose, use_spacy=False)
            df = DocumentFile(
                submission_id=sub.id,
                repository_id=repo.id,
                original_filename=pdf_p.name,
                download_url=f"https://erepository.uonbi.ac.ke/bitstreams/ch4_{i}/content",
                mime_type="application/pdf",
                detected_format="pdf",
                download_status="completed",
                local_path=str(pdf_p),
                view_a_path=str(va_p),
                word_count=int(feats.get("word_count") or 120),
                file_size_bytes=pdf_p.stat().st_size,
                eligibility_status="INCLUDED",
                stylometric_features=feats,
                feature_schema_version="4.0",
                internal_ai_score_pct=ens,
                internal_ai_band="high_fp_risk" if ens >= 50.0 else "low_human_like",
                internal_ai_scan_json={
                    "scanner_version": "2.0",
                    "scanner_engine": "arh_6model_neural_ensemble_v2",
                    "internal_ai_score_pct": ens,
                    "roberta_ai_pct": rob_v1,
                    "roberta_openai_pct": rob_oa,
                    "roberta_academic_pct": rob_ac,
                    "fast_detectgpt_ai_pct": fd_pct,
                    "fast_detectgpt_curvature": curv,
                    "binoculars_ai_pct": bino_pct,
                    "binoculars_ratio": 0.72 if is_fp else 0.98,
                    "detect_lrr_ai_pct": lrr_pct,
                    "detect_lrr_score": 1.96 if is_fp else 1.68,
                    "neural_perplexity": ppl,
                    "perplexity_burstiness_cv": 0.14 if is_fp else 0.42,
                    "gltr_top10_pct": 74.0 if is_fp else 54.0,
                    "stylometric_ai_pct": 55.0 if is_fp else 18.0,
                },
            )
            db.add(df)
            db.flush()
            doc_ids.append(df.id)

        db.commit()
        repo_id = repo.id
        token = create_access_token(subject=str(user.id), role=user.role)
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        # 1. Execute full Chapter 4 & 5 Empirical Run
        r_run = client.post(
            "/api/analytics/run",
            headers=headers,
            json={
                "target_detector": "internal_ensemble",
                "fp_threshold_pct": 50.0,
                "approach": "approach_b",
                "repository_id": repo_id,
                "random_seed": 42,
            },
        )
        assert r_run.status_code == 200, r_run.text
        run = r_run.json()
        assert run["status"] == "completed"
        assert run["sample_size_n"] == 24
        assert run["fp_events_k"] == 10
        assert run["has_bundle"] is True

        # Verify Objective 1: Wilson CIs, Cochran's Q, Pairwise McNemar-Holm, H01
        o1 = run["objective1"]
        assert o1["cochran_q"]["n_paired_docs"] == 24
        assert o1["cochran_q"]["q_statistic"] is not None
        assert len(o1["mcnemar_pairwise"]) >= 3
        assert o1["hypothesis_h01"]["decision"] == "REJECT H01"

        # Verify Objective 2: Univariate BH-FDR, VIF, Adjusted Regression, H02
        o2 = run["objective2"]
        assert len(o2["univariate_table"]) >= 10
        assert "primary_q_fdr" in o2["univariate_table"][0]
        assert o2["adjusted_regression"]["status"] == "completed"
        assert o2["hypothesis_h02"]["decision"] == "REJECT H02"

        # Verify Objective 3: 4 Grouped CV models, Out-of-Fold SHAP, Controlled Feature Ablation
        o3 = run["objective3"]
        assert o3["status"] == "completed"
        assert len(o3["models"]) == 4
        assert len(o3["shap_global"]) >= 8
        assert len(o3["shap_families"]) >= 4
        assert len(o3["ablation_results"]) >= 6

        # Verify local out-of-fold SHAP synced back onto single-doc AI Score inspector!
        r_det = client.get(f"/api/features/documents/{doc_ids[0]}", headers=headers)
        assert r_det.status_code == 200
        det_scan = r_det.json()["internal_ai_scan"]
        assert det_scan["has_out_of_fold_shap"] is True
        assert len(det_scan["feature_contributions"]) >= 12
        assert any(fc["shap_value"] is not None for fc in det_scan["feature_contributions"])

        # Verify Publication Bundle ZIP download & complete academic contents
        r_lnk = client.post(f"/api/analytics/runs/{run['run_code']}/bundle-link", headers=headers)
        assert r_lnk.status_code == 200
        dl_url = r_lnk.json()["download_url"]
        r_zip = client.get(dl_url)
        assert r_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
            names = set(zf.namelist())
            for expected in (
                "reports/Chapter_4_5_Empirical_Report.md",
                "tables/Table_4_2_Detector_FPR_Wilson_CI.csv",
                "tables/Table_4_2c_Pilot_Concordance_Calibration.csv",
                "tables/Table_4_3_McNemar_Pairwise_Holm.csv",
                "tables/Table_4_5_Univariate_MannWhitney_CliffsDelta_FDR.csv",
                "tables/Table_4_8_ML_GroupedCV_Model_Comparison.csv",
                "tables/Table_4_9_Global_SHAP_Importance.csv",
                "tables/Table_4_10_Controlled_Feature_Ablation.csv",
                "tables/document_local_shap_attributions.csv",
                "tables/detector_evaluations_long.csv",
                "scripts/replicate_ch4_r.R",
                "manifest_checksums.sha256",
            ):
                assert expected in names, f"Missing from bundle: {expected}"
            # Verify 300-DPI PNG charts rendered
            pngs = [n for n in names if n.startswith("figures/") and n.endswith(".png")]
            assert len(pngs) >= 5

        # Verify live Pilot Concordance endpoint
        r_conc = client.get(f"/api/analytics/concordance?repository_id={repo_id}", headers=headers)
        assert r_conc.status_code == 200
        conc_data = r_conc.json()
        assert conc_data["total_human_docs"] == 24
        assert len(conc_data["concordance"]) == 4


def test_commercial_architectural_replications_and_csv_sync():
    from backend.app.services.ai_scanner_service import (
        INTERNAL_AI_CSV_COLUMNS as SCANNER_COLS,
        flatten_internal_ai_columns,
    )
    from backend.app.services.commercial_architectures import (
        COMMERCIAL_REPLICATION_CSV_COLUMNS,
        compute_drillbit_style_replication,
        compute_gptzero_style_replication,
        compute_quillbot_style_replication,
        compute_turnitin_style_replication,
    )
    from backend.app.services.document_feature_service import (
        INTERNAL_AI_CSV_COLUMNS as FEAT_COLS,
    )

    assert SCANNER_COLS == FEAT_COLS
    for col in COMMERCIAL_REPLICATION_CSV_COLUMNS:
        assert col in SCANNER_COLS

    # 1. Turnitin-Style: <300 words => INCONCLUSIVE_UNDER_300W
    short_text = "This short Kenyan thesis excerpt has fewer than three hundred words. " * 6
    t_short = compute_turnitin_style_replication(short_text, score_windows_fn=None, fallback_ai_pct=75.0)
    assert t_short["status"] == "INCONCLUSIVE_UNDER_300W"
    assert t_short["flag"] == 0

    # 2. Turnitin-Style: >=1200 words, only first window (125 exclusive words = ~9.6%) flagged => SUPPRESSED_UNDER_20_ASTERISK
    long_sents = [f"Sentence number {i} discusses Kenyan county public finance management and academic methodology in detail." for i in range(100)]
    long_text = " ".join(long_sents)
    t_sup = compute_turnitin_style_replication(
        long_text,
        score_windows_fn=lambda wins: [0.85 if i == 0 else 0.10 for i in range(len(wins))],
    )
    assert t_sup["windows_evaluated"] >= 4
    assert t_sup["status"] == "SUPPRESSED_UNDER_20_ASTERISK"
    assert t_sup["flag"] == 0

    # 3. Turnitin-Style: >=300 words, all windows >=0.90 => FLAGGED with highlighted sentences
    t_flag = compute_turnitin_style_replication(
        long_text,
        score_windows_fn=lambda wins: [0.92 for _ in wins],
    )
    assert t_flag["status"] == "FLAGGED"
    assert t_flag["flag"] == 1
    assert t_flag["coverage_pct"] >= 80.0
    assert len(t_flag["top_highlighted_sentences"]) >= 1

    # 4. DrillBit-Style 4-Pillar Ensemble
    flat_feats = {
        "ling_burstiness_cv": 0.42,
        "ling_burstiness_index": -0.25,
        "stylo_avg_sentence_length": 22.0,
        "ling_punctuation_entropy": 1.35,
        "ai_ngram_repetition_rate": 0.14,
        "ling_adjacent_sent_lexical_overlap": 0.24,
        "stylo_heylighen_formality_f": 72.0,
        "ling_passive_voice_ratio": 0.28,
        "stylo_mtld": 78.0,
        "stylo_mattr": 0.72,
    }
    lm_res = {
        "fast_detectgpt_ai_pct": 42.0,
        "binoculars_ai_pct": 35.0,
        "detect_lrr_ai_pct": 48.0,
        "neural_perplexity": 52.0,
        "perplexity_burstiness_cv": 0.18,
        "gltr_top10_pct": 66.0,
        "chunk_ppls": [48.0, 51.0, 54.0, 55.0],
        "chunk_fd_pcts": [70.0, 18.0, 10.0],
        "chunk_bino_pcts": [65.0, 15.0, 14.0],
    }
    d_rep = compute_drillbit_style_replication(
        flat_feats, rob_v1_pct=68.0, rob_oa_pct=55.0, lm_res=lm_res, stylo_pct=46.0
    )
    assert 0.0 <= d_rep["ai_pct"] <= 100.0
    assert d_rep["flag"] == (1 if d_rep["ai_pct"] >= 20.0 else 0)
    assert set(d_rep["pillars"].keys()) == {
        "transformer_pct",
        "perplexity_burstiness_pct",
        "stylometric_uniformity_pct",
        "ngram_cohesion_pct",
    }

    # 5. GPTZero-Style 3-Class Replication
    g_rep = compute_gptzero_style_replication(
        flat_feats, rob_v1_pct=68.0, rob_acad_pct=18.0, lm_res=lm_res, turnitin_res=t_flag, stylo_pct=46.0
    )
    assert g_rep["classification"] in {"Human", "Mixed", "AI"}
    assert g_rep["ppl_burstiness_sd"] is not None

    # 6. QuillBot-Style 3-Way Paragraph Split sums to 100%
    q_rep = compute_quillbot_style_replication(
        rob_v1_chunks=[85.0, 72.0, 12.0],
        lm_res=lm_res,
        fallback_pct=52.0,
    )
    assert abs((q_rep["ai_generated_pct"] + q_rep["ai_refined_pct"] + q_rep["human_pct"]) - 100.0) <= 0.25

    # 7. Flatten CSV columns cleanly (including ALL per-detector sub-features & 25 attributions!)
    flat_csv = flatten_internal_ai_columns(
        {
            "internal_ai_score_pct": 52.0,
            "roberta_ai_pct": 68.0,
            "roberta_openai_pct": 55.0,
            "roberta_academic_pct": 18.0,
            "fast_detectgpt_ai_pct": 42.0,
            "fast_detectgpt_curvature": 0.45,
            "binoculars_ai_pct": 35.0,
            "binoculars_ratio": 0.88,
            "observer_perplexity": 48.2,
            "detect_lrr_ai_pct": 48.0,
            "detect_lrr_score": 1.84,
            "neural_perplexity": 52.0,
            "perplexity_burstiness_cv": 0.18,
            "gltr_top10_pct": 66.0,
            "stylometric_ai_pct": 46.0,
            "commercial_replications": {
                "turnitin_style": t_flag,
                "drillbit_style": d_rep,
                "gptzero_style": g_rep,
                "quillbot_style": q_rep,
            },
        }
    )
    assert flat_csv["turnitin_style_flag"] == 1
    assert flat_csv["turnitin_style_why"] != ""
    assert flat_csv["drillbit_style_ai_pct"] == d_rep["ai_pct"]
    assert flat_csv["drillbit_style_pillar_transformer_pct"] != ""
    assert flat_csv["gptzero_style_class"] == g_rep["classification"]
    assert flat_csv["gptzero_style_mean_perplexity"] != ""
    assert flat_csv["quillbot_style_ai_pct"] == q_rep["ai_pct"]
    assert flat_csv["internal_roberta_ai_why"] != ""
    assert flat_csv["internal_fast_detectgpt_why"] != ""
    assert flat_csv["attr_internal_neural_perplexity"] != ""
    assert flat_csv["explain_top_ai_pushing_features"] != "" or flat_csv["explain_top_human_pulling_features"] != ""


def test_pilot_concordance_calibration_metrics():
    from backend.app.services.thesis_analytics_service import compute_pilot_concordance

    rows = []
    for i in range(12):
        true_ti = 5.0 + i * 7.5  # 5.0 .. 87.5
        rep_ti = max(0.0, min(100.0, true_ti + (2.0 if i % 2 == 0 else -1.5)))
        rows.append(
            {
                "is_ai_reference": False,
                "detectors": {
                    "turnitin_style": rep_ti,
                    "turnitin": true_ti,
                    "drillbit_style": rep_ti * 0.9,
                    "drillbit": true_ti * 0.9,
                    "gptzero_style": None,
                    "gptzero": None,
                    "quillbot_style": None,
                    "quillbot": None,
                },
            }
        )
    res = compute_pilot_concordance(rows)
    ti_pair = next(x for x in res if x["replication_key"] == "turnitin_style")
    assert ti_pair["n_paired"] == 12
    assert ti_pair["spearman_rho"] > 0.95
    assert ti_pair["pearson_r"] > 0.98
    assert ti_pair["mae_pp"] <= 2.5
    assert ti_pair["binary_agreement_pct"] >= 90.0
    assert ti_pair["cohens_kappa"] >= 0.70
    assert ti_pair["status"] == "calibrated"

    gz_pair = next(x for x in res if x["replication_key"] == "gptzero_style")
    assert gz_pair["n_paired"] == 0
    assert gz_pair["status"] == "awaiting_pilot_scores"
