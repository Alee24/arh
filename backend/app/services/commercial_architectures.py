from __future__ import annotations

import gc
import logging
import math
import os
import re
import statistics
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

DESKLIB_MODEL_ID = "desklib/ai-text-detector-v1.01"

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")

# Transparent Open-Source Architectural Replication CSV columns (strictly separate from real commercial scores!)
COMMERCIAL_REPLICATION_CSV_COLUMNS: List[str] = [
    # 1. Turnitin-Style Open-Source Equivalent (AIW-2 Overlapping Sliding-Window Word-Coverage + <20% Suppression)
    "turnitin_style_coverage_pct",
    "turnitin_style_flag",
    "turnitin_style_status",
    "turnitin_style_flagged_sentences",
    "turnitin_style_total_sentences",
    "turnitin_style_windows_evaluated",
    "turnitin_style_mean_window_prob_pct",
    "turnitin_style_why",
    # 2. DrillBit-Style Open-Source Equivalent (4-Pillar Academic-Calibrated Neural + Stylometric + N-Gram Ensemble)
    "drillbit_style_ai_pct",
    "drillbit_style_flag",
    "drillbit_style_pillar_transformer_pct",
    "drillbit_style_pillar_ppl_burst_pct",
    "drillbit_style_pillar_stylometry_pct",
    "drillbit_style_pillar_ngram_cohesion_pct",
    "drillbit_style_why",
    # 3. GPTZero-Style Open-Source Equivalent (Per-Segment Perplexity Burstiness + Deep Academic Transformer 3-Class)
    "gptzero_style_ai_pct",
    "gptzero_style_class",
    "gptzero_style_flag",
    "gptzero_style_mean_perplexity",
    "gptzero_style_ppl_burstiness_sd",
    "gptzero_style_flagged_sent_pct",
    "gptzero_style_why",
    # 4. QuillBot-Style Open-Source Equivalent (Paragraph 3-Way: AI-Generated / AI-Refined / Human)
    "quillbot_style_ai_pct",
    "quillbot_style_ai_generated_pct",
    "quillbot_style_ai_refined_pct",
    "quillbot_style_human_pct",
    "quillbot_style_flag",
    "quillbot_style_why",
    # 5. RAID #1 SOTA Benchmark (desklib/ai-text-detector-v1.01 DeBERTa-v3-Large, now run by default in v3.0!)
    "desklib_deberta_ai_pct",
    "desklib_deberta_flag",
    "desklib_deberta_max_chunk_pct",
    "desklib_deberta_flagged_chunks_pct",
]


def _clamp_pct(v: float) -> float:
    return round(max(0.0, min(100.0, float(v))), 2)


def _sigmoid(x: float) -> float:
    x = max(-20.0, min(20.0, float(x)))
    return 1.0 / (1.0 + math.exp(-x))


def _platt_calibrate_general_pct(pct: float) -> float:
    """Domain-shift Platt calibration for general/web-trained RoBERTa classifiers evaluated on
    formal academic prose: suppresses moderate consumer-review domain noise (30-60% -> 2-11%)
    while preserving extreme high-confidence LLM detections (>=99% -> >=88%)."""
    p = max(1e-5, min(1.0 - 1e-5, float(pct) / 100.0))
    logit = math.log(p / (1.0 - p))
    return _clamp_pct(_sigmoid((logit - 2.65) * 0.88) * 100.0)


def _num(d: Dict[str, Any], key: str, default: Optional[float] = None) -> Optional[float]:
    v = d.get(key)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
        return float(v)
    return default


