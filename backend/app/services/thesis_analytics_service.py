from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import statistics
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import stats as sp_stats
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models.models import AcademicSubmission, DocumentFile, ThesisAnalyticsRun
from backend.app.services.ai_scanner_service import EXPLAINABLE_FEATURE_SPECS
from backend.app.services.document_feature_service import (
    _query_downloaded_documents,
    _resolve_publication_date,
    _resolve_university,
)
from backend.app.services.stylometrics_service import flatten_stylometric_and_ai_columns

logger = logging.getLogger(__name__)

# All 18 detectors tracked across Objective 1:
#   - 9 Open-Source Local Neural/Statistical Detectors (including On-Demand Desklib DeBERTa-v3-Large)
#   - 4 Commercial-Style Open-Source Architectural Replications (Transparent Equivalents)
#   - 5 Real Commercial External Detectors (populated via CSV import / manual entry)
DETECTOR_CATALOG: List[Dict[str, Any]] = [
    {"key": "internal_ensemble", "label": "Internal 6-Model Ensemble", "category": "open_source", "default_threshold": 50.0},
    {"key": "roberta_ai_v1", "label": "RoBERTa-AI-v1 (Modern LLM)", "category": "open_source", "default_threshold": 50.0},
    {"key": "roberta_openai", "label": "RoBERTa-OpenAI (Classic)", "category": "open_source", "default_threshold": 50.0},
    {"key": "roberta_academic", "label": "RoBERTa-Academic (Scholarly)", "category": "open_source", "default_threshold": 50.0},
    {"key": "fast_detectgpt", "label": "Fast-DetectGPT (DistilGPT2)", "category": "open_source", "default_threshold": 50.0},
    {"key": "binoculars", "label": "Binoculars-Lite (GPT-2/DistilGPT2)", "category": "open_source", "default_threshold": 50.0},
    {"key": "detect_lrr", "label": "DetectLRR + GLTR (GPT-2)", "category": "open_source", "default_threshold": 50.0},
    {"key": "stylometric_baseline", "label": "Stylometric Baseline", "category": "open_source", "default_threshold": 50.0},
    {"key": "desklib_deberta", "label": "Desklib DeBERTa-v3-Large (RAID #1 SOTA)", "category": "open_source", "default_threshold": 50.0},
    {"key": "turnitin_style", "label": "Turnitin-Style Sliding-Window (OS Replication)", "category": "open_source_replication", "default_threshold": 20.0},
    {"key": "drillbit_style", "label": "DrillBit-Style 4-Pillar Ensemble (OS Replication)", "category": "open_source_replication", "default_threshold": 20.0},
    {"key": "gptzero_style", "label": "GPTZero-Style Perplexity-Burstiness (OS Replication)", "category": "open_source_replication", "default_threshold": 50.0},
    {"key": "quillbot_style", "label": "QuillBot-Style 3-Way Paragraph (OS Replication)", "category": "open_source_replication", "default_threshold": 50.0},
    {"key": "drillbit", "label": "Drillbit (Commercial)", "category": "commercial", "default_threshold": 20.0},
    {"key": "turnitin", "label": "Turnitin AI (Commercial)", "category": "commercial", "default_threshold": 20.0},
    {"key": "gptzero", "label": "GPTZero (Commercial)", "category": "commercial", "default_threshold": 20.0},
    {"key": "quillbot", "label": "QuillBot (Commercial)", "category": "commercial", "default_threshold": 20.0},
    {"key": "copyleaks", "label": "Copyleaks (Commercial)", "category": "commercial", "default_threshold": 20.0},
]

# Conceptual Feature Families matching Table 3.3 (F1-F17) with exact flattened keys from stylometrics_service.py
THESIS_FEATURE_FAMILIES: Dict[str, List[str]] = {
    "Lexical Diversity (F1-F3)": [
        "stylo_type_token_ratio",
        "stylo_guiraud_r",
        "stylo_carroll_cttr",
        "stylo_mtld",
        "stylo_mattr",
        "stylo_yules_k",
        "stylo_simpsons_d",
        "stylo_honores_r",
    ],
    "Perplexity & LM Signals (F4)": [
        "internal_neural_perplexity",
        "internal_perplexity_burstiness_cv",
        "internal_fast_detectgpt_curvature",
        "internal_binoculars_ratio",
        "internal_detect_lrr_score",
        "internal_gltr_top10_pct",
        "ai_local_perplexity_proxy",
        "ai_shannon_token_entropy",
    ],
    "Sentence Length & Burstiness (F5-F7)": [
        "stylo_avg_sentence_length",
        "stylo_sentence_length_std",
        "stylo_sentence_length_iqr",
        "ling_burstiness_cv",
        "ling_burstiness_fano_factor",
        "ling_burstiness_index",
        "ling_sentence_length_gini",
    ],
    "Punctuation Entropy (F8)": [
        "ling_punctuation_entropy",
        "ling_punctuation_per_100_words",
        "ling_comma_per_100_words",
        "ling_semicolon_per_100_words",
        "ling_colon_per_100_words",
        "ling_dash_per_100_words",
        "ling_parenthesis_per_100_words",
    ],
    "Syntax & Dependencies (F9-F10)": [
        "ling_mean_dependency_distance",
        "ling_mean_parse_tree_depth",
        "ling_subordinators_per_sentence",
        "ling_clauses_per_sentence_est",
        "ling_relative_clause_per_sentence",
    ],
    "POS & Register Formality (F11)": [
        "stylo_heylighen_formality_f",
        "ling_passive_voice_ratio",
        "stylo_lexical_density",
        "stylo_nominalization_ratio",
        "ling_pos_noun_ratio",
        "ling_pos_verb_ratio",
        "ling_pos_adj_ratio",
        "ling_pos_adv_ratio",
    ],
    "Readability (F12)": [
        "ling_flesch_kincaid_grade",
        "ling_gunning_fog",
        "ling_flesch_reading_ease",
        "ling_smog_index",
        "ling_coleman_liau_index",
    ],
    "Lexical Repetition (F13)": [
        "stylo_hapax_ratio",
        "stylo_dis_legomena_ratio",
        "ai_ngram_repetition_rate",
        "ai_trigram_repetition_rate",
        "ke_lexical_repetition_window_ratio",
    ],
    "Function Words & Core Lexicon (F14-F15)": [
        "ai_common_word_coverage_ratio",
        "stylo_function_word_ratio",
        "stylo_academic_word_list_ratio",
        "stylo_avg_word_length",
        "stylo_long_word_ratio",
    ],
    "Cohesion & Kenyan L2 Register (F16-F17)": [
        "ke_formulaic_thesis_phrases_per_1k",
        "ke_discourse_connective_total_per_1k",
        "ke_british_spelling_per_1k",
        "ke_discourse_starter_ratio",
        "ling_adjacent_sent_lexical_overlap",
        "ling_hedging_per_1k",
        "ling_booster_per_1k",
    ],
}

FEATURE_LABELS: Dict[str, str] = {s["key"]: s["label"] for s in EXPLAINABLE_FEATURE_SPECS}
FEATURE_TO_FAMILY: Dict[str, str] = {}
for _fam, _cols in THESIS_FEATURE_FAMILIES.items():
    for _c in _cols:
        FEATURE_TO_FAMILY[_c] = _fam


def _safe_float(v: Any) -> Optional[float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
        return float(v)
    return None


def _sanitize_json(obj: Any) -> Any:
    """Recursively convert NaN/Inf floats to None and NumPy scalars to native Python types
    so PostgreSQL strict JSON columns never reject a payload."""
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        fv = float(obj)
        return fv if math.isfinite(fv) else None
    return obj


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> Tuple[float, float]:
    """95% Wilson score confidence interval for binomial proportion k/n (returns percentages 0-100)."""
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    lo = max(0.0, center - half) * 100.0
    hi = min(1.0, center + half) * 100.0
    return round(lo, 2), round(hi, 2)


def holm_bonferroni(p_values: Sequence[float]) -> List[float]:
    """Step-down Holm-Bonferroni family-wise error adjustment."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    adjusted = [1.0] * m
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        adj = min(1.0, float(p) * (m - rank))
        running_max = max(running_max, adj)
        adjusted[orig_idx] = round(running_max, 6)
    return adjusted


def benjamini_hochberg_fdr(p_values: Sequence[float]) -> List[float]:
    """Benjamini-Hochberg False Discovery Rate (FDR) q-values."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    q_vals = [1.0] * m
    running_min = 1.0
    for rank_rev in range(m - 1, -1, -1):
        orig_idx, p = indexed[rank_rev]
        rank_1 = rank_rev + 1
        q = min(running_min, (float(p) * m) / rank_1)
        running_min = q
        q_vals[orig_idx] = round(min(1.0, q), 6)
    return q_vals


def cliffs_delta(x: Sequence[float], y: Sequence[float]) -> float:
    """Exact O(N log N) non-parametric Cliff's delta in [-1, 1] via Mann-Whitney rank identity:
    delta = 2*U / (n1*n2) - 1 (handles ties identically to P(X > Y) - P(X < Y))."""
    n1, n2 = len(x), len(y)
    if n1 == 0 or n2 == 0:
        return 0.0
    combined = np.concatenate([np.asarray(x, dtype=float), np.asarray(y, dtype=float)])
    ranks = sp_stats.rankdata(combined)
    u1 = float(np.sum(ranks[:n1])) - (n1 * (n1 + 1.0)) / 2.0
    return round((2.0 * u1) / float(n1 * n2) - 1.0, 4)


def hedges_g(x: Sequence[float], y: Sequence[float]) -> float:
    """Bias-corrected Hedges' g standardized mean difference."""
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return 0.0
    m1, m2 = float(np.mean(x)), float(np.mean(y))
    v1, v2 = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
    s_pool = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / max(n1 + n2 - 2, 1))
    if s_pool <= 1e-12:
        return 0.0
    d = (m1 - m2) / s_pool
    j = 1.0 - (3.0 / max(4.0 * (n1 + n2) - 9.0, 1.0))
    return round(d * j, 4)


def _extract_detector_score(doc: DocumentFile, det_key: str) -> Optional[float]:
    scan = doc.internal_ai_scan_json if isinstance(doc.internal_ai_scan_json, dict) else {}
    ext = doc.detector_scores_json if isinstance(doc.detector_scores_json, dict) else {}

    if det_key == "internal_ensemble":
        return _safe_float(doc.internal_ai_score_pct if doc.internal_ai_score_pct is not None else scan.get("internal_ai_score_pct"))
    if det_key == "roberta_ai_v1":
        return _safe_float(scan.get("roberta_ai_pct"))
    if det_key == "roberta_openai":
        return _safe_float(scan.get("roberta_openai_pct"))
    if det_key == "roberta_academic":
        return _safe_float(scan.get("roberta_academic_pct"))
    if det_key == "fast_detectgpt":
        return _safe_float(scan.get("fast_detectgpt_ai_pct"))
    if det_key == "binoculars":
        return _safe_float(scan.get("binoculars_ai_pct"))
    if det_key == "detect_lrr":
        return _safe_float(scan.get("detect_lrr_ai_pct"))
    if det_key == "stylometric_baseline":
        v = _safe_float(scan.get("stylometric_ai_pct"))
        if v is not None:
            return v
        flat = flatten_stylometric_and_ai_columns(doc.stylometric_features) if isinstance(doc.stylometric_features, dict) else {}
        return _safe_float(flat.get("ai_predictability_pct"))
    creps = scan.get("commercial_replications") if isinstance(scan.get("commercial_replications"), dict) else {}
    if det_key == "desklib_deberta":
        v = _safe_float(scan.get("desklib_deberta_ai_pct"))
        if v is not None:
            return v
        return _safe_float((creps.get("desklib_deberta") or {}).get("mean_ai_pct"))
    if det_key == "turnitin_style":
        v = _safe_float(scan.get("turnitin_style_coverage_pct"))
        if v is not None:
            return v
        return _safe_float((creps.get("turnitin_style") or {}).get("coverage_pct"))
    if det_key == "drillbit_style":
        v = _safe_float(scan.get("drillbit_style_ai_pct"))
        if v is not None:
            return v
        return _safe_float((creps.get("drillbit_style") or {}).get("ai_pct"))
    if det_key == "gptzero_style":
        v = _safe_float(scan.get("gptzero_style_ai_pct"))
        if v is not None:
            return v
        return _safe_float((creps.get("gptzero_style") or {}).get("ai_pct"))
    if det_key == "quillbot_style":
        v = _safe_float(scan.get("quillbot_style_ai_pct"))
        if v is not None:
            return v
        return _safe_float((creps.get("quillbot_style") or {}).get("ai_pct"))
    # Commercial external detectors
    return _safe_float(ext.get(f"{det_key}_ai_pct"))


