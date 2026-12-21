from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import DocumentFile
from backend.app.services.document_feature_service import (
    _query_downloaded_documents,
    extract_features_for_document,
)
from backend.app.services.stylometrics_service import (
    extract_linguistic_features,
    flatten_stylometric_and_ai_columns,
    is_current_feature_schema,
)

logger = logging.getLogger(__name__)

AI_SCANNER_VERSION = "1.0"
ROBERTA_MODEL_ID = "Hello-SimpleAI/chatgpt-detector-roberta"
CAUSAL_LM_MODEL_ID = "distilbert/distilgpt2"

INTERNAL_AI_CSV_COLUMNS: List[str] = [
    "internal_ai_score_pct",
    "internal_ai_band",
    "internal_ai_fp_flag",
    "internal_roberta_ai_pct",
    "internal_roberta_max_chunk_pct",
    "internal_roberta_flagged_chunks_pct",
    "internal_fast_detectgpt_ai_pct",
    "internal_fast_detectgpt_curvature",
    "internal_neural_perplexity",
    "internal_gltr_top10_pct",
    "internal_scanner_engine",
]

# Lazy singleton neural model bundle (INT8 quantized on CPU for <400 MB total RAM)
_MODEL_LOCK = threading.Lock()
_MODELS_LOADED = False
_ROBERTA_TOK: Any = None
_ROBERTA_MODEL: Any = None
_ROBERTA_AI_IDX: int = 1
_GPT2_TOK: Any = None
_GPT2_MODEL: Any = None
_NEURAL_STATUS: str = "uninitialized"

_LOCAL_SCAN_PROGRESS: Dict[str, Dict[str, Any]] = {}


def _get_redis():
    try:
        import redis

        r = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, socket_timeout=2, decode_responses=True)
        r.ping()
        return r
    except Exception:
        return None


def _save_scan_progress(job_id: str, state: Dict[str, Any]) -> None:
    _LOCAL_SCAN_PROGRESS[job_id] = dict(state)
    r = _get_redis()
    if r is not None:
        try:
            r.setex(f"arh:ai_scan_job:{job_id}", 7200, json.dumps(state))
            r.setex("arh:ai_scan_job:latest", 7200, job_id)
        except Exception:
            pass