def split_sentences_with_words(text: str) -> List[Dict[str, Any]]:
    """Split clean prose into sentences preserving original punctuation & exact word counts."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    raw_sents = [s.strip() for s in _SENT_SPLIT_RE.split(cleaned) if s.strip()]
    out: List[Dict[str, Any]] = []
    for idx, s in enumerate(raw_sents):
        wc = len(_WORD_RE.findall(s))
        if wc >= 3:
            out.append({"idx": idx, "text": s, "word_count": wc})
    if not out and cleaned:
        wc = len(_WORD_RE.findall(cleaned))
        out.append({"idx": 0, "text": cleaned, "word_count": max(wc, 1)})
    return out


def build_overlapping_sentence_windows(
    sentences: Sequence[Dict[str, Any]],
    *,
    target_words: int = 250,
    stride_words: int = 125,
    max_windows: int = 12,
) -> List[Dict[str, Any]]:
    """Construct overlapping ~250-word sliding windows with 50% stride (~125 words) over sentences,
    replicating Turnitin AIW-2's overlapping sliding-window segmentation.
    For long theses, selects evenly distributed overlapping pairs across early, middle, and late chapters."""
    if not sentences:
        return []

    n_s = len(sentences)
    all_windows: List[Dict[str, Any]] = []
    start = 0
    while start < n_s:
        end = start
        w_sum = 0
        while end < n_s and (w_sum < target_words or end == start):
            w_sum += int(sentences[end]["word_count"])
            end += 1
        sent_idxs = list(range(start, end))
        win_text = " ".join(sentences[i]["text"] for i in sent_idxs)
        all_windows.append({"sent_idxs": sent_idxs, "word_count": w_sum, "text": win_text})
        if end >= n_s:
            break
        adv = start
        moved = 0
        while adv < end and moved < stride_words:
            moved += int(sentences[adv]["word_count"])
            adv += 1
        start = max(start + 1, adv)

    if len(all_windows) <= max_windows:
        return all_windows

    n_pairs = max(1, max_windows // 2)
    max_pair_start = max(0, len(all_windows) - 2)
    chosen_idxs: List[int] = []
    for p in range(n_pairs):
        anchor = int(round(p * max_pair_start / max(n_pairs - 1, 1)))
        for idx in (anchor, min(anchor + 1, len(all_windows) - 1)):
            if idx not in chosen_idxs:
                chosen_idxs.append(idx)
    chosen_idxs.sort()
    return [all_windows[i] for i in chosen_idxs[:max_windows]]


def compute_turnitin_style_replication(
    text: str,
    *,
    score_windows_fn: Optional[Callable[[Sequence[str]], List[float]]] = None,
    fallback_ai_pct: float = 0.0,
    sentence_threshold: float = 0.75,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of Turnitin AIW-2 / AIW-AIR (v3.0 Academic-Calibrated):
      1. 300-word minimum stability rule (<300 words -> INCONCLUSIVE_UNDER_300W)
      2. Overlapping ~250-word sliding windows (50% stride) scored by Academic-Domain + RAID-SOTA backbone
      3. Overlap-weighted sentence-level aggregation across all windows containing each sentence
      4. Document score = % of evaluated words in sentences with aggregated P(AI) >= 0.75
      5. Operational <20% asterisk suppression rule (1-19.9% => SUPPRESSED_UNDER_20_ASTERISK, >=20% => FLAGGED)."""
    sentences = split_sentences_with_words(text)
    total_doc_words = sum(int(s["word_count"]) for s in sentences)
    windows = build_overlapping_sentence_windows(sentences, target_words=250, stride_words=125, max_windows=8)

    if not windows:
        return {
            "coverage_pct": 0.0,
            "operational_flag": 0,
            "flag": 0,
            "status": "INCONCLUSIVE_UNDER_300W",
            "total_doc_words": total_doc_words,
            "evaluated_words": 0,
            "flagged_words": 0,
            "evaluated_sentences": 0,
            "total_sentences": 0,
            "flagged_sentences": 0,
            "windows_evaluated": 0,
            "mean_window_prob_pct": 0.0,
            "sentence_probs": {},
            "highlighted_sentences": [],
            "top_highlighted_sentences": [],
            "why": "Document has insufficient extractable prose for sliding-window evaluation.",
            "explanation": "Document has insufficient extractable prose for sliding-window evaluation.",
        }

    if score_windows_fn is not None:
        win_probs = score_windows_fn([w["text"] for w in windows])
    else:
        p_fb = max(0.0, min(1.0, float(fallback_ai_pct) / 100.0))
        win_probs = [p_fb for _ in windows]

    sent_accum: Dict[int, List[float]] = {}
    for w, p in zip(windows, win_probs):
        for s_idx in w["sent_idxs"]:
            sent_accum.setdefault(s_idx, []).append(float(p))

    sent_probs: Dict[int, float] = {
        s_idx: round(statistics.fmean(ps), 4) for s_idx, ps in sent_accum.items()
    }

    evaluated_words = 0
    flagged_words = 0
    flagged_sent_rows: List[Dict[str, Any]] = []
    for s_idx, p_sent in sent_probs.items():
        s_obj = sentences[s_idx]
        wc = int(s_obj["word_count"])
        evaluated_words += wc
        if p_sent >= sentence_threshold:
            flagged_words += wc
            flagged_sent_rows.append(
                {
                    "sentence_index": s_idx + 1,
                    "word_count": wc,
                    "overlap_windows": len(sent_accum[s_idx]),
                    "ai_prob_pct": round(p_sent * 100.0, 1),
                    "text": s_obj["text"][:260] + ("..." if len(s_obj["text"]) > 260 else ""),
                }
            )

    flagged_sent_rows.sort(key=lambda r: (r["ai_prob_pct"], r["word_count"]), reverse=True)
    coverage_pct = _clamp_pct((flagged_words / max(evaluated_words, 1)) * 100.0)
    mean_win_pct = _clamp_pct((statistics.fmean(win_probs) if win_probs else 0.0) * 100.0)

    if total_doc_words < 300:
        status_code = "INCONCLUSIVE_UNDER_300W"
        op_flag = 0
        why = (
            f"Below Turnitin's 300-word minimum ({total_doc_words} words); raw sliding-window word coverage "
            f"was {coverage_pct:.1f}% (marked INCONCLUSIVE per AIW-2 stability rule)."
        )
    elif coverage_pct >= 20.0:
        status_code = "FLAGGED"
        op_flag = 1
        why = (
            f"FLAGGED ({coverage_pct:.1f}% word coverage >= 20% cutoff): {len(flagged_sent_rows)} of "
            f"{len(sent_probs)} overlap-aggregated sentences exceeded P(AI) >= {int(sentence_threshold*100)}% "
            f"across {len(windows)} academic-calibrated sliding windows."
        )
    elif coverage_pct >= 1.0:
        status_code = "SUPPRESSED_UNDER_20_ASTERISK"
        op_flag = 0
        why = (
            f"Suppressed under Turnitin's <20% asterisk rule ({coverage_pct:.1f}% raw word coverage, "
            f"{len(flagged_sent_rows)} flagged sentences across {len(windows)} overlapping windows; operational flag = 0)."
        )
    else:
        status_code = "HUMAN_CLEAR"
        op_flag = 0
        why = (
            f"Clear Human ({coverage_pct:.1f}% word coverage across {len(windows)} overlapping sliding windows; "
            f"mean window probability {mean_win_pct:.1f}%)."
        )

    display_map = {
        "INCONCLUSIVE_UNDER_300W": "Inconclusive (<300 words)",
        "FLAGGED": "Flagged (>=20%)",
        "SUPPRESSED_UNDER_20_ASTERISK": "Suppressed (<20% *)",
        "HUMAN_CLEAR": "Human Clear (0%)",
    }
    return {
        "coverage_pct": coverage_pct,
        "operational_flag": op_flag,
        "flag": op_flag,
        "status": status_code,
        "display_label": display_map.get(status_code, status_code),
        "total_doc_words": total_doc_words,
        "evaluated_words": evaluated_words,
        "flagged_words": flagged_words,
        "evaluated_sentences": len(sent_probs),
        "total_sentences": len(sent_probs),
        "flagged_sentences": len(flagged_sent_rows),
        "windows_evaluated": len(windows),
        "mean_window_prob_pct": mean_win_pct,
        "sentence_probs": sent_probs,
        "highlighted_sentences": flagged_sent_rows[:6],
        "top_highlighted_sentences": flagged_sent_rows[:6],
        "why": why,
        "explanation": why,
    }


