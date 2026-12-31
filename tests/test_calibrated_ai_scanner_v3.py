from __future__ import annotations

from backend.app.services.ai_scanner_service import (
    AI_SCANNER_VERSION,
    _calibrate_stylometric_ai_pct,
    flatten_internal_ai_columns,
    scan_text_internal_ai,
)
from backend.app.services.commercial_architectures import (
    _platt_calibrate_general_pct,
    compute_drillbit_style_replication,
    compute_gptzero_style_replication,
    compute_quillbot_style_replication,
    compute_turnitin_style_replication,
)


def test_scanner_v3_eliminates_noise_floor_on_normal_pre2021_human_prose():
    assert AI_SCANNER_VERSION == "3.0"

    # Representative pre-2021 Kenyan thesis feature profile (median values across N=461 live docs)
    human_flat = {
        "ai_predictability_pct": 19.2,
        "ling_burstiness_cv": 0.58,
        "stylo_heylighen_formality_f": 68.0,
        "ling_punctuation_entropy": 1.85,
        "stylo_mtld": 72.0,
        "ai_ngram_repetition_rate": 0.20,
        "ling_adjacent_sent_lexical_overlap": 0.16,
    }
    human_lm = {
        "neural_perplexity": 72.5,
        "perplexity_burstiness_cv": 0.31,
        "chunk_ppls": [58.0, 84.0, 67.0, 91.0],
    }

    # 1. Calibrated stylometric baseline sits under 8% instead of ~21%
    stylo_cal = _calibrate_stylometric_ai_pct(human_flat)
    assert stylo_cal < 8.0

    # 2. Consumer-domain RoBERTa noise (45%) is damped (<10%) by Platt domain-shift calibration
    assert _platt_calibrate_general_pct(45.0) < 10.0
    # Extreme high-confidence LLM probability (99.6%) remains high (>88%)
    assert _platt_calibrate_general_pct(99.6) > 88.0

    # 3. DrillBit-Style, GPTZero-Style & QuillBot-Style all score <8% (Clear Human) on pre-2021 human prose
    #    even when consumer-review fakespot-ai falsely outputs 85%!
    db_res = compute_drillbit_style_replication(
        human_flat,
        rob_v1_pct=85.0,
        rob_acad_pct=0.04,
        desklib_pct=1.4,
        lm_res=human_lm,
        stylo_pct=stylo_cal,
    )
    assert db_res["ai_pct"] < 8.0
    assert db_res["flag"] == 0

    gz_res = compute_gptzero_style_replication(
        human_flat,
        rob_v1_pct=85.0,
        rob_acad_pct=0.04,
        desklib_pct=1.4,
        lm_res=human_lm,
        turnitin_res=None,
        stylo_pct=stylo_cal,
    )
    assert gz_res["ai_pct"] < 8.0
    assert gz_res["classification"] == "Human"
    assert gz_res["flag"] == 0

    qb_res = compute_quillbot_style_replication(
        desklib_chunks=[1.2, 0.8, 2.1, 1.5],
        rob_acad_chunks=[0.02, 0.04, 0.03, 0.02],
        rob_v1_chunks=[88.0, 91.0, 74.0, 80.0],
        lm_res=human_lm,
        fallback_pct=stylo_cal,
    )
    assert qb_res["ai_pct"] == 0.0
    assert qb_res["human_pct"] == 100.0
    assert qb_res["flag"] == 0


def test_scanner_v3_maintains_high_recall_on_genuine_llm_academic_prose():
    ai_flat = {
        "ai_predictability_pct": 46.0,
        "ling_burstiness_cv": 0.30,
        "stylo_heylighen_formality_f": 78.5,
        "ling_punctuation_entropy": 1.18,
        "stylo_mtld": 48.0,
        "ai_ngram_repetition_rate": 0.39,
        "ling_adjacent_sent_lexical_overlap": 0.31,
    }
    ai_lm = {
        "neural_perplexity": 27.5,
        "perplexity_burstiness_cv": 0.09,
        "chunk_ppls": [26.0, 29.0, 27.0, 28.0],
    }

    sample_ai_text = (
        "The rapid proliferation of artificial intelligence technologies across Sub-Saharan Africa "
        "has fundamentally transformed organizational decision-making and service delivery within the financial sector. "
    ) * 18

    turn_res = compute_turnitin_style_replication(
        sample_ai_text,
        score_windows_fn=lambda wins: [0.96 for _ in wins],
        sentence_threshold=0.75,
    )
    assert turn_res["coverage_pct"] >= 95.0
    assert turn_res["operational_flag"] == 1
    assert turn_res["status"] == "FLAGGED"

    db_res = compute_drillbit_style_replication(
        ai_flat,
        rob_v1_pct=98.5,
        rob_acad_pct=99.8,
        desklib_pct=97.2,
        lm_res=ai_lm,
        stylo_pct=62.0,
    )
    assert db_res["ai_pct"] >= 88.0
    assert db_res["flag"] == 1

    gz_res = compute_gptzero_style_replication(
        ai_flat,
        rob_v1_pct=98.5,
        rob_acad_pct=99.8,
        desklib_pct=97.2,
        lm_res=ai_lm,
        turnitin_res=turn_res,
        stylo_pct=62.0,
    )
    assert gz_res["ai_pct"] >= 90.0
    assert gz_res["classification"] == "AI"
    assert gz_res["flag"] == 1

    qb_res = compute_quillbot_style_replication(
        desklib_chunks=[98.0, 96.5, 99.1, 95.2],
        rob_acad_chunks=[99.9, 99.7, 99.8, 99.5],
        rob_v1_chunks=[99.0, 98.0, 99.2, 97.5],
        lm_res=ai_lm,
        fallback_pct=62.0,
    )
    assert qb_res["ai_pct"] == 100.0
    assert qb_res["ai_generated_pct"] == 100.0
    assert qb_res["flag"] == 1


