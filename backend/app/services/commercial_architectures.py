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
    # 2. DrillBit-Style Open-Source Equivalent (4-Pillar Multi-Signal Neural + Stylometric + N-Gram Ensemble)
    "drillbit_style_ai_pct",
    "drillbit_style_flag",
    "drillbit_style_pillar_transformer_pct",
    "drillbit_style_pillar_ppl_burst_pct",
    "drillbit_style_pillar_stylometry_pct",
    "drillbit_style_pillar_ngram_cohesion_pct",
    "drillbit_style_why",
    # 3. GPTZero-Style Open-Source Equivalent (Per-Segment Perplexity Burstiness + Deep Transformer 3-Class)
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
    # 5. Optional On-Demand SOTA Benchmark (desklib/ai-text-detector-v1.01 DeBERTa-v3-Large, #1 on RAID)
    "desklib_deberta_ai_pct",
    "desklib_deberta_flag",
    "desklib_deberta_max_chunk_pct",
    "desklib_deberta_flagged_chunks_pct",
]


def _clamp_pct(v: float) -> float:
    return round(max(0.0, min(100.0, float(v))), 2)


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
    max_windows: int = 16,
) -> List[Dict[str, Any]]:
    """Construct overlapping ~250-word sliding windows with 50% stride (~125 words) over sentences,
    replicating Turnitin AIW-2's overlapping sliding-window segmentation.
    For very long theses, selects evenly distributed overlapping pairs across the document body."""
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
        # Advance start by stride_words (50% overlap!)
        adv = start
        moved = 0
        while adv < end and moved < stride_words:
            moved += int(sentences[adv]["word_count"])
            adv += 1
        start = max(start + 1, adv)

    if len(all_windows) <= max_windows:
        return all_windows

    # Keep overlapping pairs stratified across early, middle, and late chapters so sentences
    # still have multi-window overlap even on 30,000-word doctoral dissertations!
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
    sentence_threshold: float = 0.70,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of Turnitin AIW-2:
      1. 300-word minimum stability rule (<300 words -> INCONCLUSIVE_UNDER_300W)
      2. Overlapping ~250-word sliding windows (50% stride) scored by modern LLM RoBERTa classifier
      3. Overlap-weighted sentence-level aggregation across all windows containing each sentence
      4. Document score = % of evaluated words in sentences with aggregated P(AI) >= 0.70
      5. Operational <20% asterisk suppression rule (1-19.9% => SUPPRESSED_UNDER_20_ASTERISK, >=20% => FLAGGED)."""
    sentences = split_sentences_with_words(text)
    total_doc_words = sum(int(s["word_count"]) for s in sentences)
    windows = build_overlapping_sentence_windows(sentences, target_words=250, stride_words=125, max_windows=16)

    if not windows:
        return {
            "coverage_pct": 0.0,
            "operational_flag": 0,
            "status": "INCONCLUSIVE_UNDER_300W",
            "total_doc_words": total_doc_words,
            "evaluated_words": 0,
            "flagged_words": 0,
            "evaluated_sentences": 0,
            "flagged_sentences": 0,
            "windows_evaluated": 0,
            "mean_window_prob_pct": 0.0,
            "sentence_probs": {},
            "highlighted_sentences": [],
            "why": "Document has insufficient extractable prose for sliding-window evaluation.",
        }

    # Score every overlapping sliding window (0.0 to 1.0)
    if score_windows_fn is not None:
        win_probs = score_windows_fn([w["text"] for w in windows])
    else:
        # Offline/statistical fallback when neural models disabled (e.g. unit tests)
        p_fb = max(0.0, min(1.0, float(fallback_ai_pct) / 100.0))
        win_probs = [p_fb for _ in windows]

    # Overlap-weighted sentence aggregation (exact Turnitin whitepaper rule!)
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
            f"across {len(windows)} sliding windows."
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
    rob_v1_pct: Optional[float],
    rob_oa_pct: Optional[float],
    lm_res: Optional[Dict[str, Any]],
    stylo_pct: float,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of DrillBit AI Detector:
    4-pillar hybrid ensemble combining (1) Transformer segment signals, (2) Perplexity & Burstiness,
    (3) Stylometric uniformity, and (4) N-gram density & semantic/lexical coherence."""
    # Pillar 1: Transformer classification (45%)
    if rob_v1_pct is not None and rob_oa_pct is not None:
        p_trans = 0.72 * rob_v1_pct + 0.28 * rob_oa_pct
    elif rob_v1_pct is not None:
        p_trans = rob_v1_pct
    else:
        p_trans = stylo_pct

    # Pillar 2: Perplexity & Burstiness (25%)
    b_cv = _num(flat_feats, "ling_burstiness_cv", 0.58) or 0.58
    burst_ai = _clamp_pct((0.72 - b_cv) / 0.42 * 100.0)
    if lm_res and lm_res.get("neural_perplexity") is not None:
        ppl = float(lm_res["neural_perplexity"])
        ppl_ai = _clamp_pct((85.0 - ppl) / 60.0 * 100.0)
        p_ppl_burst = 0.55 * ppl_ai + 0.45 * burst_ai
    else:
        p_ppl_burst = 0.50 * stylo_pct + 0.50 * burst_ai

    # Pillar 3: Stylometric Uniformity (18%): formality, low punct entropy, passive voice, low MTLD
    form_f = _num(flat_feats, "stylo_heylighen_formality_f", 68.0) or 68.0
    p_ent = _num(flat_feats, "ling_punctuation_entropy", 1.85) or 1.85
    mtld = _num(flat_feats, "stylo_mtld", 72.0) or 72.0
    passive = _num(flat_feats, "ling_passive_voice_ratio", 0.28) or 0.28
    form_s = _clamp_pct((form_f - 55.0) / 25.0 * 100.0)
    pent_s = _clamp_pct((2.3 - p_ent) / 1.3 * 100.0)
    mtld_s = _clamp_pct((95.0 - mtld) / 65.0 * 100.0)
    pass_s = _clamp_pct((passive - 0.12) / 0.35 * 100.0)
    p_stylo = 0.35 * form_s + 0.25 * pent_s + 0.25 * mtld_s + 0.15 * pass_s

    # Pillar 4: N-gram Repetition & Adjacent-Sentence Cohesion (12%)
    ng_rep = _num(flat_feats, "ai_ngram_repetition_rate", 0.20) or 0.20
    adj_coh = _num(flat_feats, "ling_adjacent_sent_lexical_overlap", 0.16) or 0.16
    p_ngram_coh = 0.55 * _clamp_pct(ng_rep / 0.45 * 100.0) + 0.45 * _clamp_pct(adj_coh / 0.32 * 100.0)

    total = _clamp_pct(0.45 * p_trans + 0.25 * p_ppl_burst + 0.18 * p_stylo + 0.12 * p_ngram_coh)
    flag = 1 if total >= 20.0 else 0
    why_txt = (
        f"Multi-signal hybrid score {total:.1f}% ({'FLAGGED >=20%' if flag else 'Clear <20%'}): "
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
    rob_v1_pct: Optional[float],
    rob_acad_pct: Optional[float],
    lm_res: Optional[Dict[str, Any]],
    turnitin_res: Optional[Dict[str, Any]],
    stylo_pct: float,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of GPTZero:
    Combines per-segment neural perplexity, true Perplexity Burstiness (SD across segments),
    GLTR Top-10 predictability, and deep transformer sentence/document probability to yield
    GPTZero's 3-class verdict ('Human', 'Mixed', 'AI') and % flagged sentences."""
    chunk_ppls = (lm_res.get("chunk_ppls") or []) if lm_res else []
    ppl_sd = round(statistics.stdev(chunk_ppls), 2) if len(chunk_ppls) >= 2 else 0.0
    ppl_mean = float(lm_res["neural_perplexity"]) if (lm_res and lm_res.get("neural_perplexity")) else 62.0
    gltr10 = float(lm_res["gltr_top10_pct"]) if (lm_res and lm_res.get("gltr_top10_pct")) else 60.0

    # True perplexity burstiness score (low SD => uniform/AI-like; high SD => bursty/human!)
    ppl_burst_ai = _clamp_pct((28.0 - ppl_sd) / 26.0 * 100.0) if len(chunk_ppls) >= 2 else _clamp_pct(stylo_pct)
    ppl_low_ai = _clamp_pct((80.0 - ppl_mean) / 55.0 * 100.0)
    gltr_ai = _clamp_pct((gltr10 - 52.0) / 28.0 * 100.0)

    if rob_v1_pct is not None:
        deep_cls = (0.78 * rob_v1_pct + 0.22 * rob_acad_pct) if rob_acad_pct is not None else rob_v1_pct
        ai_pct = _clamp_pct(0.55 * deep_cls + 0.18 * ppl_low_ai + 0.15 * ppl_burst_ai + 0.12 * gltr_ai)
    else:
        ai_pct = _clamp_pct(0.55 * stylo_pct + 0.45 * ppl_burst_ai)

    if ai_pct >= 65.0:
        cls_label = "AI"
    elif ai_pct >= 25.0:
        cls_label = "Mixed"
    else:
        cls_label = "Human"

    # % of sentences flagged (>=0.50 from overlapping sliding-window sentence probs)
    sent_probs = (turnitin_res or {}).get("sentence_probs") or {}
    if sent_probs:
        flagged_s = sum(1 for p in sent_probs.values() if p >= 0.50)
        flagged_sent_pct = _clamp_pct((flagged_s / len(sent_probs)) * 100.0)
    else:
        flagged_sent_pct = ai_pct

    why_gz = (
        f"3-Class Verdict: {cls_label} ({ai_pct:.1f}% AI, {flagged_sent_pct:.1f}% sentences flagged). "
        f"Mean Perplexity={ppl_mean:.1f}, Perplexity Burstiness SD={ppl_sd:.1f} "
        f"({'uniform/low burstiness' if ppl_sd < 12 else 'varied human burstiness'})."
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
    rob_v1_chunks: Optional[Sequence[float]],
    lm_res: Optional[Dict[str, Any]],
    fallback_pct: float = 0.0,
) -> Dict[str, Any]:
    """Open-Source Architectural Replication of QuillBot AI Detector:
    Granular paragraph/segment 3-way classification separating:
      - AI-Generated (high supervised classifier + low perplexity/AI zero-shot LM signal)
      - AI-Refined / Paraphrased (high supervised classifier DESPITE human-like zero-shot perplexity —
        the exact false-positive zone where formal Kenyan theses are mislabelled as AI-refined!)
      - Human-Written (low supervised classifier)."""
    chunks = list(rob_v1_chunks or [])
    if not chunks:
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

    fd_chunks = (lm_res.get("chunk_fd_pcts") or []) if lm_res else []
    bino_chunks = (lm_res.get("chunk_bino_pcts") or []) if lm_res else []
    ppl_chunks = (lm_res.get("chunk_ppls") or []) if lm_res else []

    n = len(chunks)
    n_gen = 0
    n_ref = 0
    n_hum = 0

    for i, r_pct in enumerate(chunks):
        fd_p = fd_chunks[i] if i < len(fd_chunks) else 0.0
        bi_p = bino_chunks[i] if i < len(bino_chunks) else 0.0
        ppl_v = ppl_chunks[i] if i < len(ppl_chunks) else 65.0

        if r_pct >= 60.0:
            # Cross-check with zero-shot LM: raw AI has low PPL / high Fast-DetectGPT or Binoculars;
            # formal/edited human text has high supervised score but higher PPL => AI-Refined zone!
            if fd_p >= 32.0 or bi_p >= 55.0 or ppl_v < 46.0:
                n_gen += 1
            else:
                n_ref += 1
        elif r_pct >= 35.0 and (fd_p >= 40.0 or bi_p >= 60.0):
            n_ref += 1
        else:
            n_hum += 1

    ai_gen_pct = _clamp_pct((n_gen / n) * 100.0)
    ai_ref_pct = _clamp_pct((n_ref / n) * 100.0)
    hum_pct = _clamp_pct(100.0 - ai_gen_pct - ai_ref_pct)
    total_ai = _clamp_pct(ai_gen_pct + ai_ref_pct)

    why_qb = (
        f"3-Way Paragraph Split ({n} segments): {ai_gen_pct:.1f}% AI-Generated, "
        f"{ai_ref_pct:.1f}% AI-Refined/Paraphrased (supervised flag despite human-like perplexity), "
        f"{hum_pct:.1f}% Human-Written."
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


def score_desklib_deberta_on_demand(
    passages: Sequence[Tuple[int, str]],
    cache_dir: str,
    *,
    max_passages: int = 4,
) -> Optional[Dict[str, Any]]:
    """On-demand SOTA inference using desklib/ai-text-detector-v1.01 (DeBERTa-v3-Large, #1 on RAID).
    Uses official DesklibAIDetectionModel (attention-mask Mean Pooling + Linear(1024, 1) + Sigmoid)
    from native safetensors and immediately releases RAM with gc.collect() after scoring."""
    if os.getenv("ARH_AI_SCANNER_OFFLINE_FALLBACK", "").lower() in {"1", "true", "yes"}:
        return None
    if not passages:
        return None

    tok = None
    mdl = None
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

        torch.set_num_threads(min(2, os.cpu_count() or 2))
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", cache_dir)
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

        logger.info("Loading on-demand SOTA %s (DeBERTa-v3-Large)...", DESKLIB_MODEL_ID)
        tok = AutoTokenizer.from_pretrained(DESKLIB_MODEL_ID, cache_dir=cache_dir)
        mdl = DesklibAIDetectionModel.from_pretrained(
            DESKLIB_MODEL_ID,
            cache_dir=cache_dir,
            use_safetensors=True,
        )
        mdl.eval()

        chosen = list(passages[:max_passages])
        probs_pct: List[float] = []
        for _off, txt in chosen:
            enc = tok(txt, truncation=True, max_length=512, padding=True, return_tensors="pt")
            with torch.no_grad():
                logits = mdl(input_ids=enc["input_ids"], attention_mask=enc["attention_mask"])
                p_ai = float(torch.sigmoid(logits.view(-1)[0]).item())
            probs_pct.append(round(p_ai * 100.0, 2))

        if not probs_pct:
            return None
        mean_pct = round(statistics.fmean(probs_pct), 2)
        max_pct = round(max(probs_pct), 2)
        return {
            "model_id": DESKLIB_MODEL_ID,
            "mean_ai_pct": mean_pct,
            "max_chunk_pct": max_pct,
            "flag": 1 if mean_pct >= 50.0 else 0,
            "chunk_probs_pct": probs_pct,
            "why": (
                f"SOTA RAID #1 DeBERTa-v3-Large scored {mean_pct:.1f}% (peak passage {max_pct:.1f}% across {len(probs_pct)} passages)."
            ),
        }
    except Exception as exc:
        logger.warning("On-demand Desklib DeBERTa-v3-Large failed: %s", exc)
        return None
    finally:
        del mdl, tok
        gc.collect()