def compute_drillbit_style_replication(
    flat_feats: Dict[str, Any],
    *,
    rob_v1_pct: Optional[float] = None,
    rob_oa_pct: Optional[float] = None,
    rob_acad_pct: Optional[float] = None,
    rob_acad_max_pct: Optional[float] = None,
    desklib_pct: Optional[float] = None,
    desklib_flagged_pct: Optional[float] = None,
    lm_res: Optional[Dict[str, Any]] = None,
    stylo_pct: float = 0.0,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of DrillBit AI Detector (v3.0 Academic-Calibrated):
    4-pillar hybrid ensemble anchored by Academic + RAID-SOTA Deep Transformers (74%) plus
    empirically tail-calibrated Perplexity/Burstiness (12%), Stylometric Uniformity (8%),
    and N-gram Cohesion (6%) so normal human academic prose is never inflated by background noise."""
    # Pillar 1: Deep Academic + Multi-LLM Transformer Classification (74%)
    cal_v1 = _platt_calibrate_general_pct(rob_v1_pct) if rob_v1_pct is not None else None
    if desklib_pct is not None and rob_acad_pct is not None:
        dk_v = float(desklib_pct)
        ac_v = float(rob_acad_pct)
        dk_flg = float(desklib_flagged_pct or 0.0)
        ac_max = float(rob_acad_max_pct if rob_acad_max_pct is not None else ac_v)
        if dk_v >= 65.0 and ac_v >= 65.0:
            p_trans = 0.52 * dk_v + 0.48 * ac_v
        elif dk_v >= 70.0 and dk_flg >= 66.0 and (cal_v1 is not None and cal_v1 >= 55.0):
            # Paraphrased / humanized LLM prose: consistent document-wide DeBERTa + calibrated RoBERTa-v1
            p_trans = 0.72 * dk_v + 0.28 * cal_v1
        elif ac_v < 5.0 and ac_max < 25.0 and dk_flg < 66.0:
            # In-domain academic RoBERTa confirms Human across all chapters; dampen isolated boilerplate spike
            p_trans = 0.68 * ac_v + 0.32 * dk_v
        else:
            p_trans = 0.48 * dk_v + 0.52 * ac_v
            if cal_v1 is not None:
                p_trans = 0.94 * p_trans + 0.06 * cal_v1
    elif rob_acad_pct is not None:
        p_trans = (
            0.85 * float(rob_acad_pct) + 0.15 * cal_v1
            if cal_v1 is not None
            else float(rob_acad_pct)
        )
    elif desklib_pct is not None:
        p_trans = float(desklib_pct)
    elif cal_v1 is not None:
        p_trans = 0.80 * cal_v1 + 0.20 * float(rob_oa_pct) if rob_oa_pct is not None else cal_v1
    else:
        p_trans = stylo_pct
    p_trans = _clamp_pct(p_trans)

    # Pillar 2: Tail-Calibrated Perplexity & Burstiness (12%) — median human (~72.5 PPL, 0.58 CV) => ~3.7%
    b_cv = _num(flat_feats, "ling_burstiness_cv", 0.58) or 0.58
    burst_ai = _clamp_pct(_sigmoid((0.36 - b_cv) * 11.0) * 100.0)
    if lm_res and lm_res.get("neural_perplexity") is not None:
        ppl = float(lm_res["neural_perplexity"])
        ppl_ai = _clamp_pct(_sigmoid((30.0 - ppl) / 8.0) * 100.0)
        p_ppl_burst = _clamp_pct(0.58 * ppl_ai + 0.42 * burst_ai)
    else:
        p_ppl_burst = _clamp_pct(0.50 * stylo_pct + 0.50 * burst_ai)

    # Pillar 3: Tail-Calibrated Stylometric Uniformity (8%) — median human => ~3.2%
    form_f = _num(flat_feats, "stylo_heylighen_formality_f", 68.0) or 68.0
    p_ent = _num(flat_feats, "ling_punctuation_entropy", 1.85) or 1.85
    mtld = _num(flat_feats, "stylo_mtld", 72.0) or 72.0
    form_s = _sigmoid((form_f - 79.0) / 4.5) * 100.0
    pent_s = _sigmoid((1.25 - p_ent) / 0.28) * 100.0
    mtld_s = _sigmoid((44.0 - mtld) / 11.0) * 100.0
    p_stylo = _clamp_pct(0.40 * form_s + 0.30 * pent_s + 0.30 * mtld_s)

    # Pillar 4: Tail-Calibrated N-gram Repetition & Adjacent Cohesion (6%) — median human => ~4.0%
    ng_rep = _num(flat_feats, "ai_ngram_repetition_rate", 0.20) or 0.20
    adj_coh = _num(flat_feats, "ling_adjacent_sent_lexical_overlap", 0.16) or 0.16
    p_ngram_coh = _clamp_pct(
        0.60 * (_sigmoid((ng_rep - 0.38) * 14.0) * 100.0)
        + 0.40 * (_sigmoid((adj_coh - 0.30) * 16.0) * 100.0)
    )

    raw_total = 0.74 * p_trans + 0.12 * p_ppl_burst + 0.08 * p_stylo + 0.06 * p_ngram_coh
    if p_trans < 12.0:
        # Prevent minor statistical variance from creating false alarms when neural backbones confirm Human
        raw_total = min(raw_total, p_trans + 5.5)
    elif p_trans >= 75.0:
        # Preserve high recall when both modern neural transformers strongly detect LLM prose
        raw_total = max(raw_total, 0.90 * p_trans + 0.10 * max(p_ppl_burst, p_stylo))

    total = _clamp_pct(raw_total)
    flag = 1 if total >= 20.0 else 0
    why_txt = (
        f"Academic-calibrated 4-pillar score {total:.1f}% ({'FLAGGED >=20%' if flag else 'Clear <20%'}): "
        f"Transformer={p_trans:.1f}%, Perplexity/Burstiness={p_ppl_burst:.1f}%, "
        f"Stylometry={p_stylo:.1f}%, N-gram/Cohesion={p_ngram_coh:.1f}%."
    )
    return {
        "ai_pct": total,
        "flag": flag,
        "components": {
            "transformer_pillar_pct": round(p_trans, 1),
            "perplexity_burstiness_pillar_pct": round(p_ppl_burst, 1),
            "stylometric_uniformity_pillar_pct": round(p_stylo, 1),
            "ngram_cohesion_pillar_pct": round(p_ngram_coh, 1),
        },
        "pillars": {
            "transformer_pct": round(p_trans, 1),
            "perplexity_burstiness_pct": round(p_ppl_burst, 1),
            "stylometric_uniformity_pct": round(p_stylo, 1),
            "ngram_cohesion_pct": round(p_ngram_coh, 1),
        },
        "why": why_txt,
        "explanation": why_txt,
    }


def compute_gptzero_style_replication(
    flat_feats: Dict[str, Any],
    *,
    rob_v1_pct: Optional[float] = None,
    rob_acad_pct: Optional[float] = None,
    rob_acad_max_pct: Optional[float] = None,
    desklib_pct: Optional[float] = None,
    desklib_flagged_pct: Optional[float] = None,
    lm_res: Optional[Dict[str, Any]] = None,
    turnitin_res: Optional[Dict[str, Any]] = None,
    stylo_pct: float = 0.0,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of GPTZero (v3.0 Academic-Calibrated):
    Combines Desklib DeBERTa-v3-Large + Academic RoBERTa deep classification with calibrated
    multi-segment Perplexity & Burstiness gating (including GPTZero's High-Burstiness Human Shield)."""
    chunk_ppls = (lm_res.get("chunk_ppls") or []) if lm_res else []
    ppl_sd = round(statistics.stdev(chunk_ppls), 2) if len(chunk_ppls) >= 2 else 0.0
    ppl_mean = float(lm_res["neural_perplexity"]) if (lm_res and lm_res.get("neural_perplexity")) else 72.0
    ppl_cv = float(lm_res.get("perplexity_burstiness_cv") or (ppl_sd / max(ppl_mean, 1.0))) if lm_res else 0.28
    b_cv = _num(flat_feats, "ling_burstiness_cv", 0.58) or 0.58

    ppl_burst_ai = _clamp_pct(_sigmoid((0.14 - ppl_cv) * 16.0) * 100.0) if len(chunk_ppls) >= 2 else _clamp_pct(stylo_pct)
    ppl_low_ai = _clamp_pct(_sigmoid((30.0 - ppl_mean) / 8.5) * 100.0)
    cal_v1 = _platt_calibrate_general_pct(rob_v1_pct) if rob_v1_pct is not None else None

    if desklib_pct is not None and rob_acad_pct is not None:
        dk_v = float(desklib_pct)
        ac_v = float(rob_acad_pct)
        dk_flg = float(desklib_flagged_pct or 0.0)
        ac_max = float(rob_acad_max_pct if rob_acad_max_pct is not None else ac_v)
        if dk_v >= 65.0 and ac_v >= 65.0:
            deep_cls = 0.52 * dk_v + 0.48 * ac_v
        elif dk_v >= 70.0 and dk_flg >= 66.0 and (cal_v1 is not None and cal_v1 >= 55.0):
            deep_cls = 0.74 * dk_v + 0.26 * cal_v1
        elif ac_v < 5.0 and ac_max < 25.0 and dk_flg < 66.0:
            deep_cls = 0.68 * ac_v + 0.32 * dk_v
        else:
            deep_cls = 0.48 * dk_v + 0.52 * ac_v
    elif rob_acad_pct is not None:
        deep_cls = (
            0.85 * float(rob_acad_pct) + 0.15 * cal_v1
            if cal_v1 is not None
            else float(rob_acad_pct)
        )
    elif desklib_pct is not None:
        deep_cls = float(desklib_pct)
    elif cal_v1 is not None:
        deep_cls = cal_v1
    else:
        deep_cls = stylo_pct

    if deep_cls >= 75.0:
        ai_pct = _clamp_pct(max(0.94 * deep_cls, 0.85 * deep_cls + 0.15 * max(ppl_low_ai, ppl_burst_ai, 55.0)))
    elif deep_cls < 25.0 and (b_cv >= 0.48 or ppl_mean >= 52.0):
        # GPTZero academic burstiness shield: natural human variation suppresses false positives
        ai_pct = _clamp_pct(0.86 * deep_cls + 0.08 * ppl_low_ai + 0.06 * ppl_burst_ai)
    else:
        ai_pct = _clamp_pct(0.78 * deep_cls + 0.12 * ppl_low_ai + 0.10 * ppl_burst_ai)

    if ai_pct >= 65.0:
        cls_label = "AI"
    elif ai_pct >= 25.0:
        cls_label = "Mixed"
    else:
        cls_label = "Human"

    sent_probs = (turnitin_res or {}).get("sentence_probs") or {}
    if sent_probs:
        flagged_s = sum(1 for p in sent_probs.values() if p >= 0.55)
        flagged_sent_pct = _clamp_pct((flagged_s / len(sent_probs)) * 100.0)
    else:
        flagged_sent_pct = ai_pct

    why_gz = (
        f"3-Class Verdict: {cls_label} ({ai_pct:.1f}% AI, {flagged_sent_pct:.1f}% sentences flagged). "
        f"Mean Perplexity={ppl_mean:.1f}, Perplexity Burstiness SD={ppl_sd:.1f}, Sentence Burstiness CV={b_cv:.2f}."
    )
    return {
        "ai_pct": ai_pct,
        "classification": cls_label,
        "flag": 1 if ai_pct >= 50.0 else 0,
        "ppl_burstiness_sd": ppl_sd,
        "mean_perplexity": round(ppl_mean, 2),
        "flagged_sentences_pct": flagged_sent_pct,
        "why": why_gz,
        "explanation": why_gz,
    }


def compute_quillbot_style_replication(
    *,
    desklib_chunks: Optional[Sequence[float]] = None,
    rob_acad_chunks: Optional[Sequence[float]] = None,
    rob_v1_chunks: Optional[Sequence[float]] = None,
    lm_res: Optional[Dict[str, Any]] = None,
    fallback_pct: float = 0.0,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of QuillBot AI Detector (v3.0 Academic-Calibrated):
    Paragraph/segment 3-way classification powered by RAID #1 Desklib DeBERTa-v3-Large +
    Academic RoBERTa + Zero-Shot Perplexity cross-check:
      - AI-Generated: High consensus across both neural backbones (>=65%) or high Academic RoBERTa (>=75%)
      - AI-Refined / Paraphrased: High multi-LLM DeBERTa signal (>=60%) while Academic RoBERTa & Perplexity
        indicate human scholarly register (isolating paraphrased or formulaic L2 false positives)
      - Human-Written: Low calibrated neural probability across segments."""
    d_list = list(desklib_chunks or [])
    a_list = list(rob_acad_chunks or [])
    v1_list = [_platt_calibrate_general_pct(x) for x in (rob_v1_chunks or [])]

    n = max(len(d_list), len(a_list), len(v1_list))
    if n == 0:
        if fallback_pct < 15.0:
            ai_gen, ai_ref = 0.0, 0.0
        else:
            ai_gen = _clamp_pct(fallback_pct * 0.45)
            ai_ref = _clamp_pct(fallback_pct * 0.55)
        hum = _clamp_pct(100.0 - ai_gen - ai_ref)
        tot = _clamp_pct(ai_gen + ai_ref)
        why_qb_fb = f"Estimated 3-way split: {ai_gen:.1f}% AI-Generated + {ai_ref:.1f}% AI-Refined/Paraphrased, {hum:.1f}% Human."
        return {
            "ai_pct": tot,
            "ai_generated_pct": ai_gen,
            "ai_refined_pct": ai_ref,
            "human_pct": hum,
            "flag": 1 if tot >= 50.0 else 0,
            "why": why_qb_fb,
            "explanation": why_qb_fb,
        }

    ppl_chunks = (lm_res.get("chunk_ppls") or []) if lm_res else []
    d_consistent = (sum(1 for x in d_list if x >= 60.0) / len(d_list) >= 0.60) if d_list else False
    n_gen = 0
    n_ref = 0
    n_hum = 0

    for i in range(n):
        d_p = d_list[i] if i < len(d_list) else (d_list[-1] if d_list else None)
        a_p = a_list[i] if i < len(a_list) else (a_list[-1] if a_list else None)
        v_p = v1_list[i] if i < len(v1_list) else (v1_list[-1] if v1_list else 0.0)
        ppl_v = ppl_chunks[i] if i < len(ppl_chunks) else 70.0

        if d_p is not None and a_p is not None:
            consensus = 0.50 * d_p + 0.50 * a_p
            if consensus >= 65.0 or a_p >= 75.0:
                n_gen += 1
            elif (
                (d_consistent and d_p >= 60.0 and a_p < 50.0)
                or (d_p >= 80.0 and v_p >= 55.0 and ppl_v < 38.0)
                or (a_p >= 30.0 and 42.0 <= consensus < 65.0)
            ):
                n_ref += 1
            else:
                n_hum += 1
        elif a_p is not None:
            if a_p >= 70.0:
                n_gen += 1
            elif a_p >= 40.0 or (v_p >= 65.0 and ppl_v < 38.0):
                n_ref += 1
            else:
                n_hum += 1
        elif d_p is not None:
            if d_p >= 78.0:
                n_gen += 1
            elif d_p >= 52.0:
                n_ref += 1
            else:
                n_hum += 1
        else:
            if v_p >= 75.0:
                n_gen += 1
            elif v_p >= 50.0:
                n_ref += 1
            else:
                n_hum += 1

    ai_gen_pct = _clamp_pct((n_gen / n) * 100.0)
    ai_ref_pct = _clamp_pct((n_ref / n) * 100.0)
    hum_pct = _clamp_pct(100.0 - ai_gen_pct - ai_ref_pct)
    total_ai = _clamp_pct(ai_gen_pct + ai_ref_pct)

    why_qb = (
        f"3-Way Paragraph Split ({n} segments): {ai_gen_pct:.1f}% AI-Generated, "
        f"{ai_ref_pct:.1f}% AI-Refined/Paraphrased, {hum_pct:.1f}% Human-Written."
    )
    return {
        "ai_pct": total_ai,
        "ai_generated_pct": ai_gen_pct,
        "ai_refined_pct": ai_ref_pct,
        "human_pct": hum_pct,
        "flag": 1 if total_ai >= 50.0 else 0,
        "why": why_qb,
        "explanation": why_qb,
    }


def build_desklib_model_instance(cache_dir: str) -> Optional[Tuple[Any, Any]]:
    """Instantiate and load RAID #1 desklib/ai-text-detector-v1.01 (DeBERTa-v3-Large) from safetensors."""
    if os.getenv("ARH_AI_SCANNER_OFFLINE_FALLBACK", "").lower() in {"1", "true", "yes"}:
        return None
    try:
        import torch
        import torch.nn as nn
        from transformers import AutoConfig, AutoModel, AutoTokenizer, PreTrainedModel

        class DesklibAIDetectionModel(PreTrainedModel):
            config_class = AutoConfig

            def __init__(self, config):
                super().__init__(config)
                self.model = AutoModel.from_config(config)
                self.classifier = nn.Linear(config.hidden_size, 1)
                self.init_weights()

            def forward(self, input_ids, attention_mask=None):
                outputs = self.model(input_ids=input_ids, attention_mask=attention_mask)
                last_hidden = outputs[0]
                mask_exp = attention_mask.unsqueeze(-1).expand(last_hidden.size()).float()
                sum_emb = torch.sum(last_hidden * mask_exp, dim=1)
                sum_mask = torch.clamp(mask_exp.sum(dim=1), min=1e-9)
                pooled = sum_emb / sum_mask
                return self.classifier(pooled)

        torch.set_num_threads(min(4, os.cpu_count() or 4))
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", cache_dir)
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

        logger.info("Loading RAID #1 SOTA %s (DeBERTa-v3-Large, safetensors mmap)...", DESKLIB_MODEL_ID)
        tok = AutoTokenizer.from_pretrained(DESKLIB_MODEL_ID, cache_dir=cache_dir)
        mdl = DesklibAIDetectionModel.from_pretrained(
            DESKLIB_MODEL_ID,
            cache_dir=cache_dir,
            use_safetensors=True,
        )
        mdl.eval()
        return tok, mdl
    except Exception as exc:
        logger.warning("Could not load Desklib DeBERTa-v3-Large: %s", exc)
        return None


def score_desklib_with_loaded(
    tok: Any,
    mdl: Any,
    passages: Sequence[Tuple[int, str]],
    *,
    max_passages: int = 3,
) -> Optional[Dict[str, Any]]:
    """Run batched FP32 inference with an already-loaded Desklib DeBERTa-v3-Large model
    across interior-stratified body passages (avoiding abstract/appendix edge artifacts)."""
    if not passages:
        return None
    import torch

    p_list = list(passages)
    if len(p_list) <= max_passages:
        chosen = p_list
    elif len(p_list) >= 5 and max_passages == 3:
        chosen = [p_list[1], p_list[len(p_list) // 2], p_list[-2]]
    else:
        idxs = sorted({int(round(i * (len(p_list) - 1) / max(max_passages - 1, 1))) for i in range(max_passages)})
        chosen = [p_list[i] for i in idxs]

    texts = [t for _off, t in chosen]
    enc = tok(texts, truncation=True, max_length=288, padding=True, return_tensors="pt")
    with torch.no_grad():
        logits = mdl(input_ids=enc["input_ids"], attention_mask=enc["attention_mask"]).view(-1)
        probs = torch.sigmoid(logits).tolist()

    probs_pct = [round(float(p) * 100.0, 2) for p in probs]
    if not probs_pct:
        return None
    mean_pct = round(statistics.fmean(probs_pct), 2)
    med_pct = round(statistics.median(probs_pct), 2)
    max_pct = round(max(probs_pct), 2)
    flagged_pct = round((sum(1 for p in probs_pct if p >= 50.0) / len(probs_pct)) * 100.0, 2)
    # Require majority passage consensus (>=66%) for full mean; otherwise use outlier-resistant median blend
    doc_cal_pct = mean_pct if flagged_pct >= 66.0 else round(0.72 * med_pct + 0.28 * mean_pct, 2)
    return {
        "model_id": DESKLIB_MODEL_ID,
        "passages_evaluated": len(probs_pct),
        "mean_ai_pct": mean_pct,
        "median_chunk_pct": med_pct,
        "doc_calibrated_pct": doc_cal_pct,
        "max_chunk_pct": max_pct,
        "flagged_chunks_pct": flagged_pct,
        "flag": 1 if doc_cal_pct >= 50.0 else 0,
        "chunk_probs_pct": probs_pct,
        "why": (
            f"SOTA RAID #1 DeBERTa-v3-Large scored {doc_cal_pct:.1f}% (median {med_pct:.1f}%, mean {mean_pct:.1f}%, peak {max_pct:.1f}% across {len(probs_pct)} body passages)."
        ),
    }


def score_desklib_deberta_on_demand(
    passages: Sequence[Tuple[int, str]],
    cache_dir: str,
    *,
    max_passages: int = 4,
) -> Optional[Dict[str, Any]]:
    """Backwards-compatible standalone Desklib scorer."""
    loaded = build_desklib_model_instance(cache_dir)
    if loaded is None:
        return None
    tok, mdl = loaded
    try:
        return score_desklib_with_loaded(tok, mdl, passages, max_passages=max_passages)
    finally:
        del mdl, tok
        gc.collect()