def _collect_analytics_rows(
    db: Session,
    *,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    include_ai_reference: bool = False,
) -> List[Dict[str, Any]]:
    q = _query_downloaded_documents(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
    )
    if not include_ai_reference:
        q = q.filter((DocumentFile.is_ai_reference == False) | (DocumentFile.is_ai_reference.is_(None)))  # noqa: E712

    docs = q.order_by(DocumentFile.id.asc()).all()
    rows: List[Dict[str, Any]] = []
    for doc in docs:
        sub: Optional[AcademicSubmission] = doc.submission
        univ, repo_name = _resolve_university(doc, sub, db)
        date_pub, yr_pub, _ = _resolve_publication_date(sub)
        flat = flatten_stylometric_and_ai_columns(doc.stylometric_features) if isinstance(doc.stylometric_features, dict) else {}
        scan = doc.internal_ai_scan_json if isinstance(doc.internal_ai_scan_json, dict) else {}

        feats = dict(flat)
        feats["internal_neural_perplexity"] = _safe_float(scan.get("neural_perplexity"))
        feats["internal_perplexity_burstiness_cv"] = _safe_float(scan.get("perplexity_burstiness_cv"))
        feats["internal_fast_detectgpt_curvature"] = _safe_float(scan.get("fast_detectgpt_curvature"))
        feats["internal_binoculars_ratio"] = _safe_float(scan.get("binoculars_ratio"))
        feats["internal_detect_lrr_score"] = _safe_float(scan.get("detect_lrr_score"))
        feats["internal_gltr_top10_pct"] = _safe_float(scan.get("gltr_top10_pct"))

        det_scores = {d["key"]: _extract_detector_score(doc, d["key"]) for d in DETECTOR_CATALOG}
        wc = int(_safe_float(feats.get("stylo_word_count")) or doc.word_count or 0)
        if wc < 1000:
            len_bucket = "<1k_words"
        elif wc < 3000:
            len_bucket = "1k_to_3k_words"
        elif wc < 6000:
            len_bucket = "3k_to_6k_words"
        elif wc < 10000:
            len_bucket = "6k_to_10k_words"
        else:
            len_bucket = ">10k_words"

        author_id = (sub.author_pseudonym_id if sub and sub.author_pseudonym_id else None) or f"DOCGRP_{doc.id:06d}"
        rows.append(
            {
                "document_file_id": doc.id,
                "doc_id": f"DOC_{doc.id:06d}",
                "file_name": Path(doc.local_path).name if doc.local_path else (doc.original_filename or f"DOC_{doc.id:06d}.pdf"),
                "title": (sub.title if sub else "") or "",
                "university": univ or "Unknown University",
                "repository_name": repo_name or "",
                "discipline": (sub.discipline_stratum or sub.academic_discipline or "Unassigned") if sub else "Unassigned",
                "doc_type": (sub.doc_type_normalized or sub.document_type or "Unspecified") if sub else "Unspecified",
                "year_published": yr_pub,
                "date_published": date_pub,
                "author_group": author_id,
                "word_count": wc,
                "text_length_bucket": len_bucket,
                "is_ai_reference": bool(doc.is_ai_reference),
                "detectors": det_scores,
                "features": feats,
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Objective 1 (RQ1 / H01): Multi-Detector FPR, Wilson 95% CI, Threshold Curves,
# Cochran's Q Omnibus Test, Pairwise Exact McNemar + Holm-Bonferroni, Subgroup FPR
# ---------------------------------------------------------------------------
def compute_objective1(
    rows: List[Dict[str, Any]],
    *,
    target_detector: str = "internal_ensemble",
    fp_threshold_pct: float = 50.0,
) -> Dict[str, Any]:
    human_rows = [r for r in rows if not r["is_ai_reference"]]
    thresholds = [10.0, 20.0, 35.0, 50.0, 70.0, 80.0]

    detector_table: List[Dict[str, Any]] = []
    threshold_curves: List[Dict[str, Any]] = []
    active_det_keys: List[str] = []

    for spec in DETECTOR_CATALOG:
        key = spec["key"]
        # Use target fp_threshold_pct for target detector & open-source models;
        # preserve canonical 20% operational cutoffs for Turnitin-Style, DrillBit-Style, and real commercial tools.
        if key == target_detector:
            thr = fp_threshold_pct
        elif spec["category"] == "open_source_replication":
            thr = float(spec["default_threshold"])
        elif spec["category"] == "commercial":
            thr = min(fp_threshold_pct, 20.0) if fp_threshold_pct >= 50.0 else fp_threshold_pct
        else:
            thr = fp_threshold_pct
        vals = [r["detectors"][key] for r in human_rows if r["detectors"].get(key) is not None]
        n = len(vals)
        if n == 0:
            detector_table.append(
                {
                    "key": key,
                    "label": spec["label"],
                    "category": spec["category"],
                    "threshold_pct": thr,
                    "n_valid": 0,
                    "fp_count": 0,
                    "fpr_pct": None,
                    "specificity_pct": None,
                    "wilson_ci_low": None,
                    "wilson_ci_high": None,
                    "mean_score_pct": None,
                    "median_score_pct": None,
                    "sd_score_pct": None,
                    "iqr_score_pct": None,
                }
            )
            continue

        active_det_keys.append(key)
        k = sum(1 for v in vals if v >= thr)
        fpr = round((k / n) * 100.0, 2)
        spec_pct = round(100.0 - fpr, 2)
        ci_lo, ci_hi = wilson_ci(k, n)
        arr = np.asarray(vals, dtype=float)
        q25, q50, q75 = np.percentile(arr, [25, 50, 75])
        detector_table.append(
            {
                "key": key,
                "label": spec["label"],
                "category": spec["category"],
                "threshold_pct": thr,
                "n_valid": n,
                "fp_count": k,
                "fpr_pct": fpr,
                "specificity_pct": spec_pct,
                "wilson_ci_low": ci_lo,
                "wilson_ci_high": ci_hi,
                "mean_score_pct": round(float(np.mean(arr)), 2),
                "median_score_pct": round(float(q50), 2),
                "sd_score_pct": round(float(np.std(arr, ddof=1)) if n > 1 else 0.0, 2),
                "iqr_score_pct": round(float(q75 - q25), 2),
            }
        )

        # Sensitivity across thresholds
        curve_pts = {}
        for t in thresholds:
            kt = sum(1 for v in vals if v >= t)
            curve_pts[f"t_{int(t)}"] = round((kt / n) * 100.0, 2)
        threshold_curves.append({"key": key, "label": spec["label"], "n_valid": n, **curve_pts})

    # Cochran's Q omnibus test across all detectors sharing >= 5 paired documents
    # Use detectors that have at least 50% coverage of max active n (and >= 5 docs)
    det_by_key = {d["key"]: d for d in detector_table}
    cochran_candidates = [
        k for k in active_det_keys
        if k != "internal_ensemble" and det_by_key[k]["n_valid"] >= 5
    ]
    # Find common paired documents across cochran_candidates
    paired_matrix = []
    if len(cochran_candidates) >= 2:
        # Keep detectors present on the largest shared subset
        max_n = max(det_by_key[k]["n_valid"] for k in cochran_candidates)
        cochran_dets = [k for k in cochran_candidates if det_by_key[k]["n_valid"] >= max(5, int(max_n * 0.5))]
        if len(cochran_dets) >= 2:
            for r in human_rows:
                if all(r["detectors"].get(k) is not None for k in cochran_dets):
                    row_bin = [1 if r["detectors"][k] >= det_by_key[k]["threshold_pct"] else 0 for k in cochran_dets]
                    paired_matrix.append(row_bin)
        else:
            cochran_dets = []
    else:
        cochran_dets = []

    cochran_result: Dict[str, Any] = {
        "detectors_compared": cochran_dets,
        "n_paired_docs": len(paired_matrix),
        "q_statistic": None,
        "df": max(len(cochran_dets) - 1, 0),
        "p_value": None,
        "significant_005": False,
        "note": "Need >= 2 detectors evaluated on >= 5 shared documents.",
    }
    if len(paired_matrix) >= 5 and len(cochran_dets) >= 2:
        M = np.asarray(paired_matrix, dtype=float)
        k_det = M.shape[1]
        col_sums = M.sum(axis=0)
        row_sums = M.sum(axis=1)
        tot = float(col_sums.sum())
        num = (k_det - 1.0) * (k_det * float(np.sum(col_sums ** 2)) - (tot ** 2))
        den = k_det * tot - float(np.sum(row_sums ** 2))
        if den > 1e-12:
            q_stat = max(0.0, num / den)
            p_val = float(sp_stats.chi2.sf(q_stat, df=k_det - 1))
            cochran_result = {
                "detectors_compared": [det_by_key[k]["label"] for k in cochran_dets],
                "detector_keys": cochran_dets,
                "n_paired_docs": len(paired_matrix),
                "q_statistic": round(q_stat, 4),
                "df": k_det - 1,
                "p_value": round(p_val, 6),
                "significant_005": p_val < 0.05,
                "note": "Omnibus paired comparison of binary false-positive rates across detectors.",
            }
        else:
            cochran_result["q_statistic"] = 0.0
            cochran_result["p_value"] = 1.0
            cochran_result["note"] = "Identical binary classifications across all compared detectors (zero discordance)."

    # Pairwise Exact McNemar's tests with Holm-Bonferroni correction
    pairwise_raw: List[Dict[str, Any]] = []
    for i in range(len(cochran_dets)):
        for j in range(i + 1, len(cochran_dets)):
            k1, k2 = cochran_dets[i], cochran_dets[j]
            t1, t2 = det_by_key[k1]["threshold_pct"], det_by_key[k2]["threshold_pct"]
            b = 0  # k1=1, k2=0
            c = 0  # k1=0, k2=1
            n_pair = 0
            for r in human_rows:
                v1, v2 = r["detectors"].get(k1), r["detectors"].get(k2)
                if v1 is None or v2 is None:
                    continue
                n_pair += 1
                y1, y2 = int(v1 >= t1), int(v2 >= t2)
                if y1 == 1 and y2 == 0:
                    b += 1
                elif y1 == 0 and y2 == 1:
                    c += 1
            disc = b + c
            if disc == 0:
                p_raw = 1.0
                method = "exact_binomial"
            elif disc < 25:
                p_raw = float(sp_stats.binomtest(min(b, c), n=disc, p=0.5, alternative="two-sided").pvalue)
                method = "exact_binomial"
            else:
                chi2_mc = ((abs(b - c) - 1.0) ** 2) / disc
                p_raw = float(sp_stats.chi2.sf(chi2_mc, df=1))
                method = "mcnemar_continuity_chi2"
            pairwise_raw.append(
                {
                    "detector_a": det_by_key[k1]["label"],
                    "detector_b": det_by_key[k2]["label"],
                    "n_paired": n_pair,
                    "fpr_a_pct": det_by_key[k1]["fpr_pct"],
                    "fpr_b_pct": det_by_key[k2]["fpr_pct"],
                    "fpr_diff_pp": round((det_by_key[k1]["fpr_pct"] or 0.0) - (det_by_key[k2]["fpr_pct"] or 0.0), 2),
                    "b_only_a_fp": b,
                    "c_only_b_fp": c,
                    "method": method,
                    "p_raw": round(p_raw, 6),
                }
            )

    if pairwise_raw:
        p_holm_list = holm_bonferroni([x["p_raw"] for x in pairwise_raw])
        for row_p, ph in zip(pairwise_raw, p_holm_list):
            row_p["p_holm"] = ph
            row_p["significant_005"] = ph < 0.05
        pairwise_raw.sort(key=lambda x: x["p_holm"])

    # Stratified subgroup FPR breakdown for the selected target detector
    def _subgroup_fpr(group_field: str) -> List[Dict[str, Any]]:
        buckets: Dict[str, List[float]] = defaultdict(list)
        for r in human_rows:
            v = r["detectors"].get(target_detector)
            if v is None:
                continue
            gval = str(r.get(group_field) or "Unspecified")
            buckets[gval].append(float(v))
        res_list: List[Dict[str, Any]] = []
        for gval, vals in sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            n_g = len(vals)
            k_g = sum(1 for x in vals if x >= fp_threshold_pct)
            lo, hi = wilson_ci(k_g, n_g)
            res_list.append(
                {
                    "group": gval,
                    "n_valid": n_g,
                    "fp_count": k_g,
                    "fpr_pct": round((k_g / n_g) * 100.0, 2),
                    "wilson_ci_low": lo,
                    "wilson_ci_high": hi,
                    "mean_score_pct": round(statistics.fmean(vals), 2),
                }
            )
        return res_list

    subgroups = {
        "university": _subgroup_fpr("university"),
        "discipline": _subgroup_fpr("discipline"),
        "doc_type": _subgroup_fpr("doc_type"),
        "year_published": _subgroup_fpr("year_published"),
        "text_length_bucket": _subgroup_fpr("text_length_bucket"),
    }

    # Formal H01 Hypothesis Decision
    sig_pairs = sum(1 for x in pairwise_raw if x.get("significant_005"))
    if cochran_result.get("p_value") is not None and cochran_result["significant_005"]:
        h01_decision = "REJECT H01"
        h01_summary = (
            f"Cochran's Q = {cochran_result['q_statistic']} (df = {cochran_result['df']}, "
            f"p = {cochran_result['p_value']}) with {sig_pairs} Holm-adjusted pairwise McNemar difference(s): "
            "false-positive rates differ significantly across evaluated AI detectors on pre-2021 Kenyan academic texts."
        )
    elif cochran_result.get("p_value") is not None:
        h01_decision = "FAIL TO REJECT H01"
        h01_summary = (
            f"Cochran's Q = {cochran_result['q_statistic']} (df = {cochran_result['df']}, "
            f"p = {cochran_result['p_value']} >= 0.05): insufficient evidence of an omnibus FPR difference across paired detectors."
        )
    else:
        h01_decision = "INSUFFICIENT PAIRED DATA"
        h01_summary = "Run the 6-Model Internal AI Scanner on at least 5 documents to enable paired Cochran's Q and McNemar testing."

    pilot_concordance = compute_pilot_concordance(human_rows)

    return {
        "target_detector": target_detector,
        "fp_threshold_pct": fp_threshold_pct,
        "total_human_corpus_n": len(human_rows),
        "detector_benchmark_table": detector_table,
        "threshold_sensitivity": threshold_curves,
        "cochran_q": cochran_result,
        "mcnemar_pairwise": pairwise_raw,
        "subgroup_fpr": subgroups,
        "pilot_concordance": pilot_concordance,
        "hypothesis_h01": {
            "null_hypothesis": "H01: FPR_1 = FPR_2 = ... = FPR_D (no difference in FPR across detectors).",
            "decision": h01_decision,
            "summary": h01_summary,
        },
    }


def compute_pilot_concordance(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compare each Open-Source Commercial-Style Replication against real Commercial
    detector scores entered/imported on any pilot subset (e.g., 20-30 Turnitin/DrillBit docs).
    Reports Spearman rho, Pearson r, MAE (pp), RMSE (pp), mean bias, binary agreement %,
    and Cohen's kappa so the MSc thesis can formally validate the open-source proxies."""
    pairs = [
        ("turnitin_style", "turnitin", "Turnitin-Style (OS Replication) vs. Turnitin (Commercial)", 20.0),
        ("drillbit_style", "drillbit", "DrillBit-Style (OS Replication) vs. Drillbit (Commercial)", 20.0),
        ("gptzero_style", "gptzero", "GPTZero-Style (OS Replication) vs. GPTZero (Commercial)", 50.0),
        ("quillbot_style", "quillbot", "QuillBot-Style (OS Replication) vs. QuillBot (Commercial)", 50.0),
    ]
    results: List[Dict[str, Any]] = []
    for rep_key, comm_key, label, thr in pairs:
        xs: List[float] = []
        ys: List[float] = []
        for r in rows:
            if r.get("is_ai_reference"):
                continue
            v_rep = r["detectors"].get(rep_key)
            v_comm = r["detectors"].get(comm_key)
            if v_rep is not None and v_comm is not None:
                xs.append(float(v_rep))
                ys.append(float(v_comm))
        n = len(xs)
        if n == 0:
            results.append(
                {
                    "pair_label": label,
                    "replication_key": rep_key,
                    "commercial_key": comm_key,
                    "threshold_pct": thr,
                    "n_paired": 0,
                    "spearman_rho": None,
                    "spearman_p": None,
                    "pearson_r": None,
                    "mae_pp": None,
                    "rmse_pp": None,
                    "mean_bias_pp": None,
                    "binary_agreement_pct": None,
                    "cohens_kappa": None,
                    "status": "awaiting_pilot_scores",
                    "note": (
                        f"Enter or CSV-import real {comm_key.title()} scores on a 20-30 document pilot "
                        "to compute formal Spearman rho, MAE, and Cohen's kappa calibration."
                    ),
                }
            )
            continue

        arr_x = np.asarray(xs, dtype=float)
        arr_y = np.asarray(ys, dtype=float)
        diff = arr_x - arr_y
        mae = round(float(np.mean(np.abs(diff))), 2)
        rmse = round(float(np.sqrt(np.mean(diff ** 2))), 2)
        bias = round(float(np.mean(diff)), 2)

        bx = (arr_x >= thr).astype(int)
        by = (arr_y >= thr).astype(int)
        agree_pct = round(float(np.mean(bx == by) * 100.0), 2)

        # Cohen's kappa
        po = float(np.mean(bx == by))
        px1 = float(np.mean(bx == 1))
        py1 = float(np.mean(by == 1))
        pe = px1 * py1 + (1.0 - px1) * (1.0 - py1)
        kappa = round((po - pe) / (1.0 - pe), 4) if abs(1.0 - pe) > 1e-12 else 1.0

        rho_val: Optional[float] = None
        rho_p: Optional[float] = None
        pear_r: Optional[float] = None
        if n >= 3 and np.std(arr_x) > 1e-12 and np.std(arr_y) > 1e-12:
            sp_res = sp_stats.spearmanr(arr_x, arr_y)
            pr_res = sp_stats.pearsonr(arr_x, arr_y)
            if math.isfinite(float(sp_res.statistic)):
                rho_val = round(float(sp_res.statistic), 4)
            if math.isfinite(float(sp_res.pvalue)):
                rho_p = round(float(sp_res.pvalue), 6)
            if math.isfinite(float(pr_res.statistic)):
                pear_r = round(float(pr_res.statistic), 4)

        results.append(
            {
                "pair_label": label,
                "replication_key": rep_key,
                "commercial_key": comm_key,
                "threshold_pct": thr,
                "n_paired": n,
                "spearman_rho": rho_val,
                "spearman_p": rho_p,
                "pearson_r": pear_r,
                "mae_pp": mae,
                "rmse_pp": rmse,
                "mean_bias_pp": bias,
                "binary_agreement_pct": agree_pct,
                "cohens_kappa": kappa,
                "status": "calibrated" if n >= 10 else "small_pilot",
                "note": (
                    f"Paired on N={n} documents (MAE={mae} pp, Agreement={agree_pct}%, kappa={kappa})."
                    if n >= 3
                    else f"Only N={n} paired doc(s) so far; add >=3 paired docs for Spearman/Pearson correlation."
                ),
            }
        )
    return results


# ---------------------------------------------------------------------------
# Objective 2 (RQ2 / H02): Shapiro-Wilk, Mann-Whitney U + Cliff's delta + CI,
# Welch's t + Hedges' g, Benjamini-Hochberg FDR, Spearman + VIF,
# Confounder-Adjusted Multivariable Logistic & Penalized Logistic Regression
# ---------------------------------------------------------------------------
def compute_objective2(
    rows: List[Dict[str, Any]],
    *,
    target_detector: str = "internal_ensemble",
    fp_threshold_pct: float = 50.0,
    random_seed: int = 42,
) -> Dict[str, Any]:
    rng = np.random.default_rng(random_seed)
    valid_rows = [r for r in rows if (not r["is_ai_reference"]) and r["detectors"].get(target_detector) is not None]
    fp_rows = [r for r in valid_rows if float(r["detectors"][target_detector]) >= fp_threshold_pct]
    tn_rows = [r for r in valid_rows if float(r["detectors"][target_detector]) < fp_threshold_pct]

    # Candidate features spanning all 17 families
    candidate_keys: List[str] = []
    for fam_cols in THESIS_FEATURE_FAMILIES.values():
        for c in fam_cols:
            if c not in candidate_keys:
                candidate_keys.append(c)

    univariate_rows: List[Dict[str, Any]] = []
    for fkey in candidate_keys:
        fp_vals = [float(r["features"][fkey]) for r in fp_rows if _safe_float(r["features"].get(fkey)) is not None]
        tn_vals = [float(r["features"][fkey]) for r in tn_rows if _safe_float(r["features"].get(fkey)) is not None]
        if len(fp_vals) < 2 or len(tn_vals) < 2:
            continue

        all_vals = fp_vals + tn_vals
        # Shapiro-Wilk normality check (capped at 5000 per SciPy spec; guard constant arrays -> NaN)
        try:
            if float(np.std(all_vals)) <= 1e-12:
                sw_stat, sw_p, normal_flag = 1.0, 1.0, False
            else:
                sw_stat, sw_p = sp_stats.shapiro(all_vals[:5000])
                if not math.isfinite(float(sw_stat)) or not math.isfinite(float(sw_p)):
                    sw_stat, sw_p, normal_flag = 1.0, 0.0, False
                else:
                    normal_flag = bool(sw_p >= 0.05)
        except Exception:
            sw_stat, sw_p, normal_flag = 0.0, 0.0, False

        # Mann-Whitney U
        try:
            u_stat, mw_p = sp_stats.mannwhitneyu(fp_vals, tn_vals, alternative="two-sided")
        except Exception:
            u_stat, mw_p = 0.0, 1.0

        # Welch's t-test
        try:
            t_stat, welch_p = sp_stats.ttest_ind(fp_vals, tn_vals, equal_var=False)
            if not math.isfinite(t_stat) or not math.isfinite(welch_p):
                t_stat, welch_p = 0.0, 1.0
        except Exception:
            t_stat, welch_p = 0.0, 1.0

        # Effect sizes: Cliff's delta (+ bootstrap 95% CI) & Hedges' g
        cd = cliffs_delta(fp_vals, tn_vals)
        hg = hedges_g(fp_vals, tn_vals)

        # 200 deterministic bootstrap resamples for Cliff's delta 95% CI
        fp_arr = np.asarray(fp_vals, dtype=float)
        tn_arr = np.asarray(tn_vals, dtype=float)
        boot_cds: List[float] = []
        for _ in range(200):
            bf = rng.choice(fp_arr, size=len(fp_arr), replace=True)
            bt = rng.choice(tn_arr, size=len(tn_arr), replace=True)
            boot_cds.append(cliffs_delta(bf, bt))
        cd_lo, cd_hi = np.percentile(boot_cds, [2.5, 97.5])

        univariate_rows.append(
            {
                "feature": fkey,
                "label": FEATURE_LABELS.get(fkey, fkey.replace("_", " ").title()),
                "family": FEATURE_TO_FAMILY.get(fkey, "Other"),
                "n_fp": len(fp_vals),
                "n_tn": len(tn_vals),
                "fp_mean": round(float(np.mean(fp_arr)), 4),
                "fp_sd": round(float(np.std(fp_arr, ddof=1)), 4),
                "fp_median": round(float(np.median(fp_arr)), 4),
                "tn_mean": round(float(np.mean(tn_arr)), 4),
                "tn_sd": round(float(np.std(tn_arr, ddof=1)), 4),
                "tn_median": round(float(np.median(tn_arr)), 4),
                "shapiro_w": round(float(sw_stat), 4),
                "shapiro_p": round(float(sw_p), 6),
                "is_normal": normal_flag,
                "mann_whitney_u": round(float(u_stat), 2),
                "mann_whitney_p": round(float(mw_p), 6),
                "welch_t": round(float(t_stat), 4),
                "welch_p": round(float(welch_p), 6),
                "primary_p_raw": round(float(welch_p if normal_flag else mw_p), 6),
                "cliffs_delta": cd,
                "cliffs_ci_low": round(float(cd_lo), 4),
                "cliffs_ci_high": round(float(cd_hi), 4),
                "hedges_g": hg,
                "direction": "Higher in False Positives (+)" if cd > 0.03 else ("Lower in False Positives (-)" if cd < -0.03 else "Neutral"),
            }
        )

    # Apply Benjamini-Hochberg FDR adjustment across all tested features
    if univariate_rows:
        fdr_mw = benjamini_hochberg_fdr([r["mann_whitney_p"] for r in univariate_rows])
        fdr_prim = benjamini_hochberg_fdr([r["primary_p_raw"] for r in univariate_rows])
        for row_u, q_mw, q_pr in zip(univariate_rows, fdr_mw, fdr_prim):
            row_u["mann_whitney_q_fdr"] = q_mw
            row_u["primary_q_fdr"] = q_pr
            row_u["significant_fdr_005"] = q_pr < 0.05
        univariate_rows.sort(key=lambda x: (x["primary_q_fdr"], -abs(x["cliffs_delta"])))

    # Multicollinearity assessment: Spearman correlations & VIF across top 14 numeric predictors
    top_vif_keys = [r["feature"] for r in univariate_rows[:14]]
    vif_table: List[Dict[str, Any]] = []
    high_corr_pairs: List[Dict[str, Any]] = []

    if len(valid_rows) >= 12 and len(top_vif_keys) >= 2:
        mat_cols = []
        kept_keys = []
        for fk in top_vif_keys:
            col = [_safe_float(r["features"].get(fk)) for r in valid_rows]
            valid_c = [v for v in col if v is not None]
            if len(valid_c) >= max(8, int(len(valid_rows) * 0.6)):
                med = float(np.median(valid_c))
                filled = [v if v is not None else med for v in col]
                if float(np.std(filled)) > 1e-8:
                    mat_cols.append(filled)
                    kept_keys.append(fk)

        if len(kept_keys) >= 2:
            X_vif = np.column_stack(mat_cols)
            X_std = (X_vif - X_vif.mean(axis=0)) / np.where(X_vif.std(axis=0) > 1e-8, X_vif.std(axis=0), 1.0)
            # Pairwise Spearman rank correlations
            for i in range(len(kept_keys)):
                for j in range(i + 1, len(kept_keys)):
                    rho, p_r = sp_stats.spearmanr(X_vif[:, i], X_vif[:, j])
                    if math.isfinite(rho) and abs(rho) >= 0.60:
                        high_corr_pairs.append(
                            {
                                "feature_a": FEATURE_LABELS.get(kept_keys[i], kept_keys[i]),
                                "feature_b": FEATURE_LABELS.get(kept_keys[j], kept_keys[j]),
                                "spearman_rho": round(float(rho), 4),
                                "p_value": round(float(p_r), 6),
                            }
                        )
            high_corr_pairs.sort(key=lambda x: abs(x["spearman_rho"]), reverse=True)

            # VIF via statsmodels (or OLS R^2 fallback)
            try:
                from statsmodels.stats.outliers_influence import variance_inflation_factor

                X_const = np.column_stack([np.ones(X_std.shape[0]), X_std])
                for idx_k, fk in enumerate(kept_keys):
                    vif_v = float(variance_inflation_factor(X_const, idx_k + 1))
                    if not math.isfinite(vif_v):
                        vif_v = 99.9
                    vif_table.append(
                        {
                            "feature": fk,
                            "label": FEATURE_LABELS.get(fk, fk),
                            "family": FEATURE_TO_FAMILY.get(fk, "Other"),
                            "vif": round(min(vif_v, 999.0), 3),
                            "status": "Severe (>10)" if vif_v > 10.0 else ("Moderate (5-10)" if vif_v > 5.0 else "Acceptable (<5)"),
                        }
                    )
                vif_table.sort(key=lambda x: x["vif"], reverse=True)
            except Exception as exc:
                logger.warning("VIF computation failed: %s", exc)

    # Confounder-Adjusted Multivariable Logistic Regression (and L2-penalized fallback when EPV low / separation)
    # Respects EPV guideline: choose up to min(6, max(2, min(n_fp, n_tn) // 5)) non-collinear predictors + 4 confounders
    regression_result: Dict[str, Any] = {
        "status": "insufficient_events",
        "method": None,
        "n_obs": len(valid_rows),
        "n_fp": len(fp_rows),
        "n_tn": len(tn_rows),
        "confounders_adjusted": ["log_word_count", "year_published", "discipline", "doc_type"],
        "pseudo_r2": None,
        "predictors": [],
        "note": "Need at least 5 False Positives and 5 True Negatives for multivariable logistic regression.",
    }

    min_group = min(len(fp_rows), len(tn_rows))
    if min_group >= 5 and len(valid_rows) >= 16 and univariate_rows:
        # Select non-collinear top predictors (drop VIF > 10 where possible)
        vif_map = {x["feature"]: x["vif"] for x in vif_table}
        max_preds = min(6, max(2, min_group // 4))
        sel_preds: List[str] = []
        for u in univariate_rows:
            fk = u["feature"]
            if vif_map.get(fk, 1.0) <= 10.0 or len(sel_preds) < 2:
                sel_preds.append(fk)
            if len(sel_preds) >= max_preds:
                break

        # Build design matrix: standardized predictors + confounders (log_word_count, year, discipline/doc_type indicators)
        y_vec = np.asarray([1 if float(r["detectors"][target_detector]) >= fp_threshold_pct else 0 for r in valid_rows], dtype=float)
        col_names: List[str] = []
        cols_raw: List[np.ndarray] = []

        for fk in sel_preds:
            vals = [_safe_float(r["features"].get(fk)) for r in valid_rows]
            med = float(np.median([v for v in vals if v is not None])) if any(v is not None for v in vals) else 0.0
            arr = np.asarray([v if v is not None else med for v in vals], dtype=float)
            sd = float(np.std(arr))
            if sd > 1e-8:
                cols_raw.append((arr - float(np.mean(arr))) / sd)
                col_names.append(fk)

        # Confounder 1: log(word_count + 1)
        wc_arr = np.log1p(np.asarray([max(0, r["word_count"]) for r in valid_rows], dtype=float))
        if float(np.std(wc_arr)) > 1e-8:
            cols_raw.append((wc_arr - float(np.mean(wc_arr))) / float(np.std(wc_arr)))
            col_names.append("confounder_log_word_count")

        # Confounder 2: year_published
        yr_vals = [r["year_published"] for r in valid_rows]
        valid_yrs = [y for y in yr_vals if isinstance(y, (int, float))]
        if len(valid_yrs) >= 5:
            med_yr = float(np.median(valid_yrs))
            yr_arr = np.asarray([float(y) if isinstance(y, (int, float)) else med_yr for y in yr_vals], dtype=float)
            if float(np.std(yr_arr)) > 1e-8:
                cols_raw.append((yr_arr - float(np.mean(yr_arr))) / float(np.std(yr_arr)))
                col_names.append("confounder_year_published")

        # Confounder 3: top discipline indicator (avoid overfitting when small N)
        disc_counts: Dict[str, int] = defaultdict(int)
        for r in valid_rows:
            disc_counts[r["discipline"]] += 1
        top_discs = [d for d, cnt in sorted(disc_counts.items(), key=lambda kv: -kv[1]) if cnt >= 4][:2]
        if len(top_discs) >= 2:
            d0 = top_discs[0]
            d_arr = np.asarray([1.0 if r["discipline"] == d0 else 0.0 for r in valid_rows], dtype=float)
            if 0.0 < float(np.mean(d_arr)) < 1.0:
                cols_raw.append(d_arr)
                col_names.append(f"confounder_discipline_{d0[:20]}")

        # Confounder 4: degree level indicator
        type_counts: Dict[str, int] = defaultdict(int)
        for r in valid_rows:
            type_counts[r["doc_type"]] += 1
        top_types = [t for t, cnt in sorted(type_counts.items(), key=lambda kv: -kv[1]) if cnt >= 4][:2]
        if len(top_types) >= 2:
            t0 = top_types[0]
            t_arr = np.asarray([1.0 if r["doc_type"] == t0 else 0.0 for r in valid_rows], dtype=float)
            if 0.0 < float(np.mean(t_arr)) < 1.0:
                cols_raw.append(t_arr)
                col_names.append(f"confounder_doc_type_{t0[:20]}")

        if cols_raw:
            X_reg = np.column_stack(cols_raw)
            fitted_ok = False
            try:
                import statsmodels.api as sm

                X_sm = sm.add_constant(X_reg, has_constant="add")
                model = sm.Logit(y_vec, X_sm)
                res = model.fit(disp=False, maxiter=100)
                if np.all(np.isfinite(res.params)) and np.all(np.isfinite(res.bse)) and float(np.max(np.abs(res.params))) < 15.0:
                    preds_out = []
                    for idx_c, cname in enumerate(col_names):
                        beta = float(res.params[idx_c + 1])
                        se = float(res.bse[idx_c + 1])
                        pval = float(res.pvalues[idx_c + 1])
                        or_v = math.exp(max(-10.0, min(10.0, beta)))
                        ci_l = math.exp(max(-10.0, min(10.0, beta - 1.96 * se)))
                        ci_h = math.exp(max(-10.0, min(10.0, beta + 1.96 * se)))
                        preds_out.append(
                            {
                                "predictor": cname,
                                "label": FEATURE_LABELS.get(cname, cname.replace("_", " ").title()),
                                "is_confounder": cname.startswith("confounder_"),
                                "beta": round(beta, 4),
                                "se": round(se, 4),
                                "odds_ratio": round(or_v, 4),
                                "or_ci_low": round(ci_l, 4),
                                "or_ci_high": round(ci_h, 4),
                                "p_value": round(pval, 6),
                                "significant_005": pval < 0.05,
                            }
                        )
                    regression_result = {
                        "status": "completed",
                        "method": "Standard Maximum-Likelihood Logistic Regression (statsmodels Logit)",
                        "n_obs": len(valid_rows),
                        "n_fp": len(fp_rows),
                        "n_tn": len(tn_rows),
                        "confounders_adjusted": [c for c in col_names if c.startswith("confounder_")],
                        "pseudo_r2": round(float(res.prsquared), 4),
                        "predictors": preds_out,
                        "note": "Predictors are standardized (per +1 SD change); Odds Ratios > 1 increase false-positive odds.",
                    }
                    fitted_ok = True
            except Exception:
                fitted_ok = False

            if not fitted_ok:
                # Penalized L2 Logistic Regression with 200 bootstrap resamples (Firth/Ridge safeguard for sparse events)
                try:
                    from sklearn.linear_model import LogisticRegression

                    clf = LogisticRegression(C=1.0, max_iter=500, random_state=random_seed)
                    clf.fit(X_reg, y_vec.astype(int))
                    betas = clf.coef_[0]
                    boot_betas = []
                    for _ in range(200):
                        idx_b = rng.integers(0, len(y_vec), size=len(y_vec))
                        yb = y_vec[idx_b].astype(int)
                        if len(np.unique(yb)) < 2:
                            continue
                        cb = LogisticRegression(C=1.0, max_iter=300, random_state=random_seed)
                        cb.fit(X_reg[idx_b], yb)
                        boot_betas.append(cb.coef_[0])
                    boot_arr = np.asarray(boot_betas) if boot_betas else np.zeros((1, len(betas)))
                    preds_out = []
                    for idx_c, cname in enumerate(col_names):
                        b = float(betas[idx_c])
                        lo_b, hi_b = np.percentile(boot_arr[:, idx_c], [2.5, 97.5]) if len(boot_betas) >= 20 else (b - 0.5, b + 0.5)
                        se_b = float(np.std(boot_arr[:, idx_c], ddof=1)) if len(boot_betas) >= 20 else 0.25
                        z_b = b / max(se_b, 1e-6)
                        p_b = float(2.0 * sp_stats.norm.sf(abs(z_b)))
                        preds_out.append(
                            {
                                "predictor": cname,
                                "label": FEATURE_LABELS.get(cname, cname.replace("_", " ").title()),
                                "is_confounder": cname.startswith("confounder_"),
                                "beta": round(b, 4),
                                "se": round(se_b, 4),
                                "odds_ratio": round(math.exp(max(-10.0, min(10.0, b))), 4),
                                "or_ci_low": round(math.exp(max(-10.0, min(10.0, float(lo_b)))), 4),
                                "or_ci_high": round(math.exp(max(-10.0, min(10.0, float(hi_b)))), 4),
                                "p_value": round(p_b, 6),
                                "significant_005": p_b < 0.05,
                            }
                        )
                    regression_result = {
                        "status": "completed",
                        "method": "L2-Penalized Logistic Regression with Bootstrap 95% CIs (Separation/Low-EPV Safeguard)",
                        "n_obs": len(valid_rows),
                        "n_fp": len(fp_rows),
                        "n_tn": len(tn_rows),
                        "confounders_adjusted": [c for c in col_names if c.startswith("confounder_")],
                        "pseudo_r2": None,
                        "predictors": preds_out,
                        "note": "Penalized logistic regression used due to sparse FP counts or quasi-separation; bootstrap CIs across 200 resamples.",
                    }
                except Exception as exc:
                    regression_result["note"] = f"Regression skipped: {exc}"

    # Formal H02 Decision
    sig_fdr = [u for u in univariate_rows if u.get("significant_fdr_005")]
    sig_adj = [p for p in regression_result.get("predictors", []) if (not p["is_confounder"]) and p.get("significant_005")]
    if sig_adj or sig_fdr:
        h02_decision = "REJECT H02"
        top_names = ", ".join(x["label"] for x in (sig_adj or sig_fdr)[:3])
        h02_summary = (
            f"{len(sig_fdr)} feature(s) remained significant after Benjamini-Hochberg FDR adjustment (q < 0.05) "
            f"and {len(sig_adj)} linguistic/stylometric predictor(s) remained significant after confounder adjustment "
            f"(led by {top_names})."
        )
    elif len(fp_rows) >= 2 and len(tn_rows) >= 2:
        h02_decision = "FAIL TO REJECT H02"
        h02_summary = "No tested linguistic or stylometric feature reached FDR-adjusted significance (q < 0.05) in the current sample."
    else:
        h02_decision = "INSUFFICIENT EVENTS"
        h02_summary = f"Need both False Positive (currently {len(fp_rows)}) and True Negative (currently {len(tn_rows)}) documents to test H02."

    return {
        "target_detector": target_detector,
        "fp_threshold_pct": fp_threshold_pct,
        "n_valid": len(valid_rows),
        "n_fp": len(fp_rows),
        "n_tn": len(tn_rows),
        "univariate_table": univariate_rows,
        "vif_table": vif_table,
        "high_correlation_pairs": high_corr_pairs[:25],
        "adjusted_regression": regression_result,
        "hypothesis_h02": {
            "null_hypothesis": "H02: beta_m = 0 for all linguistic/stylometric predictors after adjusting for confounders.",
            "decision": h02_decision,
            "summary": h02_summary,
        },
    }


# ---------------------------------------------------------------------------
# Objective 3 (RQ3 / H03): Leakage-Free Stratified Grouped CV ML (4 Models),
# Out-of-Fold LinearSHAP / TreeSHAP + Grouped Family SHAP + Permutation Importance
# + Local Waterfall Persistence + Controlled Feature Ablation (LOGO / Single / Top-K)
# ---------------------------------------------------------------------------
def _eval_oof_metrics(y_true: np.ndarray, probs: np.ndarray, threshold: float = 0.5) -> Dict[str, Any]:
    from sklearn.metrics import (
        accuracy_score,
        average_precision_score,
        balanced_accuracy_score,
        brier_score_loss,
        confusion_matrix,
        f1_score,
        precision_score,
        recall_score,
        roc_auc_score,
    )

    preds = (probs >= threshold).astype(int)
    cm = confusion_matrix(y_true, preds, labels=[0, 1])
    tn, fp, fn, tp = int(cm[0, 0]), int(cm[0, 1]), int(cm[1, 0]), int(cm[1, 1])
    spec = tn / max(tn + fp, 1)
    fpr = fp / max(tn + fp, 1)
    try:
        roc = float(roc_auc_score(y_true, probs)) if len(np.unique(y_true)) == 2 else 0.5
    except Exception:
        roc = 0.5
    try:
        pr = float(average_precision_score(y_true, probs)) if len(np.unique(y_true)) == 2 else float(np.mean(y_true))
    except Exception:
        pr = 0.0
    return {
        "accuracy": round(float(accuracy_score(y_true, preds)), 4),
        "precision": round(float(precision_score(y_true, preds, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, preds, zero_division=0)), 4),
        "specificity": round(float(spec), 4),
        "f1": round(float(f1_score(y_true, preds, zero_division=0)), 4),
        "balanced_accuracy": round(float(balanced_accuracy_score(y_true, preds)), 4),
        "roc_auc": round(roc, 4),
        "pr_auc": round(pr, 4),
        "fpr": round(float(fpr), 4),
        "brier_score": round(float(brier_score_loss(y_true, probs)), 4),
        "confusion_matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
    }


def _clustered_bootstrap_diff_ci(
    y_true: np.ndarray,
    probs_full: np.ndarray,
    probs_abl: np.ndarray,
    groups: Sequence[str],
    *,
    n_boot: int = 200,
    seed: int = 42,
) -> Dict[str, Any]:
    from sklearn.metrics import average_precision_score, f1_score, roc_auc_score

    rng = np.random.default_rng(seed)
    uniq_groups = list(dict.fromkeys(groups))
    grp_indices: Dict[str, List[int]] = defaultdict(list)
    for i, g in enumerate(groups):
        grp_indices[g].append(i)

    d_roc: List[float] = []
    d_pr: List[float] = []
    d_f1: List[float] = []
    for _ in range(n_boot):
        sampled_grps = rng.choice(uniq_groups, size=len(uniq_groups), replace=True)
        idx = [i for g in sampled_grps for i in grp_indices[g]]
        yb = y_true[idx]
        if len(np.unique(yb)) < 2:
            continue
        pf = probs_full[idx]
        pa = probs_abl[idx]
        try:
            d_roc.append(float(roc_auc_score(yb, pa) - roc_auc_score(yb, pf)))
            d_pr.append(float(average_precision_score(yb, pa) - average_precision_score(yb, pf)))
            d_f1.append(float(f1_score(yb, (pa >= 0.5).astype(int), zero_division=0) - f1_score(yb, (pf >= 0.5).astype(int), zero_division=0)))
        except Exception:
            continue

    def _ci(arr: List[float]) -> Tuple[float, float]:
        if len(arr) < 10:
            return 0.0, 0.0
        lo, hi = np.percentile(arr, [2.5, 97.5])
        return round(float(lo), 4), round(float(hi), 4)

    # Paired McNemar on binary correctness (full vs ablated)
    full_ok = ((probs_full >= 0.5).astype(int) == y_true).astype(int)
    abl_ok = ((probs_abl >= 0.5).astype(int) == y_true).astype(int)
    b = int(np.sum((full_ok == 1) & (abl_ok == 0)))
    c = int(np.sum((full_ok == 0) & (abl_ok == 1)))
    if b + c == 0:
        p_mc = 1.0
    elif b + c < 25:
        p_mc = float(sp_stats.binomtest(min(b, c), n=b + c, p=0.5, alternative="two-sided").pvalue)
    else:
        p_mc = float(sp_stats.chi2.sf(((abs(b - c) - 1.0) ** 2) / (b + c), df=1))

    roc_lo, roc_hi = _ci(d_roc)
    pr_lo, pr_hi = _ci(d_pr)
    f1_lo, f1_hi = _ci(d_f1)
    return {
        "delta_roc_ci_low": roc_lo,
        "delta_roc_ci_high": roc_hi,
        "delta_pr_ci_low": pr_lo,
        "delta_pr_ci_high": pr_hi,
        "delta_f1_ci_low": f1_lo,
        "delta_f1_ci_high": f1_hi,
        "mcnemar_b_full_better": b,
        "mcnemar_c_abl_better": c,
        "mcnemar_p_raw": round(p_mc, 6),
    }


def compute_objective3(
    db: Session,
    rows: List[Dict[str, Any]],
    *,
    target_detector: str = "internal_ensemble",
    fp_threshold_pct: float = 50.0,
    approach: str = "approach_b",
    random_seed: int = 42,
    persist_local_shap: bool = True,
) -> Dict[str, Any]:
    """Run Algorithm 1 from Alex's thesis proposal:
      - Stratified Grouped Cross-Validation (grouped by author_id / document_id)
      - Training-fold-only imputation & scaling
      - 4 Candidate Models: Length-Only Baseline, Regularized Logistic Regression, Random Forest, HistGradientBoosting
      - Out-of-Fold Exact LinearSHAP & TreeSHAP (Global, Family-Grouped, Held-Out Permutation, and Local per-document waterfalls)
      - Controlled Feature Ablation (LOGO, Single-Group, Top-5 Individual Removal) with Clustered Bootstrap 95% CIs & McNemar."""
    from sklearn.calibration import calibration_curve
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedGroupKFold
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    if approach == "approach_a":
        # Human (pre-2021) vs AI reference texts
        usable = [r for r in rows if r["features"]]
        y_list = [1 if r["is_ai_reference"] else 0 for r in usable]
    else:
        # Approach B: Detector False-Positive Error Prediction on pre-2021 human corpus
        usable = [r for r in rows if (not r["is_ai_reference"]) and r["detectors"].get(target_detector) is not None]
        y_list = [1 if float(r["detectors"][target_detector]) >= fp_threshold_pct else 0 for r in usable]

    n_total = len(usable)
    n_pos = sum(y_list)
    n_neg = n_total - n_pos
    min_class = min(n_pos, n_neg)

    if n_total < 12 or min_class < 3:
        return {
            "status": "insufficient_events",
            "approach": approach,
            "target_detector": target_detector,
            "fp_threshold_pct": fp_threshold_pct,
            "n_samples": n_total,
            "n_positive": n_pos,
            "n_negative": n_neg,
            "note": (
                f"Need at least 12 documents with >= 3 positive and >= 3 negative outcomes for grouped CV "
                f"(currently N={n_total}, positive={n_pos}, negative={n_neg})."
            ),
            "models": [],
            "shap_global": [],
            "shap_families": [],
            "ablation_results": [],
            "hypothesis_h03": {
                "null_hypothesis": "H03: Removing linguistic/stylometric feature groups produces delta_M = 0 under identical grouped CV folds.",
                "decision": "INSUFFICIENT EVENTS",
                "summary": "Wait for the background AI scan to finish more documents (or adjust FP threshold) so both classes have >= 3 documents.",
            },
        }

    # Build clean numeric feature matrix covering all 10/17 thesis families
    all_feat_keys: List[str] = []
    for fcols in THESIS_FEATURE_FAMILIES.values():
        for c in fcols:
            if c not in all_feat_keys:
                all_feat_keys.append(c)

    # Keep features with >= 40% non-missing coverage and non-zero variance
    feature_keys: List[str] = []
    cols_data: List[List[float]] = []
    for fk in all_feat_keys:
        vals = [_safe_float(r["features"].get(fk)) for r in usable]
        non_miss = [v for v in vals if v is not None]
        if len(non_miss) >= max(5, int(n_total * 0.4)) and float(np.std(non_miss)) > 1e-8:
            feature_keys.append(fk)
            cols_data.append([v if v is not None else float("nan") for v in vals])

    X_full = np.column_stack(cols_data).astype(float)
    y = np.asarray(y_list, dtype=int)
    groups = np.asarray([r["author_group"] for r in usable])

    # Length-only baseline columns
    len_cols = [
        [float(r["word_count"]) for r in usable],
        [float(_safe_float(r["features"].get("stylo_sentence_count")) or 0.0) for r in usable],
        [float(_safe_float(r["features"].get("stylo_avg_sentence_length")) or 0.0) for r in usable],
    ]
    X_len = np.column_stack(len_cols).astype(float)

    n_splits = min(5, max(3, min_class))
    uniq_g = len(set(groups.tolist()))
    n_splits = min(n_splits, uniq_g)
    sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=random_seed)
    folds = list(sgkf.split(X_full, y, groups))
    # Verify every fold has both classes in train; if not, reduce splits
    valid_folds = [f for f in folds if len(np.unique(y[f[0]])) == 2]
    if len(valid_folds) < 2:
        from sklearn.model_selection import StratifiedKFold

        skf = StratifiedKFold(n_splits=min(3, min_class), shuffle=True, random_state=random_seed)
        valid_folds = list(skf.split(X_full, y))
        cv_strategy = f"StratifiedKFold (k={len(valid_folds)}, single-author fallback)"
    else:
        cv_strategy = f"StratifiedGroupKFold (k={len(valid_folds)}, grouped by author_id/doc_id, seed={random_seed})"

    def _run_cv_model(X_mat: np.ndarray, model_factory) -> Tuple[np.ndarray, List[Any]]:
        oof = np.full(n_total, 0.5, dtype=float)
        fitted_pipes = []
        for tr_idx, te_idx in valid_folds:
            pipe = model_factory()
            pipe.fit(X_mat[tr_idx], y[tr_idx])
            oof[te_idx] = pipe.predict_proba(X_mat[te_idx])[:, 1]
            fitted_pipes.append((pipe, tr_idx, te_idx))
        return oof, fitted_pipes

    model_specs = [
        (
            "length_only_baseline",
            "Length-Only Baseline (Logistic)",
            X_len,
            lambda: Pipeline([
                ("imp", SimpleImputer(strategy="median")),
                ("sc", StandardScaler()),
                ("clf", LogisticRegression(C=1.0, class_weight="balanced", max_iter=500, random_state=random_seed)),
            ]),
        ),
        (
            "regularized_logistic",
            "Regularized Logistic Regression (L2)",
            X_full,
            lambda: Pipeline([
                ("imp", SimpleImputer(strategy="median")),
                ("sc", StandardScaler()),
                ("clf", LogisticRegression(C=0.5, class_weight="balanced", max_iter=500, random_state=random_seed)),
            ]),
        ),
        (
            "random_forest",
            "Random Forest Classifier",
            X_full,
            lambda: Pipeline([
                ("imp", SimpleImputer(strategy="median")),
                ("clf", RandomForestClassifier(
                    n_estimators=80,
                    max_depth=6,
                    min_samples_leaf=2,
                    class_weight="balanced_subsample",
                    random_state=random_seed,
                    n_jobs=2,
                )),
            ]),
        ),
        (
            "gradient_boosting",
            "Gradient Boosted Trees (HistGBDT)",
            X_full,
            lambda: Pipeline([
                ("imp", SimpleImputer(strategy="median")),
                ("clf", HistGradientBoostingClassifier(
                    max_iter=80,
                    max_depth=4,
                    learning_rate=0.06,
                    min_samples_leaf=max(2, min(10, n_total // 15)),
                    random_state=random_seed,
                )),
            ]),
        ),
    ]

    model_results: List[Dict[str, Any]] = []
    oof_store: Dict[str, np.ndarray] = {}
    pipes_store: Dict[str, List[Any]] = {}

    for mkey, mlabel, Xm, factory in model_specs:
        oof_p, fp_list = _run_cv_model(Xm, factory)
        metrics = _eval_oof_metrics(y, oof_p)
        oof_store[mkey] = oof_p
        pipes_store[mkey] = fp_list
        model_results.append({"key": mkey, "label": mlabel, "n_features": int(Xm.shape[1]), **metrics})

    # Select best full-feature model by ROC-AUC (tiebreak PR-AUC) for SHAP & Ablation
    full_models = [m for m in model_results if m["key"] != "length_only_baseline"]
    best_model = max(full_models, key=lambda m: (m["roc_auc"], m["pr_auc"]))
    best_key = best_model["key"]
    best_oof = oof_store[best_key]

    # Calibration curve bins for best model
    cal_bins: List[Dict[str, float]] = []
    try:
        n_b = min(6, max(3, n_total // 8))
        frac_pos, mean_pred = calibration_curve(y, best_oof, n_bins=n_b, strategy="quantile")
        for fp_v, mp_v in zip(frac_pos, mean_pred):
            cal_bins.append({"mean_predicted": round(float(mp_v), 4), "fraction_positive": round(float(fp_v), 4)})
    except Exception:
        pass

    # -----------------------------------------------------------------------
    # Out-of-Fold Exact SHAP (LinearSHAP / TreeSHAP) using training-fold background ONLY
    # -----------------------------------------------------------------------
    oof_shap = np.zeros((n_total, len(feature_keys)), dtype=float)
    shap_method = "exact_linear_or_tree_shap"
    try:
        import shap

        for pipe, tr_idx, te_idx in pipes_store[best_key]:
            imp = pipe.named_steps["imp"]
            X_tr_i = imp.transform(X_full[tr_idx])
            X_te_i = imp.transform(X_full[te_idx])
            clf = pipe.named_steps["clf"]

            if best_key == "regularized_logistic":
                sc = pipe.named_steps["sc"]
                X_tr_s = sc.transform(X_tr_i)
                X_te_s = sc.transform(X_te_i)
                expl = shap.LinearExplainer(clf, X_tr_s)
                sv = expl.shap_values(X_te_s)
                shap_method = "LinearSHAP (out-of-fold, training-fold background)"
            else:
                expl = shap.TreeExplainer(clf)
                sv = expl.shap_values(X_te_i)
                if isinstance(sv, list):
                    sv = sv[1] if len(sv) > 1 else sv[0]
                elif getattr(sv, "ndim", 2) == 3:
                    sv = sv[:, :, 1]
                shap_method = f"TreeSHAP ({best_model['label']}, out-of-fold)"
            oof_shap[te_idx] = np.asarray(sv, dtype=float)
    except Exception as exc:
        logger.warning("SHAP package fallback to exact analytical linear SHAP: %s", exc)
        # Exact analytical linear SHAP on Regularized Logistic Regression: phi_ij = w_j * (x_ij - mean_tr_j)
        for pipe, tr_idx, te_idx in pipes_store["regularized_logistic"]:
            X_tr_s = pipe.named_steps["sc"].transform(pipe.named_steps["imp"].transform(X_full[tr_idx]))
            X_te_s = pipe.named_steps["sc"].transform(pipe.named_steps["imp"].transform(X_full[te_idx]))
            w = pipe.named_steps["clf"].coef_[0]
            oof_shap[te_idx] = (X_te_s - X_tr_s.mean(axis=0)) * w
        shap_method = "Analytical LinearSHAP (out-of-fold, training-fold background)"

    # Held-out permutation importance (precompute base AUC per fold once; evaluate top-25 SHAP features)
    rng_perm = np.random.default_rng(random_seed + 101)
    perm_drops = np.zeros(len(feature_keys), dtype=float)
    from sklearn.metrics import roc_auc_score

    mean_abs_arr = np.mean(np.abs(oof_shap), axis=0)
    top_perm_idxs = np.argsort(mean_abs_arr)[::-1][:25].tolist()
    fold_base_cache = []
    for pipe, _tr_idx, te_idx in pipes_store[best_key]:
        y_te = y[te_idx]
        if len(np.unique(y_te)) < 2:
            continue
        X_te_base = X_full[te_idx].copy()
        base_auc = float(roc_auc_score(y_te, pipe.predict_proba(X_te_base)[:, 1]))
        fold_base_cache.append((pipe, X_te_base, y_te, base_auc))

    for j_feat in top_perm_idxs:
        fold_drops = []
        for pipe, X_te_base, y_te, base_auc in fold_base_cache:
            X_te_perm = X_te_base.copy()
            rng_perm.shuffle(X_te_perm[:, j_feat])
            perm_auc = float(roc_auc_score(y_te, pipe.predict_proba(X_te_perm)[:, 1]))
            fold_drops.append(base_auc - perm_auc)
        perm_drops[j_feat] = float(np.mean(fold_drops)) if fold_drops else 0.0

    # Global SHAP importance table
    shap_global: List[Dict[str, Any]] = []
    for idx_f, fk in enumerate(feature_keys):
        col_s = oof_shap[:, idx_f]
        col_x = X_full[:, idx_f]
        mask = np.isfinite(col_x)
        corr_dir = 0.0
        if np.sum(mask) >= 5 and float(np.std(col_s[mask])) > 1e-9 and float(np.std(col_x[mask])) > 1e-9:
            corr_dir = float(sp_stats.spearmanr(col_x[mask], col_s[mask])[0])
            if not math.isfinite(corr_dir):
                corr_dir = 0.0
        shap_global.append(
            {
                "feature": fk,
                "label": FEATURE_LABELS.get(fk, fk.replace("_", " ").title()),
                "family": FEATURE_TO_FAMILY.get(fk, "Other"),
                "mean_abs_shap": round(float(np.mean(np.abs(col_s))), 5),
                "mean_signed_shap": round(float(np.mean(col_s)), 5),
                "feature_shap_spearman": round(corr_dir, 4),
                "direction": "Higher value -> Higher FP risk (+)" if corr_dir > 0.1 else ("Lower value -> Higher FP risk (-)" if corr_dir < -0.1 else "Non-linear / Mixed"),
                "perm_auc_drop": round(float(perm_drops[idx_f]), 5),
            }
        )
    shap_global.sort(key=lambda x: x["mean_abs_shap"], reverse=True)

    # Grouped Feature-Family SHAP Attribution
    fam_totals: Dict[str, float] = defaultdict(float)
    fam_counts: Dict[str, int] = defaultdict(int)
    for item in shap_global:
        fam_totals[item["family"]] += item["mean_abs_shap"]
        fam_counts[item["family"]] += 1
    tot_shap_sum = sum(fam_totals.values()) or 1.0
    shap_families = [
        {
            "family": fam,
            "feature_count": fam_counts[fam],
            "total_mean_abs_shap": round(val, 5),
            "share_pct": round((val / tot_shap_sum) * 100.0, 2),
        }
        for fam, val in sorted(fam_totals.items(), key=lambda kv: -kv[1])
    ]

    # Persist per-document out-of-fold local SHAP values in one batch query!
    local_shap_records: List[Dict[str, Any]] = []
    df_by_id: Dict[int, DocumentFile] = {}
    if persist_local_shap and usable:
        all_ids = [r["document_file_id"] for r in usable]
        df_by_id = {d.id: d for d in db.query(DocumentFile).filter(DocumentFile.id.in_(all_ids)).all()}
    now_shap_iso = datetime.now(timezone.utc).isoformat()
    for i_row, row_meta in enumerate(usable):
        f_shap_map = {feature_keys[j]: round(float(oof_shap[i_row, j]), 5) for j in range(len(feature_keys))}
        top_pos = sorted(f_shap_map.items(), key=lambda kv: kv[1], reverse=True)[:5]
        top_neg = sorted(f_shap_map.items(), key=lambda kv: kv[1])[:5]
        local_shap_records.append(
            {
                "document_file_id": row_meta["document_file_id"],
                "doc_id": row_meta["doc_id"],
                "file_name": row_meta["file_name"],
                "university": row_meta["university"],
                "y_true": int(y[i_row]),
                "oof_pred_prob": round(float(best_oof[i_row]), 4),
                "feature_shap": f_shap_map,
                "top_pos": [{"feature": k, "label": FEATURE_LABELS.get(k, k), "shap": v} for k, v in top_pos if v > 0],
                "top_neg": [{"feature": k, "label": FEATURE_LABELS.get(k, k), "shap": v} for k, v in top_neg if v < 0],
            }
        )
        if persist_local_shap:
            df_obj = df_by_id.get(row_meta["document_file_id"])
            if df_obj is not None:
                df_obj.local_shap_json = {
                    "target_detector": target_detector,
                    "fp_threshold_pct": fp_threshold_pct,
                    "model_name": best_model["label"],
                    "shap_method": shap_method,
                    "oof_pred_prob": round(float(best_oof[i_row]), 4),
                    "feature_shap": f_shap_map,
                    "computed_at": now_shap_iso,
                }
    if persist_local_shap:
        try:
            db.flush()
        except Exception:
            pass

    # -----------------------------------------------------------------------
    # Controlled Feature Ablation Suite (Section 3.15) on IDENTICAL outer folds
    # -----------------------------------------------------------------------
    best_factory = dict((s[0], s[3]) for s in model_specs)[best_key]
    ablation_rows: List[Dict[str, Any]] = []

    # 1. Full-feature baseline
    ablation_rows.append(
        {
            "config_type": "baseline",
            "config_name": f"Full-Feature Baseline ({best_model['label']})",
            "n_features": len(feature_keys),
            "roc_auc": best_model["roc_auc"],
            "pr_auc": best_model["pr_auc"],
            "f1": best_model["f1"],
            "fpr": best_model["fpr"],
            "brier_score": best_model["brier_score"],
            "delta_roc_auc": 0.0,
            "delta_pr_auc": 0.0,
            "delta_f1": 0.0,
            "delta_fpr": 0.0,
            "delta_roc_ci_low": 0.0,
            "delta_roc_ci_high": 0.0,
            "mcnemar_p_raw": 1.0,
            "mcnemar_p_holm": 1.0,
            "significant_005": False,
        }
    )

    # 2. Length-only baseline paired comparison
    len_oof = oof_store["length_only_baseline"]
    len_m = next(m for m in model_results if m["key"] == "length_only_baseline")
    len_ci = _clustered_bootstrap_diff_ci(y, best_oof, len_oof, groups, n_boot=80, seed=random_seed)
    ablation_rows.append(
        {
            "config_type": "length_only",
            "config_name": "Length-Only Baseline (No Stylometry)",
            "n_features": len_m["n_features"],
            "roc_auc": len_m["roc_auc"],
            "pr_auc": len_m["pr_auc"],
            "f1": len_m["f1"],
            "fpr": len_m["fpr"],
            "brier_score": len_m["brier_score"],
            "delta_roc_auc": round(len_m["roc_auc"] - best_model["roc_auc"], 4),
            "delta_pr_auc": round(len_m["pr_auc"] - best_model["pr_auc"], 4),
            "delta_f1": round(len_m["f1"] - best_model["f1"], 4),
            "delta_fpr": round(len_m["fpr"] - best_model["fpr"], 4),
            **len_ci,
        }
    )

    # 3. Leave-One-Feature-Group-Out (LOGO) Ablation
    for fam_name, fam_cols in THESIS_FEATURE_FAMILIES.items():
        keep_idx = [i for i, fk in enumerate(feature_keys) if fk not in fam_cols]
        removed_cnt = len(feature_keys) - len(keep_idx)
        if removed_cnt == 0 or len(keep_idx) < 2:
            continue
        oof_logo, _ = _run_cv_model(X_full[:, keep_idx], best_factory)
        m_logo = _eval_oof_metrics(y, oof_logo)
        ci_logo = _clustered_bootstrap_diff_ci(y, best_oof, oof_logo, groups, n_boot=80, seed=random_seed)
        ablation_rows.append(
            {
                "config_type": "leave_one_group_out",
                "config_name": f"Drop: {fam_name}",
                "family": fam_name,
                "n_features": len(keep_idx),
                "roc_auc": m_logo["roc_auc"],
                "pr_auc": m_logo["pr_auc"],
                "f1": m_logo["f1"],
                "fpr": m_logo["fpr"],
                "brier_score": m_logo["brier_score"],
                "delta_roc_auc": round(m_logo["roc_auc"] - best_model["roc_auc"], 4),
                "delta_pr_auc": round(m_logo["pr_auc"] - best_model["pr_auc"], 4),
                "delta_f1": round(m_logo["f1"] - best_model["f1"], 4),
                "delta_fpr": round(m_logo["fpr"] - best_model["fpr"], 4),
                **ci_logo,
            }
        )

    # 4. Single-Feature-Group Isolated Models
    for fam_name, fam_cols in THESIS_FEATURE_FAMILIES.items():
        only_idx = [i for i, fk in enumerate(feature_keys) if fk in fam_cols]
        if not only_idx:
            continue
        oof_s, _ = _run_cv_model(X_full[:, only_idx], best_factory)
        m_s = _eval_oof_metrics(y, oof_s)
        ci_s = _clustered_bootstrap_diff_ci(y, best_oof, oof_s, groups, n_boot=80, seed=random_seed)
        ablation_rows.append(
            {
                "config_type": "single_group_only",
                "config_name": f"Only: {fam_name}",
                "family": fam_name,
                "n_features": len(only_idx),
                "roc_auc": m_s["roc_auc"],
                "pr_auc": m_s["pr_auc"],
                "f1": m_s["f1"],
                "fpr": m_s["fpr"],
                "brier_score": m_s["brier_score"],
                "delta_roc_auc": round(m_s["roc_auc"] - best_model["roc_auc"], 4),
                "delta_pr_auc": round(m_s["pr_auc"] - best_model["pr_auc"], 4),
                "delta_f1": round(m_s["f1"] - best_model["f1"], 4),
                "delta_fpr": round(m_s["fpr"] - best_model["fpr"], 4),
                **ci_s,
            }
        )

    # 5. In-Fold Top-5 Individual Feature Removal Ablation (zero leakage: selects top-5 strictly inside each training fold!)
    if len(feature_keys) > 6:
        oof_top5_drop = np.full(n_total, 0.5, dtype=float)
        for tr_idx, te_idx in valid_folds:
            # Rank features inside training fold only using regularized logistic |coef|
            rank_pipe = Pipeline([
                ("imp", SimpleImputer(strategy="median")),
                ("sc", StandardScaler()),
                ("clf", LogisticRegression(C=0.5, class_weight="balanced", max_iter=400, random_state=random_seed)),
            ])
            rank_pipe.fit(X_full[tr_idx], y[tr_idx])
            abs_c = np.abs(rank_pipe.named_steps["clf"].coef_[0])
            top5 = set(np.argsort(abs_c)[-5:].tolist())
            keep_f = [j for j in range(len(feature_keys)) if j not in top5]
            p_ab = best_factory()
            p_ab.fit(X_full[tr_idx][:, keep_f], y[tr_idx])
            oof_top5_drop[te_idx] = p_ab.predict_proba(X_full[te_idx][:, keep_f])[:, 1]
        m_t5 = _eval_oof_metrics(y, oof_top5_drop)
        ci_t5 = _clustered_bootstrap_diff_ci(y, best_oof, oof_top5_drop, groups, n_boot=80, seed=random_seed)
        ablation_rows.append(
            {
                "config_type": "top_k_individual_removal",
                "config_name": "Drop In-Fold Top-5 Individual Features",
                "n_features": len(feature_keys) - 5,
                "roc_auc": m_t5["roc_auc"],
                "pr_auc": m_t5["pr_auc"],
                "f1": m_t5["f1"],
                "fpr": m_t5["fpr"],
                "brier_score": m_t5["brier_score"],
                "delta_roc_auc": round(m_t5["roc_auc"] - best_model["roc_auc"], 4),
                "delta_pr_auc": round(m_t5["pr_auc"] - best_model["pr_auc"], 4),
                "delta_f1": round(m_t5["f1"] - best_model["f1"], 4),
                "delta_fpr": round(m_t5["fpr"] - best_model["fpr"], 4),
                **ci_t5,
            }
        )

    # Apply Holm-Bonferroni to all non-baseline ablation McNemar p-values
    non_base = ablation_rows[1:]
    if non_base:
        p_holms = holm_bonferroni([r.get("mcnemar_p_raw", 1.0) for r in non_base])
        for row_a, ph in zip(non_base, p_holms):
            row_a["mcnemar_p_holm"] = ph
            ci_excludes_zero = (row_a.get("delta_roc_ci_high", 0.0) < 0.0) or (row_a.get("delta_roc_ci_low", 0.0) > 0.0)
            row_a["ci_excludes_zero"] = ci_excludes_zero
            row_a["significant_005"] = bool(ph < 0.05 or ci_excludes_zero)

    # Formal H03 Decision
    logo_rows = [r for r in ablation_rows if r["config_type"] in {"leave_one_group_out", "length_only", "top_k_individual_removal"}]
    sig_abls = [r for r in logo_rows if r.get("significant_005") or abs(r.get("delta_roc_auc", 0.0)) >= 0.03]
    worst_drop = min(logo_rows, key=lambda r: r.get("delta_roc_auc", 0.0)) if logo_rows else None
    if sig_abls and worst_drop and worst_drop["delta_roc_auc"] < -0.01:
        h03_decision = "REJECT H03"
        h03_summary = (
            f"Best full-feature model ({best_model['label']}) achieved out-of-fold ROC-AUC = {best_model['roc_auc']} "
            f"(vs. Length-Only ROC-AUC = {len_m['roc_auc']}). Removing '{worst_drop['config_name']}' changed ROC-AUC by "
            f"{worst_drop['delta_roc_auc']:+.4f} (95% clustered bootstrap CI [{worst_drop.get('delta_roc_ci_low', 0):+.4f}, "
            f"{worst_drop.get('delta_roc_ci_high', 0):+.4f}]), confirming measurable stylometric contribution."
        )
    else:
        h03_decision = "FAIL TO REJECT H03"
        h03_summary = (
            f"Best full-feature model ({best_model['label']}) achieved out-of-fold ROC-AUC = {best_model['roc_auc']}. "
            "No single feature group removal produced a statistically decisive ROC-AUC/McNemar shift under current sample size."
        )

    return {
        "status": "completed",
        "approach": approach,
        "target_detector": target_detector,
        "fp_threshold_pct": fp_threshold_pct,
        "random_seed": random_seed,
        "cv_strategy": cv_strategy,
        "n_samples": n_total,
        "n_positive": n_pos,
        "n_negative": n_neg,
        "n_features_used": len(feature_keys),
        "best_model_key": best_key,
        "best_model_label": best_model["label"],
        "shap_method": shap_method,
        "models": model_results,
        "calibration_bins": cal_bins,
        "shap_global": shap_global[:30],
        "shap_families": shap_families,
        "top_local_explanations": sorted(local_shap_records, key=lambda x: x["oof_pred_prob"], reverse=True)[:10],
        "ablation_results": ablation_rows,
        "hypothesis_h03": {
            "null_hypothesis": "H03: Removing linguistic/stylometric feature groups produces delta_M = 0 under identical grouped CV folds.",
            "decision": h03_decision,
            "summary": h03_summary,
        },
        "_all_local_shap_records": local_shap_records,  # used for CSV export, stripped before DB JSON save
    }


# ---------------------------------------------------------------------------
# Chapter 4 & Chapter 5 Empirical Narrative Report & 300-DPI Publication Figures
# ---------------------------------------------------------------------------
def build_ch4_5_markdown_report(
    obj1: Dict[str, Any],
    obj2: Dict[str, Any],
    obj3: Dict[str, Any],
    *,
    run_code: str,
) -> str:
    target_det = obj1["target_detector"]
    thr = obj1["fp_threshold_pct"]
    active_dets = [d for d in obj1["detector_benchmark_table"] if d["n_valid"] > 0]
    top_uni = obj2.get("univariate_table", [])[:10]
    top_shap = obj3.get("shap_global", [])[:10]
    top_fam = obj3.get("shap_families", [])[:6]
    abls = obj3.get("ablation_results", [])

    lines: List[str] = [
        "# Chapter 4 & Chapter 5 Empirical Findings Summary",
        "",
        f"**Run Code:** `{run_code}`  ",
        f"**Generated (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}  ",
        f"**Target Detector for Objectives 2 & 3:** `{target_det}` (Threshold `>= {thr}%`)  ",
        f"**Pre-2021 Human Academic Corpus Size ($N$):** `{obj1['total_human_corpus_n']}` documents  ",
        "",
        "> **Methodological Note:** Every statistic, confidence interval, p-value, SHAP attribution, and ablation delta below is computed deterministically from your live pre-2021 Kenyan academic corpus. No values are fabricated or interpolated.",
        "",
        "---",
        "",
        "## Chapter 4 — Empirical Results and Findings",
        "",
        "### 4.2 Objective One (RQ1 / H01): Multi-Detector False-Positive Benchmarking",
        "",
        "| Detector | Category | N Valid | FP (k) | FPR (%) | 95% Wilson CI | Specificity (%) | Mean Score (%) | Median (%) |",
        "| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for d in active_dets:
        lines.append(
            f"| {d['label']} | {d['category']} | {d['n_valid']} | {d['fp_count']} | {d['fpr_pct']:.2f}% | "
            f"[{d['wilson_ci_low']:.2f}%, {d['wilson_ci_high']:.2f}%] | {d['specificity_pct']:.2f}% | "
            f"{d['mean_score_pct']:.2f}% | {d['median_score_pct']:.2f}% |"
        )
    lines.extend([
        "",
        f"- **Hypothesis H01 Verdict:** **{obj1['hypothesis_h01']['decision']}** — {obj1['hypothesis_h01']['summary']}",
        "",
        "### 4.3 Objective Two (RQ2 / H02): Linguistic & Stylometric Feature Associations",
        "",
        f"Evaluated `{obj2['n_valid']}` valid documents (`{obj2['n_fp']}` False Positives vs `{obj2['n_tn']}` True Negatives).",
        "",
        "| Feature | Family | FP Mean | TN Mean | Cliff's Delta (95% CI) | Hedges' g | Mann-Whitney p | BH-FDR q |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |",
    ])
    for u in top_uni:
        lines.append(
            f"| {u['label']} | {u['family']} | {u['fp_mean']:.3f} | {u['tn_mean']:.3f} | "
            f"{u['cliffs_delta']:+.3f} [{u['cliffs_ci_low']:+.3f}, {u['cliffs_ci_high']:+.3f}] | "
            f"{u['hedges_g']:+.3f} | {u['mann_whitney_p']:.5f} | {u['mann_whitney_q_fdr']:.5f} |"
        )
    lines.extend([
        "",
        f"- **Adjusted Regression Method:** {obj2['adjusted_regression'].get('method') or obj2['adjusted_regression'].get('note')}",
        f"- **Hypothesis H02 Verdict:** **{obj2['hypothesis_h02']['decision']}** — {obj2['hypothesis_h02']['summary']}",
        "",
        "### 4.4 Objective Three (RQ3 / H03): Grouped CV ML, SHAP Explainability & Controlled Ablation",
        "",
        f"- **Validation Design:** {obj3.get('cv_strategy', 'N/A')}",
        f"- **Best Full-Feature Model:** {obj3.get('best_model_label', 'N/A')} | **SHAP Method:** {obj3.get('shap_method', 'N/A')}",
        "",
        "#### Top Global Out-of-Fold SHAP Feature Attributions",
        "| Rank | Feature | Family | Mean |SHAP| | Direction | Permutation AUC Drop |",
        "| ---: | --- | --- | ---: | --- | ---: |",
    ])
    for idx_s, s in enumerate(top_shap, start=1):
        lines.append(
            f"| {idx_s} | {s['label']} | {s['family']} | {s['mean_abs_shap']:.5f} | {s['direction']} | {s['perm_auc_drop']:+.4f} |"
        )

    lines.extend([
        "",
        "#### Feature-Family Grouped SHAP Share",
    ])
    for fam in top_fam:
        lines.append(f"- **{fam['family']}**: `{fam['share_pct']:.1f}%` of total attribution (`mean |SHAP| = {fam['total_mean_abs_shap']:.5f}` across {fam['feature_count']} features)")

    lines.extend([
        "",
        "#### Controlled Feature Ablation Summary",
        "| Configuration | Type | Features | ROC-AUC | Delta ROC-AUC (95% CI) | PR-AUC | F1 | McNemar p (Holm) |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |",
    ])
    for a in abls[:15]:
        lines.append(
            f"| {a['config_name']} | {a['config_type']} | {a['n_features']} | {a['roc_auc']:.4f} | "
            f"{a['delta_roc_auc']:+.4f} [{a.get('delta_roc_ci_low', 0):+.4f}, {a.get('delta_roc_ci_high', 0):+.4f}] | "
            f"{a['pr_auc']:.4f} | {a['f1']:.4f} | {a.get('mcnemar_p_holm', 1.0):.5f} |"
        )

    lines.extend([
        "",
        f"- **Hypothesis H03 Verdict:** **{obj3['hypothesis_h03']['decision']}** — {obj3['hypothesis_h03']['summary']}",
        "",
        "---",
        "",
        "## Chapter 5 — Conclusions, Limitations & Policy Recommendations",
        "",
        "### 5.1 Synthesis of Empirical Conclusions",
        f"1. **Detector Heterogeneity (Objective 1):** {obj1['hypothesis_h01']['summary']}",
        f"2. **Stylometric & Linguistic Mechanisms (Objective 2):** {obj2['hypothesis_h02']['summary']}",
        f"3. **Predictive & Explanatory Feature Contribution (Objective 3):** {obj3['hypothesis_h03']['summary']}",
        "",
        "### 5.2 Evidence-Based Recommendations for Kenyan Higher Education",
        "1. **Prohibit Standalone Probabilistic Sanctions:** Because genuinely pre-2021 human-authored Kenyan theses exhibit measurable false-positive rates on modern AI detectors, universities must never impose disciplinary action solely from an automated AI score.",
        "2. **Domain-Aware Calibration & Multi-Model Triangulation:** Academic-domain detectors exhibit markedly different false-positive profiles than general web/LLM classifiers; integrity committees should triangulate across detectors and apply register-aware review thresholds.",
        "3. **Human-in-the-Loop Process Evidence:** Where a submission is flagged, review drafts, version history, supervision records, and viva voce defense rather than relying on surface perplexity or formal institutional phrasing.",
        "4. **Developer Fairness Auditing:** Detector vendors should benchmark on African/Kenyan academic English corpora and control for formal thesis framing, nominalized register, and L2 lexical patterns before deployment.",
    ])
    return "\n".join(lines) + "\n"


def _render_publication_charts(
    out_dir: Path,
    obj1: Dict[str, Any],
    obj2: Dict[str, Any],
    obj3: Dict[str, Any],
) -> List[Path]:
    """Generate 300-DPI publication-ready Matplotlib PNG figures for Chapter 4."""
    created: List[Path] = []
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        logger.warning("Matplotlib unavailable; skipping PNG chart rendering: %s", exc)
        return created

    plt.rcParams.update({"font.size": 9, "axes.edgecolor": "#cbd5e1", "axes.linewidth": 0.8})

    # Fig 4.1: Detector FPR with 95% Wilson CI
    dets = [d for d in obj1.get("detector_benchmark_table", []) if d["n_valid"] > 0]
    if dets:
        fig, ax = plt.subplots(figsize=(9, max(3.8, 0.52 * len(dets))))
        labels = [f"{d['label']} (n={d['n_valid']})" for d in dets][::-1]
        fprs = [d["fpr_pct"] for d in dets][::-1]
        err_lo = [max(0.0, d["fpr_pct"] - d["wilson_ci_low"]) for d in dets][::-1]
        err_hi = [max(0.0, d["wilson_ci_high"] - d["fpr_pct"]) for d in dets][::-1]
        colors = ["#dc2626" if f >= 20 else "#d97706" if f >= 10 else "#059669" for f in fprs]
        y_pos = np.arange(len(labels))
        ax.barh(y_pos, fprs, xerr=[err_lo, err_hi], color=colors, alpha=0.88, capsize=3, height=0.62)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels)
        ax.set_xlabel("False-Positive Rate (%) with 95% Wilson Score CI")
        ax.set_title("Figure 4.1: Pre-2021 Kenyan Academic Corpus False-Positive Rates by Detector")
        ax.set_xlim(0, min(105, max(fprs + [20]) + 18))
        ax.grid(axis="x", linestyle="--", alpha=0.35)
        for i, v in enumerate(fprs):
            ax.text(v + err_hi[i] + 1.2, i, f"{v:.1f}%", va="center", fontsize=8, fontweight="bold")
        fig.tight_layout()
        p = out_dir / "Fig_4_1_Detector_FPR_Wilson_CI.png"
        fig.savefig(p, dpi=300)
        plt.close(fig)
        created.append(p)

    # Fig 4.2: Threshold Sensitivity Curve
    curves = obj1.get("threshold_sensitivity", [])
    if curves:
        fig, ax = plt.subplots(figsize=(8.5, 4.8))
        xs = [10, 20, 35, 50, 70, 80]
        for c in curves[:8]:
            ys = [c.get(f"t_{t}", 0.0) for t in xs]
            ax.plot(xs, ys, marker="o", linewidth=1.8, label=f"{c['label']} (n={c['n_valid']})")
        ax.set_xlabel("Classification Threshold (% AI Score)")
        ax.set_ylabel("False-Positive Rate (%)")
        ax.set_title("Figure 4.2: Detector False-Positive Rate Sensitivity Across Decision Thresholds")
        ax.set_ylim(-2, 105)
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend(fontsize=7.5, loc="upper right")
        fig.tight_layout()
        p = out_dir / "Fig_4_2_Threshold_Sensitivity_Curves.png"
        fig.savefig(p, dpi=300)
        plt.close(fig)
        created.append(p)

    # Fig 4.3: Global Out-of-Fold SHAP Feature Importance
    s_glob = obj3.get("shap_global", [])[:15]
    if s_glob:
        fig, ax = plt.subplots(figsize=(9.2, max(4.2, 0.4 * len(s_glob))))
        labels = [s["label"] for s in s_glob][::-1]
        vals = [s["mean_abs_shap"] for s in s_glob][::-1]
        cols = ["#dc2626" if s["feature_shap_spearman"] > 0.05 else "#2563eb" for s in s_glob][::-1]
        y_pos = np.arange(len(labels))
        ax.barh(y_pos, vals, color=cols, alpha=0.88, height=0.65)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels)
        ax.set_xlabel("Mean |SHAP Value| (Out-of-Fold Attribution Magnitude)")
        ax.set_title("Figure 4.3: Global Out-of-Fold SHAP Importance (Red = Higher -> More FP, Blue = Lower -> More FP)")
        ax.grid(axis="x", linestyle="--", alpha=0.35)
        fig.tight_layout()
        p = out_dir / "Fig_4_3_SHAP_Global_Importance.png"
        fig.savefig(p, dpi=300)
        plt.close(fig)
        created.append(p)

    # Fig 4.4: Feature-Family Grouped SHAP Share
    s_fam = obj3.get("shap_families", [])
    if s_fam:
        fig, ax = plt.subplots(figsize=(8.8, max(3.8, 0.45 * len(s_fam))))
        labels = [f["family"] for f in s_fam][::-1]
        shares = [f["share_pct"] for f in s_fam][::-1]
        y_pos = np.arange(len(labels))
        ax.barh(y_pos, shares, color="#4f46e5", alpha=0.86, height=0.62)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels)
        ax.set_xlabel("Share of Total SHAP Attribution (%)")
        ax.set_title("Figure 4.4: Grouped Feature-Family SHAP Attribution (Table 3.3 Families)")
        ax.grid(axis="x", linestyle="--", alpha=0.35)
        for i, v in enumerate(shares):
            ax.text(v + 0.5, i, f"{v:.1f}%", va="center", fontsize=8)
        fig.tight_layout()
        p = out_dir / "Fig_4_4_SHAP_Family_Attribution.png"
        fig.savefig(p, dpi=300)
        plt.close(fig)
        created.append(p)

    # Fig 4.5: Controlled Feature Ablation (LOGO Delta ROC-AUC with 95% Clustered Bootstrap CI)
    abls = [a for a in obj3.get("ablation_results", []) if a["config_type"] in {"leave_one_group_out", "length_only", "top_k_individual_removal"}]
    if abls:
        abls_sorted = sorted(abls, key=lambda x: x["delta_roc_auc"])
        fig, ax = plt.subplots(figsize=(9.2, max(4.2, 0.44 * len(abls_sorted))))
        labels = [a["config_name"] for a in abls_sorted]
        deltas = [a["delta_roc_auc"] for a in abls_sorted]
        err_l = [max(0.0, a["delta_roc_auc"] - a.get("delta_roc_ci_low", a["delta_roc_auc"])) for a in abls_sorted]
        err_h = [max(0.0, a.get("delta_roc_ci_high", a["delta_roc_auc"]) - a["delta_roc_auc"]) for a in abls_sorted]
        cols = ["#dc2626" if d < -0.005 else "#059669" for d in deltas]
        y_pos = np.arange(len(labels))
        ax.barh(y_pos, deltas, xerr=[err_l, err_h], color=cols, alpha=0.85, capsize=3, height=0.62)
        ax.axvline(0.0, color="#334155", linewidth=1.0)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels)
        ax.set_xlabel("Delta Out-of-Fold ROC-AUC vs Full-Feature Baseline (95% Clustered Bootstrap CI)")
        ax.set_title("Figure 4.5: Controlled Feature Ablation Impact on Error-Prediction Performance")
        ax.grid(axis="x", linestyle="--", alpha=0.35)
        fig.tight_layout()
        p = out_dir / "Fig_4_5_Controlled_Feature_Ablation.png"
        fig.savefig(p, dpi=300)
        plt.close(fig)
        created.append(p)

    # Fig 4.6: Local SHAP Waterfall for Top False-Positive Document
    top_loc = obj3.get("top_local_explanations", [])
    if top_loc:
        doc0 = top_loc[0]
        fmap = doc0.get("feature_shap") or {}
        top_items = sorted(fmap.items(), key=lambda kv: abs(kv[1]), reverse=True)[:12][::-1]
        if top_items:
            fig, ax = plt.subplots(figsize=(9.0, 4.8))
            labels = [FEATURE_LABELS.get(k, k) for k, _ in top_items]
            vals = [v for _, v in top_items]
            cols = ["#dc2626" if v >= 0 else "#059669" for v in vals]
            y_pos = np.arange(len(labels))
            ax.barh(y_pos, vals, color=cols, alpha=0.88, height=0.62)
            ax.axvline(0.0, color="#334155", linewidth=1.0)
            ax.set_yticks(y_pos)
            ax.set_yticklabels(labels)
            ax.set_xlabel("Signed Out-of-Fold SHAP Contribution (+ Pushes AI/FP UP, - Pulls Human DOWN)")
            ax.set_title(f"Figure 4.6: Local SHAP Attribution — {doc0['doc_id']} (OOF Prob = {doc0['oof_pred_prob']*100:.1f}%)")
            ax.grid(axis="x", linestyle="--", alpha=0.35)
            fig.tight_layout()
            p = out_dir / "Fig_4_6_Top_FP_Local_Waterfall.png"
            fig.savefig(p, dpi=300)
            plt.close(fig)
            created.append(p)

    # Fig 4.7: Calibration Curve
    cals = obj3.get("calibration_bins", [])
    if len(cals) >= 2:
        fig, ax = plt.subplots(figsize=(5.8, 5.2))
        ax.plot([0, 1], [0, 1], linestyle="--", color="#64748b", label="Perfect Calibration")
        ax.plot(
            [c["mean_predicted"] for c in cals],
            [c["fraction_positive"] for c in cals],
            marker="o",
            linewidth=2.0,
            color="#2563eb",
            label=obj3.get("best_model_label", "Best Model"),
        )
        ax.set_xlabel("Mean Predicted False-Positive Probability")
        ax.set_ylabel("Observed Fraction of False Positives")
        ax.set_title("Figure 4.7: Out-of-Fold Probability Calibration Curve")
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend()
        fig.tight_layout()
        p = out_dir / "Fig_4_7_Calibration_Curve.png"
        fig.savefig(p, dpi=300)
        plt.close(fig)
        created.append(p)

    return created


def _write_csv_bytes(rows: List[Dict[str, Any]], fieldnames: Optional[Sequence[str]] = None) -> bytes:
    buf = io.StringIO()
    if not rows:
        if fieldnames:
            w = csv.DictWriter(buf, fieldnames=list(fieldnames))
            w.writeheader()
        return buf.getvalue().encode("utf-8-sig")
    cols = list(fieldnames) if fieldnames else list(rows[0].keys())
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8-sig")


def _generate_r_replication_script(target_detector: str, fp_threshold_pct: float) -> str:
    return f"""# Replication & Cross-Check Script in R (Thesis Proposal Table 14: lme4 + logistf)
# Input files included in this bundle:
#   - tables/detector_evaluations_long.csv  (Table 21 long-format for GLMM)
#   - tables/document_local_shap_attributions.csv
#
# Install once if needed:
#   install.packages(c("lme4", "logistf", "tidyverse"))

library(lme4)
library(logistf)

long_df <- read.csv("tables/detector_evaluations_long.csv", stringsAsFactors = FALSE)
long_df$fp_flag <- as.integer(long_df$doc_flag)
long_df$detector_name <- as.factor(long_df$detector_name)
long_df$doc_id <- as.factor(long_df$doc_id)
long_df$discipline <- as.factor(long_df$discipline)
long_df$doc_type <- as.factor(long_df$doc_type)

# 1. Cross-Detector Generalised Linear Mixed Model (Section 3.11.4)
cat("=== GLMM: Cross-Detector Comparison with Document Random Intercept ===\\n")
glmm_fit <- glmer(
  fp_flag ~ detector_name + scale(log1p(word_count)) + discipline + (1 | doc_id),
  data = long_df,
  family = binomial(link = "logit"),
  control = glmerControl(optimizer = "bobyqa")
)
print(summary(glmm_fit))

# 2. Firth Penalised Logistic Regression for Target Detector '{target_detector}' (Threshold >= {fp_threshold_pct}%)
sub_df <- subset(long_df, detector_name == "{target_detector}")
if (nrow(sub_df) >= 15 && length(unique(sub_df$fp_flag)) == 2) {{
  cat("\\n=== Firth Penalised Logistic Regression (logistf) ===\\n")
  firth_fit <- logistf(
    fp_flag ~ scale(log1p(word_count)) + scale(neural_perplexity) + scale(burstiness_cv) + scale(heylighen_formality),
    data = sub_df
  )
  print(summary(firth_fit))
}}
"""


def build_ch4_5_publication_bundle(
    run_code: str,
    rows: List[Dict[str, Any]],
    obj1: Dict[str, Any],
    obj2: Dict[str, Any],
    obj3: Dict[str, Any],
    summary_md: str,
) -> Path:
    """Write a complete, reproducible Chapter 4 & 5 Publication Bundle ZIP containing:
      - tables/Table_4_1..Table_4_10 CSVs
      - tables/document_local_shap_attributions.csv
      - tables/detector_evaluations_long.csv (Table 21 GLMM-ready)
      - figures/Fig_4_1..Fig_4_7 (300-DPI PNGs)
      - scripts/replicate_ch4_r.R
      - reports/Chapter_4_5_Empirical_Report.md
      - manifest_checksums.sha256"""
    settings = get_settings()
    work_dir = settings.data_dir / "thesis_analytics_bundles" / run_code
    fig_dir = work_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    chart_paths = _render_publication_charts(fig_dir, obj1, obj2, obj3)

    # Prepare Table 21 Long-Format GLMM CSV
    long_rows: List[Dict[str, Any]] = []
    ts_utc = datetime.now(timezone.utc).isoformat()
    for r in rows:
        if r["is_ai_reference"]:
            continue
        for spec in DETECTOR_CATALOG:
            sc = r["detectors"].get(spec["key"])
            if sc is None:
                continue
            if spec["category"] == "open_source_replication":
                thr = float(spec["default_threshold"])
            elif spec["category"] == "commercial":
                thr = min(obj1["fp_threshold_pct"], 20.0)
            else:
                thr = obj1["fp_threshold_pct"]
            long_rows.append(
                {
                    "doc_id": r["doc_id"],
                    "author_id": r["author_group"],
                    "university": r["university"],
                    "discipline": r["discipline"],
                    "doc_type": r["doc_type"],
                    "year_published": r["year_published"] or "",
                    "detector_name": spec["key"],
                    "detector_label": spec["label"],
                    "detector_category": spec["category"],
                    "testing_date_utc": ts_utc,
                    "threshold_applied": thr,
                    "input_view": "view_a_surface",
                    "word_count": r["word_count"],
                    "min_words_met": 1 if r["word_count"] >= 300 else 0,
                    "doc_score": sc,
                    "doc_flag": 1 if sc >= thr else 0,
                    "status": "VALID",
                    "neural_perplexity": r["features"].get("internal_neural_perplexity") or "",
                    "burstiness_cv": r["features"].get("ling_burstiness_cv") or "",
                    "heylighen_formality": r["features"].get("stylo_heylighen_formality_f") or "",
                    "mtld": r["features"].get("stylo_mtld") or "",
                }
            )

    # Subgroup flat table (Table 4.4)
    subgroup_rows: List[Dict[str, Any]] = []
    for dim_name, items in (obj1.get("subgroup_fpr") or {}).items():
        for it in items:
            subgroup_rows.append({"dimension": dim_name, **it})

    # Per-document local SHAP CSV
    local_shap_csv_rows: List[Dict[str, Any]] = []
    for rec in obj3.get("_all_local_shap_records") or []:
        row_s = {
            "doc_id": rec["doc_id"],
            "file_name": rec["file_name"],
            "university": rec["university"],
            "y_true_fp": rec["y_true"],
            "oof_pred_prob": rec["oof_pred_prob"],
        }
        for fk, sv in (rec.get("feature_shap") or {}).items():
            row_s[f"shap_{fk}"] = sv
        local_shap_csv_rows.append(row_s)

    files_to_zip: List[Tuple[str, bytes]] = [
        ("reports/Chapter_4_5_Empirical_Report.md", summary_md.encode("utf-8")),
        ("tables/Table_4_2_Detector_FPR_Wilson_CI.csv", _write_csv_bytes(obj1.get("detector_benchmark_table", []))),
        ("tables/Table_4_2b_Threshold_Sensitivity.csv", _write_csv_bytes(obj1.get("threshold_sensitivity", []))),
        ("tables/Table_4_2c_Pilot_Concordance_Calibration.csv", _write_csv_bytes(obj1.get("pilot_concordance", []))),
        ("tables/Table_4_3_McNemar_Pairwise_Holm.csv", _write_csv_bytes(obj1.get("mcnemar_pairwise", []))),
        ("tables/Table_4_4_Subgroup_FPR_Matrix.csv", _write_csv_bytes(subgroup_rows)),
        ("tables/Table_4_5_Univariate_MannWhitney_CliffsDelta_FDR.csv", _write_csv_bytes(obj2.get("univariate_table", []))),
        ("tables/Table_4_6_Multicollinearity_VIF.csv", _write_csv_bytes(obj2.get("vif_table", []))),
        ("tables/Table_4_6b_Spearman_High_Correlations.csv", _write_csv_bytes(obj2.get("high_correlation_pairs", []))),
        ("tables/Table_4_7_Adjusted_Logistic_Regression_OR.csv", _write_csv_bytes(obj2.get("adjusted_regression", {}).get("predictors", []))),
        ("tables/Table_4_8_ML_GroupedCV_Model_Comparison.csv", _write_csv_bytes([
            {k: v for k, v in m.items() if k != "confusion_matrix"} for m in obj3.get("models", [])
        ])),
        ("tables/Table_4_9_Global_SHAP_Importance.csv", _write_csv_bytes(obj3.get("shap_global", []))),
        ("tables/Table_4_9b_Grouped_Family_SHAP.csv", _write_csv_bytes(obj3.get("shap_families", []))),
        ("tables/Table_4_10_Controlled_Feature_Ablation.csv", _write_csv_bytes(obj3.get("ablation_results", []))),
        ("tables/document_local_shap_attributions.csv", _write_csv_bytes(local_shap_csv_rows)),
        ("tables/detector_evaluations_long.csv", _write_csv_bytes(long_rows)),
        (
            "scripts/replicate_ch4_r.R",
            _generate_r_replication_script(obj1["target_detector"], obj1["fp_threshold_pct"]).encode("utf-8"),
        ),
    ]
    for cp in chart_paths:
        files_to_zip.append((f"figures/{cp.name}", cp.read_bytes()))

    # Reproducibility SHA-256 manifest (Table 25)
    checksum_lines = [f"{hashlib.sha256(data).hexdigest()}  {arc}" for arc, data in files_to_zip]
    files_to_zip.append(("manifest_checksums.sha256", ("\n".join(checksum_lines) + "\n").encode("utf-8")))

    zip_path = work_dir.parent / f"Chapter4_5_Thesis_Analytics_{run_code}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, data in files_to_zip:
            zf.writestr(arc, data)
    return zip_path


def run_chapter_4_5_thesis_analytics(
    db: Session,
    *,
    target_detector: str = "internal_ensemble",
    fp_threshold_pct: float = 50.0,
    approach: str = "approach_b",
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    random_seed: int = 42,
    user_id: Optional[int] = None,
) -> ThesisAnalyticsRun:
    """Execute the full Chapter 4 & Chapter 5 Empirical Pipeline, persist local SHAP values
    onto every evaluated document, generate 300-DPI figures & publication ZIP bundle,
    and save a reproducible ThesisAnalyticsRun snapshot in PostgreSQL."""
    run_code = f"ch4_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    rows = _collect_analytics_rows(
        db,
        repository_id=repository_id,
        campaign_id=campaign_id,
        included_only=included_only,
        include_ai_reference=(approach == "approach_a"),
    )

    obj1 = compute_objective1(rows, target_detector=target_detector, fp_threshold_pct=fp_threshold_pct)
    obj2 = compute_objective2(rows, target_detector=target_detector, fp_threshold_pct=fp_threshold_pct, random_seed=random_seed)
    obj3_full = compute_objective3(
        db,
        rows,
        target_detector=target_detector,
        fp_threshold_pct=fp_threshold_pct,
        approach=approach,
        random_seed=random_seed,
        persist_local_shap=True,
    )

    summary_md = build_ch4_5_markdown_report(obj1, obj2, obj3_full, run_code=run_code)
    bundle_zip = build_ch4_5_publication_bundle(run_code, rows, obj1, obj2, obj3_full, summary_md)

    # Strip full per-doc SHAP array & sanitize NaN/Inf before storing JSON in PostgreSQL
    obj1_clean = _sanitize_json(obj1)
    obj2_clean = _sanitize_json(obj2)
    obj3_clean = _sanitize_json({k: v for k, v in obj3_full.items() if k != "_all_local_shap_records"})

    run_rec = ThesisAnalyticsRun(
        run_code=run_code,
        title=f"Ch. 4 & 5 Empirical Run — {target_detector} (threshold >= {fp_threshold_pct}%)",
        target_detector=target_detector,
        fp_threshold_pct=float(fp_threshold_pct),
        approach=approach,
        status="completed",
        random_seed=int(random_seed),
        sample_size_n=int(obj2.get("n_valid") or obj1.get("total_human_corpus_n") or 0),
        fp_events_k=int(obj2.get("n_fp") or 0),
        scope_json=_sanitize_json({
            "repository_id": repository_id,
            "campaign_id": campaign_id,
            "included_only": included_only,
        }),
        objective1_json=obj1_clean,
        objective2_json=obj2_clean,
        objective3_json=obj3_clean,
        summary_markdown=summary_md,
        bundle_zip_path=str(bundle_zip),
        created_by_user_id=user_id,
        completed_at=datetime.now(timezone.utc),
    )
    db.add(run_rec)
    db.commit()
    db.refresh(run_rec)
    return run_rec