def test_offline_scan_and_csv_flattening_v3():
    prose = (
        "Chapter One: Introduction. Agricultural extension services in Machakos County underwent "
        "administrative decentralization following Kenya's 2010 constitutional devolution. "
        "Why did smallholder maize yields stagnate despite county budget allocations? "
        "During the 2016 long-rains season, forty-two ward officers participated in semi-structured interviews across Yatta, Mwala, and Kangundo sub-counties. "
        "Farmers reported late voucher distribution, erratic rainfall onset, high transport costs on unpaved feeder roads, and limited soil-testing laboratories. "
        "By contrast, cooperative dairy societies near Matungulu recorded steady milk collection growth between 2014 and 2018 (Mutua & Nzioka, 2017; Republic of Kenya, 2016). "
        "Table 1.2 summarizes ward-level staffing ratios, whereas Chapter Two examines institutional economics literature from East Africa. "
        "Some respondents remained optimistic; others questioned whether seasonal credit schemes could survive prolonged drought cycles without crop insurance! "
        "Consequently, the mixed-methods design adopted here combines household survey regressions (n = 318) with archival county treasury expenditure audits."
    )
    res = scan_text_internal_ai(prose, use_neural=False)
    assert res["scanner_version"] == "3.0"
    assert res["internal_ai_score_pct"] < 15.0
    flat_cols = flatten_internal_ai_columns(res)
    assert "internal_ai_score_pct" in flat_cols
    assert "desklib_deberta_ai_pct" in flat_cols
    assert "turnitin_style_coverage_pct" in flat_cols


def test_multi_regime_boilerplate_vs_paraphrased_ai_v3():
    human_feats = {
        "ling_burstiness_cv": 0.58,
        "stylo_heylighen_formality_f": 69.0,
        "ling_punctuation_entropy": 1.85,
        "stylo_mtld": 74.0,
        "ai_ngram_repetition_rate": 0.19,
        "ling_adjacent_sent_lexical_overlap": 0.15,
    }
    human_lm = {"neural_perplexity": 56.0, "perplexity_burstiness_cv": 0.27, "chunk_ppls": [61.0, 48.0, 59.0]}

    # 1. Pre-2021 human thesis with an isolated single-chunk methodology spike on Desklib ([90.6, 0.6, 1.3] -> cal ~9.6%, flagged 33.3%)
    #    while Academic RoBERTa confirms 0.02% across all chapters
    dr_hum = compute_drillbit_style_replication(
        human_feats,
        rob_v1_pct=58.4,
        rob_acad_pct=0.02,
        rob_acad_max_pct=0.04,
        desklib_pct=9.6,
        desklib_flagged_pct=33.33,
        lm_res=human_lm,
        stylo_pct=2.5,
    )
    assert dr_hum["ai_pct"] < 10.0
    assert dr_hum["flag"] == 0

    gz_hum = compute_gptzero_style_replication(
        human_feats,
        rob_v1_pct=58.4,
        rob_acad_pct=0.02,
        rob_acad_max_pct=0.04,
        desklib_pct=9.6,
        desklib_flagged_pct=33.33,
        lm_res=human_lm,
        stylo_pct=2.5,
    )
    assert gz_hum["ai_pct"] < 10.0
    assert gz_hum["classification"] == "Human"

    qb_hum = compute_quillbot_style_replication(
        desklib_chunks=[90.6, 0.6, 1.3],
        rob_acad_chunks=[0.02, 0.02, 0.02, 0.01],
        rob_v1_chunks=[65.0, 52.0, 55.0, 60.0],
        lm_res=human_lm,
        fallback_pct=2.5,
    )
    assert qb_hum["ai_pct"] == 0.0
    assert qb_hum["human_pct"] == 100.0

    # 2. Paraphrased / humanized LLM chapter: Academic RoBERTa misses (0.14%), but Desklib (>=96% across 100% chunks) + RoBERTa-v1 (99.9%) catch it
    para_lm = {"neural_perplexity": 29.0, "perplexity_burstiness_cv": 0.09, "chunk_ppls": [28.0, 30.0]}
    dr_para = compute_drillbit_style_replication(
        human_feats,
        rob_v1_pct=99.9,
        rob_acad_pct=0.14,
        rob_acad_max_pct=0.21,
        desklib_pct=97.7,
        desklib_flagged_pct=100.0,
        lm_res=para_lm,
        stylo_pct=15.0,
    )
    assert dr_para["ai_pct"] >= 65.0
    assert dr_para["flag"] == 1

    qb_para = compute_quillbot_style_replication(
        desklib_chunks=[98.8, 96.6],
        rob_acad_chunks=[0.21, 0.08],
        rob_v1_chunks=[99.9, 99.9],
        lm_res=para_lm,
        fallback_pct=15.0,
    )
    assert qb_para["ai_refined_pct"] == 100.0
    assert qb_para["flag"] == 1