def get_ai_scan_job_progress(job_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    r = _get_redis()
    target_id = job_id
    if r is not None:
        try:
            if not target_id:
                target_id = r.get("arh:ai_scan_job:latest")
            if target_id:
                raw = r.get(f"arh:ai_scan_job:{target_id}")
                if raw:
                    return json.loads(raw)
        except Exception:
            pass
    if target_id and target_id in _LOCAL_SCAN_PROGRESS:
        return dict(_LOCAL_SCAN_PROGRESS[target_id])
    if not target_id and _LOCAL_SCAN_PROGRESS:
        return dict(_LOCAL_SCAN_PROGRESS[list(_LOCAL_SCAN_PROGRESS.keys())[-1]])
    return None


def _sigmoid(x: float) -> float:
    x = max(-20.0, min(20.0, float(x)))
    return 1.0 / (1.0 + math.exp(-x))


def classify_internal_ai_band(score_pct: float) -> str:
    if score_pct >= 50.0:
        return "high_fp_risk"
    if score_pct >= 20.0:
        return "moderate_fp_risk"
    return "low_human_like"


def _ensure_neural_models_loaded() -> bool:
    """Lazily download (into persistent /app/datasets/hf_models_cache) and INT8-quantize
    Hello-SimpleAI/chatgpt-detector-roberta and distilbert/distilgpt2 on CPU."""
    global _MODELS_LOADED, _ROBERTA_TOK, _ROBERTA_MODEL, _ROBERTA_AI_IDX
    global _GPT2_TOK, _GPT2_MODEL, _NEURAL_STATUS

    if os.getenv("ARH_AI_SCANNER_OFFLINE_FALLBACK", "").lower() in {"1", "true", "yes"}:
        _NEURAL_STATUS = "offline_fallback"
        return False

    if _MODELS_LOADED:
        return (_ROBERTA_MODEL is not None) or (_GPT2_MODEL is not None)

    with _MODEL_LOCK:
        if _MODELS_LOADED:
            return (_ROBERTA_MODEL is not None) or (_GPT2_MODEL is not None)

        cache_dir = str((get_settings().data_dir / "hf_models_cache").resolve())
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", cache_dir)
        os.environ.setdefault("TRANSFORMERS_CACHE", cache_dir)
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

        try:
            import torch
            from transformers import (
                AutoModelForCausalLM,
                AutoModelForSequenceClassification,
                AutoTokenizer,
            )

            # Cap CPU threads so web requests & sibling apps stay responsive
            torch.set_num_threads(min(2, os.cpu_count() or 2))

            # 1. Supervised HC3 RoBERTa ChatGPT Detector
            try:
                logger.info("Loading neural AI detector model %s (cache=%s)...", ROBERTA_MODEL_ID, cache_dir)
                r_tok = AutoTokenizer.from_pretrained(ROBERTA_MODEL_ID, cache_dir=cache_dir)
                r_mod = AutoModelForSequenceClassification.from_pretrained(ROBERTA_MODEL_ID, cache_dir=cache_dir)
                r_mod.eval()
                # Identify AI/ChatGPT class index dynamically from model config
                id2lbl = {int(k): str(v).lower() for k, v in (getattr(r_mod.config, "id2label", None) or {}).items()}
                ai_idx = 1
                for k, lbl in id2lbl.items():
                    if any(w in lbl for w in ("chatgpt", "fake", "ai", "generated", "machine")):
                        ai_idx = k
                        break
                try:
                    r_mod = torch.ao.quantization.quantize_dynamic(r_mod, {torch.nn.Linear}, dtype=torch.qint8)
                except Exception as q_exc:
                    logger.warning("INT8 quantization skipped for RoBERTa: %s", q_exc)
                _ROBERTA_TOK = r_tok
                _ROBERTA_MODEL = r_mod
                _ROBERTA_AI_IDX = ai_idx
                logger.info("Loaded %s (ai_label_idx=%s, id2label=%s)", ROBERTA_MODEL_ID, ai_idx, id2lbl)
            except Exception as r_exc:
                logger.warning("Could not load %s: %s", ROBERTA_MODEL_ID, r_exc)

            # 2. Zero-Shot Causal LM (DistilGPT2) for Neural Perplexity, Fast-DetectGPT Curvature & GLTR
            try:
                logger.info("Loading causal LM %s for Fast-DetectGPT + GLTR + Perplexity...", CAUSAL_LM_MODEL_ID)
                g_tok = AutoTokenizer.from_pretrained(CAUSAL_LM_MODEL_ID, cache_dir=cache_dir)
                g_mod = AutoModelForCausalLM.from_pretrained(CAUSAL_LM_MODEL_ID, cache_dir=cache_dir)
                g_mod.eval()
                try:
                    g_mod = torch.ao.quantization.quantize_dynamic(g_mod, {torch.nn.Linear}, dtype=torch.qint8)
                except Exception as q_exc:
                    logger.warning("INT8 quantization skipped for DistilGPT2: %s", q_exc)
                _GPT2_TOK = g_tok
                _GPT2_MODEL = g_mod
                logger.info("Loaded %s successfully", CAUSAL_LM_MODEL_ID)
            except Exception as g_exc:
                logger.warning("Could not load %s: %s", CAUSAL_LM_MODEL_ID, g_exc)

            if _ROBERTA_MODEL is not None and _GPT2_MODEL is not None:
                _NEURAL_STATUS = "arh_neural_ensemble_v1"
            elif _ROBERTA_MODEL is not None:
                _NEURAL_STATUS = "arh_roberta_only_v1"
            elif _GPT2_MODEL is not None:
                _NEURAL_STATUS = "arh_fast_detectgpt_only_v1"
            else:
                _NEURAL_STATUS = "arh_statistical_fallback_v1"
        except Exception as exc:
            logger.warning("PyTorch/Transformers unavailable (%s); using statistical fallback.", exc)
            _NEURAL_STATUS = "arh_statistical_fallback_v1"
        finally:
            _MODELS_LOADED = True

        return (_ROBERTA_MODEL is not None) or (_GPT2_MODEL is not None)


def _split_stratified_passages(text: str, *, target_words: int = 260, max_chunks: int = 6) -> List[Tuple[int, str]]:
    """Split clean body prose into evenly distributed ~260-word passages spanning the entire
    document (start, middle, and late chapters) without breaking sentences mid-way."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    words = clean.split(" ")
    n = len(words)
    if n <= target_words + 60:
        return [(0, clean)]

    # Build contiguous non-overlapping ~target_words blocks
    all_blocks: List[Tuple[int, str]] = []
    step = target_words
    for start in range(0, n, step):
        seg = words[start : start + target_words]
        if len(seg) >= 60 or not all_blocks:
            all_blocks.append((start, " ".join(seg)))

    if len(all_blocks) <= max_chunks:
        return all_blocks

    # Stratified sample across document positions (skipping very first 10% if plenty of blocks to stay in body prose)
    lo = 1 if len(all_blocks) >= max_chunks + 2 else 0
    hi = len(all_blocks) - 1
    chosen_idxs = sorted({int(round(lo + i * (hi - lo) / max(max_chunks - 1, 1))) for i in range(max_chunks)})
    return [all_blocks[i] for i in chosen_idxs]


def _score_chunks_roberta(passages: Sequence[Tuple[int, str]]) -> Dict[str, Any]:
    import torch

    chunk_probs: List[float] = []
    for _offset, txt in passages:
        enc = _ROBERTA_TOK(
            txt,
            truncation=True,
            max_length=512,
            return_tensors="pt",
        )
        with torch.no_grad():
            logits = _ROBERTA_MODEL(**enc).logits
            probs = torch.softmax(logits, dim=-1)[0]
            p_ai = float(probs[_ROBERTA_AI_IDX].item())
        chunk_probs.append(round(p_ai * 100.0, 2))

    mean_pct = round(statistics.fmean(chunk_probs), 2) if chunk_probs else 0.0
    max_pct = round(max(chunk_probs), 2) if chunk_probs else 0.0
    flagged_pct = round((sum(1 for p in chunk_probs if p >= 50.0) / len(chunk_probs)) * 100.0, 2) if chunk_probs else 0.0
    return {
        "mean_ai_pct": mean_pct,
        "max_chunk_pct": max_pct,
        "flagged_chunks_pct": flagged_pct,
        "chunk_probs_pct": chunk_probs,
    }


def _score_chunks_fast_detectgpt_gltr(passages: Sequence[Tuple[int, str]]) -> Dict[str, Any]:
    """Compute exact analytical Fast-DetectGPT conditional probability curvature (Bao et al. ICLR 2024),
    true neural perplexity, and GLTR (Gehrmann et al. ACL 2019) token rank fractions using DistilGPT2."""
    import torch

    curvatures: List[float] = []
    ppls: List[float] = []
    top10_fracs: List[float] = []
    top100_fracs: List[float] = []
    top1000_fracs: List[float] = []
    gt1000_fracs: List[float] = []
    chunk_ai_pcts: List[float] = []

    for _offset, txt in passages:
        enc = _GPT2_TOK(txt, truncation=True, max_length=512, return_tensors="pt")
        input_ids = enc["input_ids"]
        if input_ids.shape[1] < 16:
            continue
        with torch.no_grad():
            logits = _GPT2_MODEL(input_ids=input_ids).logits[:, :-1, :]  # [1, T-1, V]
            labels = input_ids[:, 1:]  # [1, T-1]

            lprobs = torch.log_softmax(logits, dim=-1)
            probs = torch.exp(lprobs)

            # Observed token log-likelihoods
            ll = lprobs.gather(-1, labels.unsqueeze(-1)).squeeze(-1)  # [1, T-1]
            # Exact analytical mean & variance of log-likelihood under model distribution (Fast-DetectGPT!)
            mu_tilde = (probs * lprobs).sum(dim=-1)
            var_tilde = (probs * (lprobs ** 2)).sum(dim=-1) - (mu_tilde ** 2)
            var_tilde = torch.clamp(var_tilde, min=1e-8)

            curv = float(((ll.sum() - mu_tilde.sum()) / torch.sqrt(var_tilde.sum())).item())
            mean_nll = float((-ll.mean()).item())
            ppl = min(5000.0, math.exp(min(mean_nll, 10.0)))

            # Exact GLTR token ranks
            target_logits = logits.gather(-1, labels.unsqueeze(-1))  # [1, T-1, 1]
            ranks = (logits > target_logits).sum(dim=-1).squeeze(0)  # [T-1]
            t_len = max(int(ranks.numel()), 1)
            t10 = float((ranks < 10).sum().item()) / t_len
            t100 = float((ranks < 100).sum().item()) / t_len
            t1000 = float((ranks < 1000).sum().item()) / t_len
            gt1000 = float((ranks >= 1000).sum().item()) / t_len

            # Calibrated zero-shot AI probability combining Fast-DetectGPT curvature, GLTR Top-10, and low PPL
            # Empirically: human academic text has curv ~ -0.5..1.5, ppl ~ 35..120, top10 ~ 0.55..0.72
            # AI-generated academic text has curv ~ 2.0..6.0+, ppl ~ 10..30, top10 ~ 0.76..0.90
            z_curv = (curv - 2.15) * 0.85
            z_ppl = (32.0 - ppl) / 14.0
            z_gltr = (t10 - 0.74) * 10.0
            p_zero_shot = _sigmoid(0.55 * z_curv + 0.25 * z_ppl + 0.20 * z_gltr) * 100.0

            curvatures.append(curv)
            ppls.append(ppl)
            top10_fracs.append(t10 * 100.0)
            top100_fracs.append(t100 * 100.0)
            top1000_fracs.append(t1000 * 100.0)
            gt1000_fracs.append(gt1000 * 100.0)
            chunk_ai_pcts.append(round(p_zero_shot, 2))

    if not curvatures:
        return {
            "fast_detectgpt_ai_pct": 0.0,
            "fast_detectgpt_curvature": 0.0,
            "neural_perplexity": 0.0,
            "perplexity_burstiness_cv": 0.0,
            "gltr_top10_pct": 0.0,
            "gltr_top100_pct": 0.0,
            "gltr_top1000_pct": 0.0,
            "gltr_gt1000_pct": 0.0,
            "chunk_ai_pcts": [],
            "chunk_ppls": [],
        }

    mean_ppl = statistics.fmean(ppls)
    ppl_cv = (math.sqrt(statistics.pvariance(ppls)) / mean_ppl) if len(ppls) >= 2 and mean_ppl > 1e-6 else 0.0
    return {
        "fast_detectgpt_ai_pct": round(statistics.fmean(chunk_ai_pcts), 2),
        "fast_detectgpt_curvature": round(statistics.fmean(curvatures), 4),
        "neural_perplexity": round(mean_ppl, 2),
        "perplexity_burstiness_cv": round(ppl_cv, 4),
        "gltr_top10_pct": round(statistics.fmean(top10_fracs), 2),
        "gltr_top100_pct": round(statistics.fmean(top100_fracs), 2),
        "gltr_top1000_pct": round(statistics.fmean(top1000_fracs), 2),
        "gltr_gt1000_pct": round(statistics.fmean(gt1000_fracs), 2),
        "chunk_ai_pcts": chunk_ai_pcts,
        "chunk_ppls": [round(x, 2) for x in ppls],
    }


def explain_false_positive_drivers(
    flat_feats: Dict[str, Any],
    *,
    neural_ppl: Optional[float] = None,
    curvature: Optional[float] = None,
    gltr_top10: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Identify the concrete stylometric, Kenyan/L2 academic, and neural LM features in THIS
    document that push AI detectors toward falsely flagging pre-AI human prose."""
    drivers: List[Dict[str, Any]] = []

    def _num(key: str) -> Optional[float]:
        v = flat_feats.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    if curvature is not None and curvature >= 1.5:
        drivers.append({
            "feature": "internal_fast_detectgpt_curvature",
            "label": "High Fast-DetectGPT Probability Curvature",
            "value": round(curvature, 3),
            "severity": "high" if curvature >= 2.5 else "moderate",
            "explanation": "Token choices consistently sit near the causal LM's highest-probability peaks, a primary zero-shot AI trigger.",
        })
    if neural_ppl is not None and 0 < neural_ppl <= 38.0:
        drivers.append({
            "feature": "internal_neural_perplexity",
            "label": "Low Neural Perplexity (DistilGPT2)",
            "value": round(neural_ppl, 2),
            "severity": "high" if neural_ppl <= 26.0 else "moderate",
            "explanation": "Predictable academic phrasing yields low LM perplexity, mimicking LLM text generation.",
        })
    if gltr_top10 is not None and gltr_top10 >= 72.0:
        drivers.append({
            "feature": "internal_gltr_top10_pct",
            "label": "High GLTR Top-10 Token Predictability",
            "value": f"{round(gltr_top10, 1)}%",
            "severity": "high" if gltr_top10 >= 78.0 else "moderate",
            "explanation": "Over 72% of words fall within the LM's top-10 predicted continuations (GLTR Green zone).",
        })

    b_cv = _num("ling_burstiness_cv")
    if b_cv is not None and b_cv < 0.55:
        drivers.append({
            "feature": "ling_burstiness_cv",
            "label": "Low Sentence-Length Burstiness (CV)",
            "value": round(b_cv, 3),
            "severity": "high" if b_cv < 0.45 else "moderate",
            "explanation": "Uniform sentence lengths across chapters reduce rhythmic burstiness, strongly triggering GPTZero/Turnitin.",
        })

    form_f = _num("stylo_heylighen_formality_f")
    if form_f is not None and form_f >= 68.0:
        drivers.append({
            "feature": "stylo_heylighen_formality_f",
            "label": "Elevated Heylighen Register Formality",
            "value": round(form_f, 1),
            "severity": "high" if form_f >= 74.0 else "moderate",
            "explanation": "Impersonal, nominalized, formal thesis register closely overlaps with LLM academic style.",
        })

    ke_form = _num("ke_formulaic_thesis_phrases_per_1k")
    if ke_form is not None and ke_form >= 0.8:
        drivers.append({
            "feature": "ke_formulaic_thesis_phrases_per_1k",
            "label": "Dense Kenyan Institutional Thesis Framing",
            "value": f"{round(ke_form, 2)}/1k",
            "severity": "high" if ke_form >= 2.0 else "moderate",
            "explanation": "Canonical Kenyan university thesis templates ('the study sought to', 'the findings revealed that') lower perplexity.",
        })

    mtld = _num("stylo_mtld")
    if mtld is not None and 0 < mtld < 65.0:
        drivers.append({
            "feature": "stylo_mtld",
            "label": "Compressed Lexical Diversity (MTLD)",
            "value": round(mtld, 1),
            "severity": "high" if mtld < 50.0 else "moderate",
            "explanation": "Repeated domain terminology and lower lexical diversity (common in L2 academic theses) correlate with false positives.",
        })

    common_cov = _num("ai_common_word_coverage_ratio")
    if common_cov is not None and common_cov >= 0.58:
        drivers.append({
            "feature": "ai_common_word_coverage_ratio",
            "label": "High Common-Core Vocabulary Coverage",
            "value": f"{round(common_cov * 100.0, 1)}%",
            "severity": "moderate",
            "explanation": "Heavy reliance on high-frequency English core words lowers surprisal (Liang et al. 2023 non-native detector bias).",
        })

    passive = _num("ling_passive_voice_ratio")
    if passive is not None and passive >= 0.35:
        drivers.append({
            "feature": "ling_passive_voice_ratio",
            "label": "High Passive Voice Density",
            "value": f"{round(passive * 100.0, 1)}%",
            "severity": "moderate",
            "explanation": "Frequent academic passive constructions standardize clause structure and reduce syntactic entropy.",
        })

    disc_conn = _num("ke_discourse_connective_total_per_1k")
    if disc_conn is not None and disc_conn >= 8.0:
        drivers.append({
            "feature": "ke_discourse_connective_total_per_1k",
            "label": "Frequent Formal Discourse Transitions",
            "value": f"{round(disc_conn, 2)}/1k",
            "severity": "moderate",
            "explanation": "Dense formal transitions ('furthermore', 'moreover', 'therefore', 'consequently') are heavy LLM classifier triggers.",
        })

    # Sort high severity first
    drivers.sort(key=lambda d: (0 if d["severity"] == "high" else 1))
    return drivers[:8]


def scan_text_internal_ai(
    clean_text: str,
    *,
    stylometric_features: Optional[Dict[str, Any]] = None,
    use_neural: bool = True,
    max_chunks: int = 6,
) -> Dict[str, Any]:
    """Run the ARH Internal Neural Ensemble AI Scanner on clean academic body prose.
    Combines:
      1. Hello-SimpleAI/chatgpt-detector-roberta (supervised HC3 transformer, INT8 CPU)
      2. distilbert/distilgpt2 (zero-shot Fast-DetectGPT curvature + GLTR + neural perplexity)
      3. v4.0 stylometric/burstiness predictability index
    """
    raw = (clean_text or "").strip()
    if len(raw) < 80:
        return {
            "scanner_version": AI_SCANNER_VERSION,
            "scanner_engine": "insufficient_text",
            "internal_ai_score_pct": 0.0,
            "internal_ai_band": "low_human_like",
            "internal_ai_fp_flag": 0,
            "roberta_ai_pct": None,
            "roberta_max_chunk_pct": None,
            "roberta_flagged_chunks_pct": None,
            "fast_detectgpt_ai_pct": None,
            "fast_detectgpt_curvature": None,
            "neural_perplexity": None,
            "perplexity_burstiness_cv": None,
            "gltr_top10_pct": None,
            "gltr_top100_pct": None,
            "gltr_top1000_pct": None,
            "gltr_gt1000_pct": None,
            "stylometric_ai_pct": 0.0,
            "chunks_analyzed": 0,
            "top_flagged_passages": [],
            "false_positive_drivers": [],
        }

    feats = stylometric_features if isinstance(stylometric_features, dict) else extract_linguistic_features(raw, use_spacy=False)
    flat = flatten_stylometric_and_ai_columns(feats)
    stylo_pct = float(flat.get("ai_predictability_pct") or 0.0)

    passages = _split_stratified_passages(raw, target_words=260, max_chunks=max_chunks)
    neural_ready = _ensure_neural_models_loaded() if use_neural else False

    rob_res: Optional[Dict[str, Any]] = None
    gpt_res: Optional[Dict[str, Any]] = None

    if neural_ready and passages:
        if _ROBERTA_MODEL is not None and _ROBERTA_TOK is not None:
            try:
                rob_res = _score_chunks_roberta(passages)
            except Exception as exc:
                logger.warning("RoBERTa inference failed: %s", exc)
        if _GPT2_MODEL is not None and _GPT2_TOK is not None:
            try:
                gpt_res = _score_chunks_fast_detectgpt_gltr(passages)
            except Exception as exc:
                logger.warning("DistilGPT2 Fast-DetectGPT inference failed: %s", exc)

    # Combine ensemble cleanly based on active neural components
    if rob_res and gpt_res:
        combined = 0.55 * rob_res["mean_ai_pct"] + 0.35 * gpt_res["fast_detectgpt_ai_pct"] + 0.10 * stylo_pct
        engine = "arh_neural_ensemble_v1 (RoBERTa-HC3 + DistilGPT2-FastDetectGPT/GLTR)"
    elif rob_res:
        combined = 0.80 * rob_res["mean_ai_pct"] + 0.20 * stylo_pct
        engine = "arh_roberta_hc3_v1"
    elif gpt_res:
        combined = 0.75 * gpt_res["fast_detectgpt_ai_pct"] + 0.25 * stylo_pct
        engine = "arh_fast_detectgpt_gltr_v1"
    else:
        combined = stylo_pct
        engine = "arh_statistical_fallback_v1"

    combined_pct = round(max(0.0, min(100.0, combined)), 2)
    band = classify_internal_ai_band(combined_pct)

    # Build top highlighted passages sorted by chunk AI score descending
    chunk_rows: List[Dict[str, Any]] = []
    for idx, (word_off, ptxt) in enumerate(passages):
        r_p = rob_res["chunk_probs_pct"][idx] if (rob_res and idx < len(rob_res["chunk_probs_pct"])) else None
        g_p = gpt_res["chunk_ai_pcts"][idx] if (gpt_res and idx < len(gpt_res["chunk_ai_pcts"])) else None
        g_ppl = gpt_res["chunk_ppls"][idx] if (gpt_res and idx < len(gpt_res["chunk_ppls"])) else None
        if r_p is not None and g_p is not None:
            c_score = round(0.60 * r_p + 0.40 * g_p, 2)
        elif r_p is not None:
            c_score = r_p
        elif g_p is not None:
            c_score = g_p
        else:
            c_score = combined_pct
        chunk_rows.append(
            {
                "chunk_index": idx + 1,
                "word_offset": word_off,
                "chunk_ai_pct": c_score,
                "roberta_pct": r_p,
                "fast_detectgpt_pct": g_p,
                "neural_perplexity": g_ppl,
                "excerpt_preview": ptxt[:420] + ("..." if len(ptxt) > 420 else ""),
            }
        )
    chunk_rows.sort(key=lambda x: x["chunk_ai_pct"], reverse=True)

    fp_drivers = explain_false_positive_drivers(
        flat,
        neural_ppl=gpt_res["neural_perplexity"] if gpt_res else None,
        curvature=gpt_res["fast_detectgpt_curvature"] if gpt_res else None,
        gltr_top10=gpt_res["gltr_top10_pct"] if gpt_res else None,
    )

    return {
        "scanner_version": AI_SCANNER_VERSION,
        "scanner_engine": engine,
        "models_used": {
            "supervised_classifier": ROBERTA_MODEL_ID if rob_res else None,
            "zero_shot_causal_lm": CAUSAL_LM_MODEL_ID if gpt_res else None,
        },
        "internal_ai_score_pct": combined_pct,
        "internal_ai_band": band,
        "internal_ai_fp_flag": 1 if combined_pct >= 50.0 else 0,
        "roberta_ai_pct": rob_res["mean_ai_pct"] if rob_res else None,
        "roberta_max_chunk_pct": rob_res["max_chunk_pct"] if rob_res else None,
        "roberta_flagged_chunks_pct": rob_res["flagged_chunks_pct"] if rob_res else None,
        "fast_detectgpt_ai_pct": gpt_res["fast_detectgpt_ai_pct"] if gpt_res else None,
        "fast_detectgpt_curvature": gpt_res["fast_detectgpt_curvature"] if gpt_res else None,
        "neural_perplexity": gpt_res["neural_perplexity"] if gpt_res else None,
        "perplexity_burstiness_cv": gpt_res["perplexity_burstiness_cv"] if gpt_res else None,
        "gltr_top10_pct": gpt_res["gltr_top10_pct"] if gpt_res else None,
        "gltr_top100_pct": gpt_res["gltr_top100_pct"] if gpt_res else None,
        "gltr_top1000_pct": gpt_res["gltr_top1000_pct"] if gpt_res else None,
        "gltr_gt1000_pct": gpt_res["gltr_gt1000_pct"] if gpt_res else None,
        "stylometric_ai_pct": round(stylo_pct, 2),
        "chunks_analyzed": len(passages),
        "top_flagged_passages": chunk_rows[:4],
        "false_positive_drivers": fp_drivers,
    }


def flatten_internal_ai_columns(doc: DocumentFile) -> Dict[str, Any]:
    scan = doc.internal_ai_scan_json if isinstance(doc.internal_ai_scan_json, dict) else {}
    if doc.internal_ai_score_pct is None and not scan:
        return {col: "" for col in INTERNAL_AI_CSV_COLUMNS}
    score = doc.internal_ai_score_pct if doc.internal_ai_score_pct is not None else scan.get("internal_ai_score_pct", "")
    band = doc.internal_ai_band or scan.get("internal_ai_band", "")
    return {
        "internal_ai_score_pct": score,
        "internal_ai_band": band,
        "internal_ai_fp_flag": scan.get("internal_ai_fp_flag", (1 if isinstance(score, (int, float)) and score >= 50.0 else 0)),
        "internal_roberta_ai_pct": scan.get("roberta_ai_pct", "") if scan.get("roberta_ai_pct") is not None else "",
        "internal_roberta_max_chunk_pct": scan.get("roberta_max_chunk_pct", "") if scan.get("roberta_max_chunk_pct") is not None else "",
        "internal_roberta_flagged_chunks_pct": scan.get("roberta_flagged_chunks_pct", "") if scan.get("roberta_flagged_chunks_pct") is not None else "",
        "internal_fast_detectgpt_ai_pct": scan.get("fast_detectgpt_ai_pct", "") if scan.get("fast_detectgpt_ai_pct") is not None else "",
        "internal_fast_detectgpt_curvature": scan.get("fast_detectgpt_curvature", "") if scan.get("fast_detectgpt_curvature") is not None else "",
        "internal_neural_perplexity": scan.get("neural_perplexity", "") if scan.get("neural_perplexity") is not None else "",
        "internal_gltr_top10_pct": scan.get("gltr_top10_pct", "") if scan.get("gltr_top10_pct") is not None else "",
        "internal_scanner_engine": scan.get("scanner_engine", ""),
    }


def scan_document_internal_ai(
    db: Session,
    doc: DocumentFile,
    *,
    force_rescan: bool = False,
    use_neural: bool = True,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Ensure clean View A text & v4.0 features exist for `doc`, then run the ARH Internal
    Neural Ensemble AI Scanner and persist results to DocumentFile."""
    if (
        not force_rescan
        and doc.internal_ai_score_pct is not None
        and isinstance(doc.internal_ai_scan_json, dict)
        and doc.internal_ai_scan_json.get("scanner_version") == AI_SCANNER_VERSION
    ):
        return True, "cached", doc.internal_ai_scan_json

    # Ensure v4.0 features & clean View A text exist first
    if not is_current_feature_schema(doc.stylometric_features) or not (doc.view_a_path and Path(doc.view_a_path).is_file()):
        ok_f, code_f = extract_features_for_document(db, doc, force_reextract=False, use_spacy=True)
        if not ok_f:
            return False, code_f, None

    clean_text = ""
    if doc.view_a_path and Path(doc.view_a_path).is_file():
        clean_text = Path(doc.view_a_path).read_text(encoding="utf-8", errors="replace").strip()
    elif doc.extracted_text_path and Path(doc.extracted_text_path).is_file():
        clean_text = Path(doc.extracted_text_path).read_text(encoding="utf-8", errors="replace").strip()

    if len(clean_text) < 80:
        return False, "empty_text", None

    res = scan_text_internal_ai(
        clean_text,
        stylometric_features=doc.stylometric_features,
        use_neural=use_neural,
        max_chunks=6,
    )
    doc.internal_ai_score_pct = float(res["internal_ai_score_pct"])
    doc.internal_ai_band = str(res["internal_ai_band"])
    doc.internal_ai_scan_json = res
    doc.internal_ai_scanned_at = datetime.now(timezone.utc)
    return True, "scanned", res


def run_bulk_internal_ai_scan(
    *,
    job_id: Optional[str] = None,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[List[int]] = None,
    included_only: bool = False,
    force_rescan: bool = False,
    use_neural: bool = True,
) -> Dict[str, Any]:
    """Run the Internal Neural Ensemble AI Scanner across all matching downloaded documents
    with live Redis progress tracking and memory-safe single-process execution."""
    jid = job_id or f"aiscan_{uuid.uuid4().hex[:12]}"
    t0 = time.monotonic()
    started_iso = datetime.now(timezone.utc).isoformat()

    with SessionLocal() as db:
        q = _query_downloaded_documents(
            db,
            repository_id=repository_id,
            campaign_id=campaign_id,
            document_ids=document_ids,
            included_only=included_only,
        )
        doc_ids = [row[0] for row in q.with_entities(DocumentFile.id).order_by(DocumentFile.id.asc()).all()]

        state: Dict[str, Any] = {
            "job_id": jid,
            "status": "running",
            "total": len(doc_ids),
            "processed": 0,
            "scanned": 0,
            "skipped_cached": 0,
            "failed": 0,
            "high_fp_count": 0,
            "moderate_fp_count": 0,
            "low_count": 0,
            "current_file": "Loading neural AI detector models (RoBERTa-HC3 + DistilGPT2)...",
            "scanner_engine": _NEURAL_STATUS,
            "started_at": started_iso,
            "updated_at": started_iso,
            "completed_at": None,
            "elapsed_seconds": 0.0,
        }
        _save_scan_progress(jid, state)

        if use_neural:
            _ensure_neural_models_loaded()
            state["scanner_engine"] = _NEURAL_STATUS
            _save_scan_progress(jid, state)

        for idx, did in enumerate(doc_ids, start=1):
            doc = db.get(DocumentFile, did)
            if not doc:
                continue
            state["current_file"] = doc.original_filename or f"DOC_{did:06d}"
            ok, code, res = scan_document_internal_ai(
                db,
                doc,
                force_rescan=force_rescan,
                use_neural=use_neural,
            )
            if ok and code == "cached":
                state["skipped_cached"] += 1
            elif ok:
                state["scanned"] += 1
            else:
                state["failed"] += 1

            if ok and res:
                band = res.get("internal_ai_band")
                if band == "high_fp_risk":
                    state["high_fp_count"] += 1
                elif band == "moderate_fp_risk":
                    state["moderate_fp_count"] += 1
                else:
                    state["low_count"] += 1

            state["processed"] = idx
            state["elapsed_seconds"] = round(time.monotonic() - t0, 2)
            state["updated_at"] = datetime.now(timezone.utc).isoformat()

            if idx % 5 == 0 or idx == len(doc_ids):
                db.commit()
                _save_scan_progress(jid, state)

        state["status"] = "completed"
        state["current_file"] = ""
        state["elapsed_seconds"] = round(time.monotonic() - t0, 2)
        state["completed_at"] = datetime.now(timezone.utc).isoformat()
        state["updated_at"] = state["completed_at"]
        _save_scan_progress(jid, state)
        return state
