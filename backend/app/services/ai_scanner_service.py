from __future__ import annotations

import gc
import json
import logging
import math
import os
import re
import statistics
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import DocumentFile
from backend.app.services.commercial_architectures import (
    COMMERCIAL_REPLICATION_CSV_COLUMNS,
    DESKLIB_MODEL_ID,
    _platt_calibrate_general_pct,
    build_desklib_model_instance,
    compute_drillbit_style_replication,
    compute_gptzero_style_replication,
    compute_quillbot_style_replication,
    compute_turnitin_style_replication,
    score_desklib_deberta_on_demand,
    score_desklib_with_loaded,
)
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

AI_SCANNER_VERSION = "3.0"

# 6-Detector Open-Source Local Suite (all native safetensors, ungated, exact FP32 on CPU)
ROBERTA_AI_V1_MODEL_ID = "fakespot-ai/roberta-base-ai-text-detection-v1"
ROBERTA_OPENAI_MODEL_ID = "roberta-base-openai-detector"
ROBERTA_ACADEMIC_MODEL_ID = "andreas122001/roberta-academic-detector"
PERFORMER_LM_MODEL_ID = "distilbert/distilgpt2"
OBSERVER_LM_MODEL_ID = "gpt2"

# Backwards-compatible aliases
ROBERTA_MODEL_ID = ROBERTA_AI_V1_MODEL_ID
CAUSAL_LM_MODEL_ID = PERFORMER_LM_MODEL_ID

# Dedicated CSV columns for ALL 6 Open-Source Neural Detectors + Stylometric Baseline +
# ALL 4 Commercial-Style Architectural Replications + On-Demand Desklib DeBERTa-v3-Large +
# Per-Detector Sub-Features/Explanations + ALL 25 Per-Document Signed Feature Attributions (SHAP / Corpus Z).
FEATURE_ATTRIBUTION_CSV_COLUMNS: List[str] = [
    "attr_internal_neural_perplexity",
    "attr_internal_perplexity_burstiness_cv",
    "attr_internal_fast_detectgpt_curvature",
    "attr_internal_binoculars_ratio",
    "attr_internal_detect_lrr_score",
    "attr_internal_gltr_top10_pct",
    "attr_ling_burstiness_cv",
    "attr_ling_burstiness_fano_factor",
    "attr_stylo_avg_sentence_length",
    "attr_stylo_mtld",
    "attr_stylo_mattr",
    "attr_stylo_yules_k",
    "attr_ling_punctuation_entropy",
    "attr_stylo_heylighen_formality_f",
    "attr_ling_passive_voice_ratio",
    "attr_ling_mean_dependency_distance",
    "attr_ling_mean_parse_tree_depth",
    "attr_ling_discourse_markers_per_1k",
    "attr_stylo_nominalization_ratio",
    "attr_ling_hedge_density_per_1k",
    "attr_ai_ngram_repetition_rate",
    "attr_ling_adjacent_sent_lexical_overlap",
    "attr_ke_formulaic_thesis_phrases_per_1k",
    "attr_ke_british_spelling_per_1k",
    "attr_ling_flesch_kincaid_grade",
]

INTERNAL_AI_CSV_COLUMNS: List[str] = [
    # Ensemble summary
    "internal_ai_score_pct",
    "internal_ai_band",
    "internal_ai_fp_flag",
    "internal_chunks_analyzed",
    "internal_score_explanation_summary",
    # Detector 1: Supervised Modern LLM Classifier (fakespot-ai/roberta-base-ai-text-detection-v1)
    "internal_roberta_ai_pct",
    "internal_roberta_max_chunk_pct",
    "internal_roberta_min_chunk_pct",
    "internal_roberta_chunk_sd",
    "internal_roberta_flagged_chunks_pct",
    "internal_roberta_ai_flag",
    "internal_roberta_ai_why",
    # Detector 2: Supervised OpenAI Baseline (roberta-base-openai-detector)
    "internal_roberta_openai_pct",
    "internal_roberta_openai_max_chunk_pct",
    "internal_roberta_openai_flagged_chunks_pct",
    "internal_roberta_openai_flag",
    "internal_roberta_openai_why",
    # Detector 3: Supervised Academic-Domain Classifier (andreas122001/roberta-academic-detector)
    "internal_roberta_academic_pct",
    "internal_roberta_academic_max_chunk_pct",
    "internal_roberta_academic_flagged_chunks_pct",
    "internal_roberta_academic_flag",
    "internal_roberta_academic_why",
    # Detector 4: Zero-Shot Fast-DetectGPT (Bao et al., ICLR 2024 on DistilGPT2)
    "internal_fast_detectgpt_ai_pct",
    "internal_fast_detectgpt_curvature",
    "internal_fast_detectgpt_flag",
    "internal_fast_detectgpt_why",
    # Detector 5: Zero-Shot Binoculars-Lite (Hans et al., ICML 2024 on GPT-2 / DistilGPT2)
    "internal_binoculars_ai_pct",
    "internal_binoculars_ratio",
    "internal_observer_perplexity",
    "internal_binoculars_flag",
    "internal_binoculars_why",
    # Detector 6: Zero-Shot DetectLRR (Su et al., EMNLP 2023) + GLTR + Neural Perplexity Stats
    "internal_detect_lrr_ai_pct",
    "internal_detect_lrr_score",
    "internal_detect_lrr_flag",
    "internal_detect_lrr_why",
    "internal_neural_perplexity",
    "internal_perplexity_min",
    "internal_perplexity_max",
    "internal_perplexity_sd",
    "internal_perplexity_burstiness_cv",
    "internal_gltr_top10_pct",
    "internal_gltr_top100_pct",
    "internal_gltr_top1000_pct",
    "internal_gltr_gt1000_pct",
    # Detector 7: Transparent Stylometric Baseline
    "internal_stylometric_ai_pct",
    "internal_stylometric_flag",
    "internal_stylometric_why",
    # Qualitative per-document feature levels & bidirectional explainability summaries
    "explain_perplexity_level",
    "explain_burstiness_level",
    "explain_lexical_diversity_level",
    "explain_formality_level",
    "explain_syntactic_complexity_level",
    "explain_kenyan_framing_level",
    "explain_top_ai_pushing_features",
    "explain_top_human_pulling_features",
    "explain_attribution_source",
    "explain_oof_fp_prob_pct",
    "internal_scanner_engine",
] + list(COMMERCIAL_REPLICATION_CSV_COLUMNS) + list(FEATURE_ATTRIBUTION_CSV_COLUMNS)

# Resident safetensors mmap LRU model cache: keeps all 6 safetensors models resident in the
# single stage-locked AI scanner worker, eliminating per-document disk reloads (~2.5x speedup).
_MODEL_LOCK = threading.Lock()
_MAX_RESIDENT_MODELS = 6
_MODEL_LRU: "OrderedDict[str, Tuple[Any, Any, Dict[str, Any]]]" = OrderedDict()

_LOCAL_SCAN_PROGRESS: Dict[str, Dict[str, Any]] = {}
_LOCAL_SCAN_CANCEL: set[str] = set()


def _is_scan_cancelled(job_id: str) -> bool:
    if job_id in _LOCAL_SCAN_CANCEL or "__ALL__" in _LOCAL_SCAN_CANCEL:
        return True
    r = _get_redis()
    if r is not None:
        try:
            if r.get(f"arh:ai_scan_cancel:{job_id}") or r.get("arh:ai_scan_cancel:__ALL__"):
                return True
        except Exception:
            pass
    return False


def _clear_scan_cancel(job_id: str) -> None:
    _LOCAL_SCAN_CANCEL.discard(job_id)
    _LOCAL_SCAN_CANCEL.discard("__ALL__")
    r = _get_redis()
    if r is not None:
        try:
            r.delete(f"arh:ai_scan_cancel:{job_id}", "arh:ai_scan_cancel:__ALL__")
        except Exception:
            pass


def request_cancel_ai_scan(job_id: Optional[str] = None) -> Dict[str, Any]:
    """Signal any active Internal AI Scanner job to stop cleanly after the current document
    while preserving all documents already scanned and saved to PostgreSQL."""
    from backend.app.services.background_pipeline_service import mark_stage_desired

    latest = get_ai_scan_job_progress(job_id)
    target_id = job_id or (latest.get("job_id") if latest else None)
    _LOCAL_SCAN_CANCEL.add("__ALL__")
    if target_id:
        _LOCAL_SCAN_CANCEL.add(target_id)
    r = _get_redis()
    if r is not None:
        try:
            r.setex("arh:ai_scan_cancel:__ALL__", 600, "1")
            if target_id:
                r.setex(f"arh:ai_scan_cancel:{target_id}", 600, "1")
        except Exception:
            pass
    # Also turn off desired_running & auto_ai_scan so Beat watchdog respects Stop
    mark_stage_desired("ai", desired_running=False, disable_auto=True)
    if latest and latest.get("status") in {"running", "queued"}:
        latest["status"] = "stopping"
        latest["current_file"] = "Stopping cleanly after current document (completed docs preserved)..."
        latest["updated_at"] = datetime.now(timezone.utc).isoformat()
        if target_id:
            _save_scan_progress(target_id, latest)
    return {
        "status": "stopping",
        "job_id": target_id,
        "processed_so_far": (latest or {}).get("processed", 0),
        "scanned_so_far": (latest or {}).get("scanned", 0),
        "message": "Stop signal sent. Already-scanned documents remain saved in PostgreSQL, a CSV backup will be written, and background auto-scanning has been paused until you click Start or re-enable it.",
    }


def save_scan_snapshot_csv(
    db: Session,
    *,
    job_id: Optional[str] = None,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    included_only: bool = False,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist a complete 289-column Master CSV snapshot to /app/datasets/saved_scans/
    so completed or partially stopped scans are durably stored on disk and downloadable anytime."""
    from backend.app.services.document_feature_service import iter_thesis_features_csv

    settings = get_settings()
    snap_dir = settings.data_dir / "saved_scans"
    snap_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    tag = re.sub(r"[^A-Za-z0-9_-]+", "_", (label or job_id or "corpus_snapshot").strip())[:48]
    fname = f"thesis_ai_scan_{ts}_{tag}.csv"
    out_path = snap_dir / fname

    row_count = 0
    with out_path.open("wb") as fh:
        for idx, chunk in enumerate(
            iter_thesis_features_csv(
                db,
                repository_id=repository_id,
                campaign_id=campaign_id,
                included_only=included_only,
                include_internal_ai=True,
            )
        ):
            fh.write(chunk)
            if idx > 0:
                row_count += 1

    size_bytes = out_path.stat().st_size if out_path.is_file() else 0
    meta = {
        "filename": fname,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "job_id": job_id,
        "row_count": row_count,
        "size_bytes": size_bytes,
        "repository_id": repository_id,
        "campaign_id": campaign_id,
        "included_only": included_only,
    }
    try:
        (snap_dir / f"{fname}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except Exception:
        pass
    return meta


def list_saved_scan_snapshots(limit: int = 30) -> List[Dict[str, Any]]:
    settings = get_settings()
    snap_dir = settings.data_dir / "saved_scans"
    if not snap_dir.exists():
        return []
    out: List[Dict[str, Any]] = []
    for p in sorted(snap_dir.glob("*.csv"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        meta_path = snap_dir / f"{p.name}.meta.json"
        meta: Dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        st = p.stat()
        out.append(
            {
                "filename": p.name,
                "size_bytes": st.st_size,
                "row_count": meta.get("row_count"),
                "job_id": meta.get("job_id"),
                "created_at": meta.get("created_at") or datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return out


def _get_redis():
    try:
        import redis

        r = redis.Redis.from_url(
            get_settings().redis_url,
            socket_connect_timeout=1,
            socket_timeout=2,
            decode_responses=True,
        )
        r.ping()
        return r
    except Exception:
        return None


def _save_scan_progress(job_id: str, state: Dict[str, Any], *, persist_db: bool = True) -> None:
    _LOCAL_SCAN_PROGRESS[job_id] = dict(state)
    r = _get_redis()
    if r is not None:
        try:
            r.setex(f"arh:ai_scan_job:{job_id}", 86400, json.dumps(state))
            r.setex("arh:ai_scan_job:latest", 86400, job_id)
        except Exception:
            pass
    if persist_db:
        from backend.app.services.background_pipeline_service import save_persistent_stage_state

        save_persistent_stage_state("ai", state)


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
    # Fallback to durable PostgreSQL checkpoint if Redis expired or restarted
    try:
        from backend.app.services.background_pipeline_service import load_pipeline_config

        with SessionLocal() as db:
            cfg = load_pipeline_config(db)
            st = cfg.get("ai_last_state")
            if isinstance(st, dict) and (not job_id or st.get("job_id") == job_id):
                return dict(st)
    except Exception:
        pass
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


def _is_offline_mode() -> bool:
    return os.getenv("ARH_AI_SCANNER_OFFLINE_FALLBACK", "").lower() in {"1", "true", "yes"}


def _malloc_trim() -> None:
    """Return freed Python/PyTorch heap pages to Linux OS immediately (prevents glibc arena bloat)."""
    gc.collect()
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _release_loaded_models(*, only_heavy: bool = False) -> None:
    """Release cached neural models (or just the 435M DeBERTa-v3-Large model) and trim heap RSS."""
    with _MODEL_LOCK:
        if only_heavy:
            old = _MODEL_LRU.pop(DESKLIB_MODEL_ID, None)
            del old
        else:
            _MODEL_LRU.clear()
    _malloc_trim()


def _evict_lru_if_needed(keep_keys: Sequence[str] = ()) -> None:
    """Evict least-recently-used models so at most _MAX_RESIDENT_MODELS stay in RAM."""
    evicted = False
    while len(_MODEL_LRU) >= _MAX_RESIDENT_MODELS:
        evict_key = None
        for k in _MODEL_LRU.keys():
            if k not in keep_keys:
                evict_key = k
                break
        if evict_key is None:
            break
        old = _MODEL_LRU.pop(evict_key, None)
        del old
        evicted = True
    if evicted:
        _malloc_trim()


def _load_model_guarded(model_id: str, kind: str, *, keep_keys: Sequence[str] = ()) -> Optional[Tuple[Any, Any, Dict[str, Any]]]:
    """Thread-safe, memory-guarded loader for safetensors HF models in exact FP32 on CPU."""
    if _is_offline_mode():
        return None

    with _MODEL_LOCK:
        if model_id in _MODEL_LRU:
            _MODEL_LRU.move_to_end(model_id)
            return _MODEL_LRU[model_id]

        cache_dir = str((get_settings().data_dir / "hf_models_cache").resolve())
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", cache_dir)
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

        try:
            import torch
            from transformers import (
                AutoModelForCausalLM,
                AutoModelForSequenceClassification,
                AutoTokenizer,
            )

            torch.set_num_threads(min(4, os.cpu_count() or 4))
            _evict_lru_if_needed(keep_keys=keep_keys)

            if kind == "desklib":
                built = build_desklib_model_instance(cache_dir)
                if built is None:
                    return None
                tok, mdl = built
                entry = (tok, mdl, {"model_id": model_id, "kind": "desklib"})
                _MODEL_LRU[model_id] = entry
                _MODEL_LRU.move_to_end(model_id)
                return entry

            logger.info("Loading HF model %s (%s, cache=%s)...", model_id, kind, cache_dir)
            tok = AutoTokenizer.from_pretrained(model_id, cache_dir=cache_dir)
            meta: Dict[str, Any] = {"model_id": model_id, "kind": kind}

            if kind == "seq_cls":
                mdl = AutoModelForSequenceClassification.from_pretrained(
                    model_id,
                    cache_dir=cache_dir,
                    use_safetensors=True,
                )
                mdl.eval()
                id2lbl = {int(k): str(v).lower() for k, v in (getattr(mdl.config, "id2label", None) or {}).items()}
                ai_idx = 1
                for k, lbl in id2lbl.items():
                    if any(w in lbl for w in ("chatgpt", "fake", "ai", "generated", "machine")):
                        ai_idx = k
                        break
                meta["ai_idx"] = ai_idx
                meta["id2label"] = id2lbl
            else:
                mdl = AutoModelForCausalLM.from_pretrained(
                    model_id,
                    cache_dir=cache_dir,
                    use_safetensors=True,
                )
                mdl.eval()

            entry = (tok, mdl, meta)
            _MODEL_LRU[model_id] = entry
            _MODEL_LRU.move_to_end(model_id)
            return entry
        except Exception as exc:
            logger.warning("Could not load HF model %s (%s): %s", model_id, kind, exc)
            return None


def _split_stratified_passages(text: str, *, target_words: int = 240, max_chunks: int = 5) -> List[Tuple[int, str]]:
    """Split clean body prose into evenly distributed ~240-word passages spanning the interior
    academic body of the document (early, middle, and late chapters while avoiding front/back edges)."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    words = clean.split(" ")
    n = len(words)
    if n <= target_words + 60:
        return [(0, clean)]

    all_blocks: List[Tuple[int, str]] = []
    for start in range(0, n, target_words):
        seg = words[start : start + target_words]
        if len(seg) >= 60 or not all_blocks:
            all_blocks.append((start, " ".join(seg)))

    if len(all_blocks) <= max_chunks:
        return all_blocks

    if len(all_blocks) >= max_chunks + 4:
        lo = max(1, int(len(all_blocks) * 0.08))
        hi = min(len(all_blocks) - 1, max(lo + 1, int(len(all_blocks) * 0.92)))
    else:
        lo = 1 if len(all_blocks) >= max_chunks + 2 else 0
        hi = len(all_blocks) - 1
    chosen_idxs = sorted({int(round(lo + i * (hi - lo) / max(max_chunks - 1, 1))) for i in range(max_chunks)})
    return [all_blocks[i] for i in chosen_idxs]


def _score_seq_classifier(model_id: str, passages: Sequence[Tuple[int, str]], *, max_length: int = 320) -> Optional[Dict[str, Any]]:
    loaded = _load_model_guarded(model_id, "seq_cls")
    if loaded is None or not passages:
        return None
    tok, mdl, meta = loaded
    ai_idx = int(meta.get("ai_idx", 1))
    import torch

    texts = [txt for _offset, txt in passages]
    probs: List[float] = []
    for start_i in range(0, len(texts), 4):
        batch_txts = texts[start_i : start_i + 4]
        enc = tok(batch_txts, padding=True, truncation=True, max_length=max_length, return_tensors="pt")
        with torch.no_grad():
            logits = mdl(**enc).logits
            probs.extend(torch.softmax(logits, dim=-1)[:, ai_idx].tolist())

    chunk_probs: List[float] = [round(float(p) * 100.0, 2) for p in probs]
    if not chunk_probs:
        return None

    mean_pct = round(statistics.fmean(chunk_probs), 2)
    med_pct = round(statistics.median(chunk_probs), 2)
    max_pct = round(max(chunk_probs), 2)
    min_pct = round(min(chunk_probs), 2)
    sd_pct = round(statistics.stdev(chunk_probs), 2) if len(chunk_probs) >= 2 else 0.0
    flagged_pct = round((sum(1 for p in chunk_probs if p >= 50.0) / len(chunk_probs)) * 100.0, 2)
    if model_id == ROBERTA_ACADEMIC_MODEL_ID:
        # Academic RoBERTa has ~0.02% noise on human academic chapters; preserve localized AI blocks in mixed docs
        doc_cal_pct = mean_pct if (flagged_pct >= 50.0 or max_pct >= 75.0) else round(0.60 * med_pct + 0.40 * mean_pct, 2)
    else:
        doc_cal_pct = mean_pct if flagged_pct >= 50.0 else round(0.55 * med_pct + 0.45 * mean_pct, 2)
    return {
        "model_id": model_id,
        "mean_ai_pct": mean_pct,
        "median_chunk_pct": med_pct,
        "doc_calibrated_pct": doc_cal_pct,
        "max_chunk_pct": max_pct,
        "min_chunk_pct": min_pct,
        "chunk_sd": sd_pct,
        "flagged_chunks_pct": flagged_pct,
        "chunk_probs_pct": chunk_probs,
    }


def _score_desklib_resident(passages: Sequence[Tuple[int, str]], *, max_passages: int = 3) -> Optional[Dict[str, Any]]:
    """Score interior-stratified passages using resident RAID #1 Desklib DeBERTa-v3-Large inside _MODEL_LRU."""
    loaded = _load_model_guarded(DESKLIB_MODEL_ID, "desklib")
    if loaded is None or not passages:
        return None
    tok, mdl, _meta = loaded
    return score_desklib_with_loaded(tok, mdl, passages, max_passages=max_passages)


def _calibrate_stylometric_ai_pct(flat: Dict[str, Any]) -> float:
    """Calibrate raw stylometric predictability against empirical pre-2021 Kenyan academic prose
    (where raw ai_predictability_pct has median ~19.2%, p90 ~29.7%, max ~54.4%) so normal human
    academic writing maps to ~1-6% instead of ~21%, rising sharply only in the extreme robotic tail."""
    raw_stylo = float(flat.get("ai_predictability_pct") or 0.0)
    return round(max(0.0, min(100.0, _sigmoid((raw_stylo - 50.0) / 6.5) * 100.0)), 2)


def _score_causal_lm_suite(passages: Sequence[Tuple[int, str]]) -> Optional[Dict[str, Any]]:
    """Run exact FP32 DistilGPT2 + GPT-2 cross-model analysis in a single paired pass:
      1. Fast-DetectGPT conditional probability curvature (Bao et al., ICLR 2024)
      2. Binoculars-Lite cross-perplexity ratio: obs_NLL(gpt2) / X-CE(distilgpt2 || gpt2) (Hans et al., ICML 2024)
      3. DetectLRR: -mean(log_p) / mean(log(rank)) (Su et al., EMNLP 2023)
      4. GLTR exact token rank distribution (Gehrmann et al., ACL 2019) + Neural Perplexity & Burstiness CV
    Both models share the exact GPT-2 BPE vocabulary (50,257 tokens) and together fit within ~650 MB RAM."""
    perf_loaded = _load_model_guarded(PERFORMER_LM_MODEL_ID, "causal_lm", keep_keys=(OBSERVER_LM_MODEL_ID,))
    if perf_loaded is None:
        return None
    perf_tok, perf_mdl, _ = perf_loaded

    obs_loaded = _load_model_guarded(OBSERVER_LM_MODEL_ID, "causal_lm", keep_keys=(PERFORMER_LM_MODEL_ID,))
    obs_mdl = obs_loaded[1] if obs_loaded is not None else None

    import torch

    curvatures: List[float] = []
    ppls: List[float] = []
    top10_fracs: List[float] = []
    top100_fracs: List[float] = []
    top1000_fracs: List[float] = []
    gt1000_fracs: List[float] = []
    fd_chunk_ai_pcts: List[float] = []

    bino_ratios: List[float] = []
    bino_chunk_ai_pcts: List[float] = []
    obs_ppls: List[float] = []

    lrr_scores: List[float] = []
    lrr_chunk_ai_pcts: List[float] = []

    for _offset, txt in passages:
        enc = perf_tok(txt, truncation=True, max_length=320, return_tensors="pt")
        input_ids = enc["input_ids"]
        if input_ids.shape[1] < 16:
            continue
        with torch.no_grad():
            perf_logits = perf_mdl(input_ids=input_ids).logits[:, :-1, :].float()
            labels = input_ids[:, 1:]

            perf_lprobs = torch.log_softmax(perf_logits, dim=-1)
            perf_probs = torch.exp(perf_lprobs)

            # Fast-DetectGPT analytical conditional probability curvature on DistilGPT2
            ll = perf_lprobs.gather(-1, labels.unsqueeze(-1)).squeeze(-1)
            mu_tilde = (perf_probs * perf_lprobs).sum(dim=-1)
            var_tilde = torch.clamp((perf_probs * (perf_lprobs ** 2)).sum(dim=-1) - (mu_tilde ** 2), min=1e-8)
            curv = float(((ll.sum() - mu_tilde.sum()) / torch.sqrt(var_tilde.sum())).item())
            mean_nll = float((-ll.mean()).item())
            ppl = min(5000.0, math.exp(min(mean_nll, 10.0)))

            # Exact GLTR token ranks on DistilGPT2
            tgt_perf_logits = perf_logits.gather(-1, labels.unsqueeze(-1))
            perf_ranks = (perf_logits > tgt_perf_logits).sum(dim=-1).squeeze(0)
            t_len = max(int(perf_ranks.numel()), 1)
            t10 = float((perf_ranks < 10).sum().item()) / t_len
            t100 = float((perf_ranks < 100).sum().item()) / t_len
            t1000 = float((perf_ranks < 1000).sum().item()) / t_len
            gt1000 = float((perf_ranks >= 1000).sum().item()) / t_len

            # Empirically calibrated Fast-DetectGPT probability anchored to pre-2021 Kenyan academic prose
            # (Bao et al., ICLR 2024: negative curvature => human; positive curvature > +0.35 => machine peak;
            # empirical pre-2021 corpus median curv = -2.87 => ~1.0%, p90 = -1.47 => ~7.5%, +0.88 => ~66%).
            z_curv = (curv - 0.35) * 1.65
            z_ppl = (28.0 - min(ppl, 95.0)) / 18.0
            p_fd = _sigmoid(0.76 * z_curv + 0.24 * z_ppl) * 100.0

            curvatures.append(curv)
            ppls.append(ppl)
            top10_fracs.append(t10 * 100.0)
            top100_fracs.append(t100 * 100.0)
            top1000_fracs.append(t1000 * 100.0)
            gt1000_fracs.append(gt1000 * 100.0)
            fd_chunk_ai_pcts.append(round(p_fd, 2))

            # Binoculars-Lite (gpt2 observer / distilgpt2 performer) + DetectLRR on gpt2
            if obs_mdl is not None:
                obs_logits = obs_mdl(input_ids=input_ids).logits[:, :-1, :].float()
                obs_lprobs = torch.log_softmax(obs_logits, dim=-1)
                obs_nll = float((-obs_lprobs.gather(-1, labels.unsqueeze(-1)).squeeze(-1)).mean().item())
                x_ce = float((-(perf_probs * obs_lprobs).sum(dim=-1)).mean().item())
                bino_ratio = obs_nll / max(x_ce, 1e-6)
                # Empirically calibrated Binoculars ratio (Hans et al., ICML 2024):
                # Pre-2021 human median = 0.971 => ~2.2% (was 31.4%); AI crossover at 0.835.
                p_bino = _sigmoid((0.835 - bino_ratio) * 28.0) * 100.0
                bino_ratios.append(bino_ratio)
                bino_chunk_ai_pcts.append(round(p_bino, 2))
                obs_ppls.append(min(5000.0, math.exp(min(obs_nll, 10.0))))

                tgt_obs_logits = obs_logits.gather(-1, labels.unsqueeze(-1))
                obs_ranks = (obs_logits > tgt_obs_logits).sum(dim=-1).float() + 1.0
                mean_log_rank = float(torch.log(obs_ranks).mean().item())
                lrr = obs_nll / max(mean_log_rank, 1e-6)
            else:
                mean_log_rank = float(torch.log(perf_ranks.float() + 1.0).mean().item())
                lrr = mean_nll / max(mean_log_rank, 1e-6)

            # Empirically calibrated DetectLRR (Su et al., EMNLP 2023):
            # Pre-2021 human median = 1.778 => ~2.8% (was 41.2%); extreme AI tail crossover at 1.915.
            p_lrr = _sigmoid((lrr - 1.915) * 26.0) * 100.0
            lrr_scores.append(lrr)
            lrr_chunk_ai_pcts.append(round(p_lrr, 2))

    if not curvatures:
        return None

    mean_ppl = statistics.fmean(ppls)
    ppl_sd = math.sqrt(statistics.pvariance(ppls)) if len(ppls) >= 2 else 0.0
    ppl_cv = (ppl_sd / mean_ppl) if len(ppls) >= 2 and mean_ppl > 1e-6 else 0.0
    return {
        "fast_detectgpt_ai_pct": round(statistics.fmean(fd_chunk_ai_pcts), 2),
        "fast_detectgpt_curvature": round(statistics.fmean(curvatures), 4),
        "binoculars_ai_pct": round(statistics.fmean(bino_chunk_ai_pcts), 2) if bino_chunk_ai_pcts else None,
        "binoculars_ratio": round(statistics.fmean(bino_ratios), 4) if bino_ratios else None,
        "observer_perplexity": round(statistics.fmean(obs_ppls), 2) if obs_ppls else None,
        "detect_lrr_ai_pct": round(statistics.fmean(lrr_chunk_ai_pcts), 2) if lrr_chunk_ai_pcts else None,
        "detect_lrr_score": round(statistics.fmean(lrr_scores), 4) if lrr_scores else None,
        "neural_perplexity": round(mean_ppl, 2),
        "perplexity_min": round(min(ppls), 2),
        "perplexity_max": round(max(ppls), 2),
        "perplexity_sd": round(ppl_sd, 2),
        "perplexity_burstiness_cv": round(ppl_cv, 4),
        "gltr_top10_pct": round(statistics.fmean(top10_fracs), 2),
        "gltr_top100_pct": round(statistics.fmean(top100_fracs), 2),
        "gltr_top1000_pct": round(statistics.fmean(top1000_fracs), 2),
        "gltr_gt1000_pct": round(statistics.fmean(gt1000_fracs), 2),
        "chunk_fd_pcts": fd_chunk_ai_pcts,
        "chunk_bino_pcts": bino_chunk_ai_pcts,
        "chunk_lrr_pcts": lrr_chunk_ai_pcts,
        "chunk_ppls": [round(x, 2) for x in ppls],
    }


# ---------------------------------------------------------------------------
# Bidirectional Per-Document Feature Attribution Catalog (All 17 Thesis Families)
# ai_direction: +1 means HIGHER feature value pushes AI score UP;
#               -1 means LOWER feature value pushes AI score UP (higher pulls toward Human).
# fallback_mean / fallback_sd are empirical academic prose priors used only when corpus N < 5.
# ---------------------------------------------------------------------------
EXPLAINABLE_FEATURE_SPECS: List[Dict[str, Any]] = [
    {
        "key": "internal_neural_perplexity",
        "label": "Neural Perplexity (DistilGPT2)",
        "family": "F4: Perplexity & Rank",
        "ai_direction": -1,
        "weight": 1.35,
        "fallback_mean": 62.0,
        "fallback_sd": 22.0,
        "unit": "",
        "high_desc": "High perplexity indicates less predictable, idiosyncratic human wording that lowers AI-detection risk.",
        "low_desc": "Low perplexity indicates highly predictable token continuations typical of LLM prose, pushing AI scores UP.",
    },
    {
        "key": "internal_perplexity_burstiness_cv",
        "label": "Neural Perplexity Burstiness (CV)",
        "family": "F4: Perplexity & Rank",
        "ai_direction": -1,
        "weight": 0.95,
        "fallback_mean": 0.28,
        "fallback_sd": 0.14,
        "unit": "",
        "high_desc": "Wide perplexity swings across chapters reflect natural human register shifts (anchors Human classification).",
        "low_desc": "Flat perplexity across passages mirrors smooth LLM generation cadence, nudging detectors toward AI.",
    },
    {
        "key": "internal_fast_detectgpt_curvature",
        "label": "Fast-DetectGPT Probability Curvature",
        "family": "F4: Perplexity & Rank",
        "ai_direction": +1,
        "weight": 1.25,
        "fallback_mean": -2.2,
        "fallback_sd": 1.4,
        "unit": "",
        "high_desc": "Elevated curvature means tokens sit near peak LM probabilities — a core zero-shot AI signal.",
        "low_desc": "Strongly negative curvature indicates word choices deviate substantially from LM probability peaks (Human signal).",
    },
    {
        "key": "internal_binoculars_ratio",
        "label": "Binoculars Cross-Perplexity Ratio",
        "family": "F4: Perplexity & Rank",
        "ai_direction": -1,
        "weight": 1.15,
        "fallback_mean": 0.86,
        "fallback_sd": 0.14,
        "unit": "",
        "high_desc": "Higher observer-to-performer cross-perplexity ratio matches authentic human prose (lowers AI score).",
        "low_desc": "Compressed cross-perplexity ratio (< 0.85) triggers Binoculars AI classification.",
    },
    {
        "key": "internal_detect_lrr_score",
        "label": "DetectLRR Log-Likelihood/Log-Rank Ratio",
        "family": "F4: Perplexity & Rank",
        "ai_direction": +1,
        "weight": 0.95,
        "fallback_mean": 1.78,
        "fallback_sd": 0.14,
        "unit": "",
        "high_desc": "Elevated log-likelihood to log-rank ratio signals overly probable token selection (AI-like).",
        "low_desc": "Lower DetectLRR reflects diverse human lexical rank choices (anchors Human classification).",
    },
    {
        "key": "internal_gltr_top10_pct",
        "label": "GLTR Top-10 Token Predictability",
        "family": "F4: Perplexity & Rank",
        "ai_direction": +1,
        "weight": 1.10,
        "fallback_mean": 60.0,
        "fallback_sd": 7.5,
        "unit": "%",
        "high_desc": "A high share of tokens fall inside the LM's top-10 predictions (GLTR Green zone), increasing AI suspicion.",
        "low_desc": "Lower GLTR Top-10 share shows less predictable, more original human phrasing (pulls AI score DOWN).",
    },
    {
        "key": "ling_burstiness_cv",
        "label": "Sentence-Length Burstiness (CV)",
        "family": "F5-F7: Sentence Length & Burstiness",
        "ai_direction": -1,
        "weight": 1.30,
        "fallback_mean": 0.58,
        "fallback_sd": 0.16,
        "unit": "",
        "high_desc": "High sentence-length variation (strong burstiness) strongly signals human authorship and pulls AI scores DOWN.",
        "low_desc": "Uniform sentence lengths (low burstiness CV) closely mimic LLM pacing and push AI scores UP.",
    },
    {
        "key": "ling_burstiness_index",
        "label": "Goh-Barabasi Burstiness Index (B_L)",
        "family": "F5-F7: Sentence Length & Burstiness",
        "ai_direction": -1,
        "weight": 1.05,
        "fallback_mean": -0.27,
        "fallback_sd": 0.12,
        "unit": "",
        "high_desc": "Higher B_L burstiness index reflects irregular, human-like cadence across paragraphs.",
        "low_desc": "Lower B_L burstiness index reflects rhythmically regular sentences favored by generative models.",
    },
    {
        "key": "stylo_avg_sentence_length",
        "label": "Mean Sentence Length (Words)",
        "family": "F5-F7: Sentence Length & Burstiness",
        "ai_direction": +1,
        "weight": 0.65,
        "fallback_mean": 21.5,
        "fallback_sd": 5.5,
        "unit": "w",
        "high_desc": "Longer formal academic sentences can overlap with LLM scholarly summaries and raise detector suspicion.",
        "low_desc": "Shorter, punchier sentence structures diverge from verbose LLM academic prose.",
    },
    {
        "key": "stylo_mtld",
        "label": "MTLD Lexical Diversity",
        "family": "F1-F3: Lexical Diversity",
        "ai_direction": -1,
        "weight": 1.15,
        "fallback_mean": 72.0,
        "fallback_sd": 22.0,
        "unit": "",
        "high_desc": "Rich vocabulary diversity (high MTLD) resists repetitive LLM phrasing and pulls AI scores DOWN.",
        "low_desc": "Compressed lexical diversity (low MTLD, common in domain-heavy L2 theses) correlates with higher false positives.",
    },
    {
        "key": "stylo_mattr",
        "label": "MATTR Moving-Average Lexical Diversity",
        "family": "F1-F3: Lexical Diversity",
        "ai_direction": -1,
        "weight": 0.90,
        "fallback_mean": 0.72,
        "fallback_sd": 0.06,
        "unit": "",
        "high_desc": "High MATTR indicates strong length-independent vocabulary richness (Human anchor).",
        "low_desc": "Lower MATTR signals narrower vocabulary spread across windows, raising predictability to AI detectors.",
    },
    {
        "key": "stylo_hapax_ratio",
        "label": "Hapax Legomena Ratio (V1/V)",
        "family": "F13: Lexical Repetition",
        "ai_direction": -1,
        "weight": 0.85,
        "fallback_mean": 0.48,
        "fallback_sd": 0.09,
        "unit": "",
        "high_desc": "High proportion of once-occurring unique words reflects authentic human specificity (pulls AI score DOWN).",
        "low_desc": "Low hapax ratio indicates heavy term reuse, increasing statistical predictability.",
    },
    {
        "key": "ai_ngram_repetition_rate",
        "label": "Content N-gram Repetition Rate",
        "family": "F13: Lexical Repetition",
        "ai_direction": +1,
        "weight": 0.85,
        "fallback_mean": 0.22,
        "fallback_sd": 0.10,
        "unit": "",
        "high_desc": "Repeated multi-word phrases lower surprisal and can trigger detector false positives.",
        "low_desc": "Low n-gram repetition reflects fresher phrase variation (Human anchor).",
    },
    {
        "key": "ling_punctuation_entropy",
        "label": "Punctuation Shannon Entropy",
        "family": "F8: Punctuation Entropy",
        "ai_direction": -1,
        "weight": 1.00,
        "fallback_mean": 1.85,
        "fallback_sd": 0.42,
        "unit": "bits",
        "high_desc": "Diverse punctuation usage (high entropy) reflects authentic human editorial rhythm (lowers AI score).",
        "low_desc": "Narrow, repetitive punctuation patterns (low entropy) resemble regularized LLM punctuation.",
    },
    {
        "key": "ling_mean_dependency_distance",
        "label": "Mean Dependency Distance (Syntax)",
        "family": "F9-F10: Syntactic & Dependency",
        "ai_direction": -1,
        "weight": 0.85,
        "fallback_mean": 3.05,
        "fallback_sd": 0.55,
        "unit": "",
        "high_desc": "Longer syntactic dependency spans reflect complex human clause structures (pulls AI score DOWN).",
        "low_desc": "Shorter, flatter syntactic dependencies simplify parse structure and overlap with AI output.",
    },
    {
        "key": "ling_mean_parse_tree_depth",
        "label": "Syntactic Parse Tree Depth",
        "family": "F9-F10: Syntactic & Dependency",
        "ai_direction": -1,
        "weight": 0.75,
        "fallback_mean": 6.2,
        "fallback_sd": 1.4,
        "unit": "",
        "high_desc": "Deeper nested syntax indicates organic human academic elaboration.",
        "low_desc": "Shallower parse trees exhibit simpler clause structures often flagged by detectors.",
    },
    {
        "key": "stylo_heylighen_formality_f",
        "label": "Heylighen Register Formality (F-Score)",
        "family": "F11: POS & Register",
        "ai_direction": +1,
        "weight": 1.25,
        "fallback_mean": 68.0,
        "fallback_sd": 6.5,
        "unit": "",
        "high_desc": "Impersonal, nominalized formal thesis register closely overlaps with LLM academic prose (strong FP driver).",
        "low_desc": "More active, contextual, less stiff register diverges from generic LLM formality (pulls AI score DOWN).",
    },
    {
        "key": "ling_passive_voice_ratio",
        "label": "Passive Voice Density",
        "family": "F11: POS & Register",
        "ai_direction": +1,
        "weight": 0.90,
        "fallback_mean": 0.28,
        "fallback_sd": 0.12,
        "unit": "",
        "high_desc": "Heavy academic passive voice standardizes clause openings and increases false-positive risk.",
        "low_desc": "Lower passive density introduces varied active agency typical of human writing.",
    },
    {
        "key": "ling_flesch_kincaid_grade",
        "label": "Flesch-Kincaid Readability Grade",
        "family": "F12: Readability",
        "ai_direction": +1,
        "weight": 0.70,
        "fallback_mean": 13.8,
        "fallback_sd": 2.4,
        "unit": "",
        "high_desc": "Dense multisyllabic academic register can elevate supervised classifier AI probability.",
        "low_desc": "More accessible sentence/syllable complexity lowers overlap with high-register LLM output.",
    },
    {
        "key": "ai_common_word_coverage_ratio",
        "label": "Common-Core Vocabulary Coverage",
        "family": "F14-F15: Function Words & Core Lexicon",
        "ai_direction": +1,
        "weight": 1.00,
        "fallback_mean": 0.54,
        "fallback_sd": 0.08,
        "unit": "",
        "high_desc": "Heavy reliance on high-frequency core English words lowers surprisal (Liang et al. 2023 L2 bias mechanism).",
        "low_desc": "Lower common-core ratio indicates specialized domain vocabulary that raises human authenticity.",
    },
    {
        "key": "ke_formulaic_thesis_phrases_per_1k",
        "label": "Kenyan Institutional Thesis Framing",
        "family": "F16-F17: Cohesion & Kenyan L2 Register",
        "ai_direction": +1,
        "weight": 1.30,
        "fallback_mean": 0.75,
        "fallback_sd": 0.95,
        "unit": "/1k",
        "high_desc": "Canonical Kenyan university templates ('the study sought to', 'the findings revealed that') trigger AI classifiers.",
        "low_desc": "Minimal formulaic thesis boilerplate keeps phrasing distinctive and lowers false-positive risk.",
    },
    {
        "key": "ke_discourse_connective_total_per_1k",
        "label": "Discourse Connective Density",
        "family": "F16-F17: Cohesion & Kenyan L2 Register",
        "ai_direction": +1,
        "weight": 1.05,
        "fallback_mean": 6.5,
        "fallback_sd": 3.5,
        "unit": "/1k",
        "high_desc": "Dense formal transitions ('furthermore', 'moreover', 'consequently') strongly resemble LLM discourse transitions.",
        "low_desc": "Restrained transition-marker density avoids LLM-style rhetorical signposting (pulls AI score DOWN).",
    },
    {
        "key": "ling_adjacent_sent_lexical_overlap",
        "label": "Adjacent Sentence Lexical Cohesion",
        "family": "F16-F17: Cohesion & Kenyan L2 Register",
        "ai_direction": +1,
        "weight": 0.80,
        "fallback_mean": 0.16,
        "fallback_sd": 0.07,
        "unit": "",
        "high_desc": "High sentence-to-sentence lexical overlap increases topical smoothness and predictability.",
        "low_desc": "Lower adjacent overlap reflects wider human topical shifts across sentences.",
    },
    {
        "key": "stylo_function_word_ratio",
        "label": "Function Word Ratio",
        "family": "F14-F15: Function Words & Core Lexicon",
        "ai_direction": +1,
        "weight": 0.75,
        "fallback_mean": 0.44,
        "fallback_sd": 0.06,
        "unit": "",
        "high_desc": "Elevated function-word density increases grammatical smoothness associated with LLM fluency.",
        "low_desc": "Content-dense lexical structure diverges from high-function-word LLM syntax.",
    },
    {
        "key": "stylo_academic_word_list_ratio",
        "label": "Academic Word List (AWL) Ratio",
        "family": "F14-F15: Function Words & Core Lexicon",
        "ai_direction": -1,
        "weight": 0.80,
        "fallback_mean": 0.11,
        "fallback_sd": 0.04,
        "unit": "",
        "high_desc": "Higher AWL coverage reflects specialized scholarly vocabulary (Liao & Mohammed 2026: lower FPR).",
        "low_desc": "Lower AWL coverage with general vocabulary can increase detector susceptibility.",
    },
]


def _get_corpus_feature_baselines(db: Optional[Session]) -> Dict[str, Dict[str, Any]]:
    """Compute live corpus mean, SD, and sorted distribution for all explainable features
    so every document gets exact corpus percentiles and z-scores."""
    if db is None:
        return {}
    try:
        rows = (
            db.query(DocumentFile.stylometric_features, DocumentFile.internal_ai_scan_json)
            .filter(DocumentFile.download_status == "completed")
            .limit(1200)
            .all()
        )
        buckets: Dict[str, List[float]] = {s["key"]: [] for s in EXPLAINABLE_FEATURE_SPECS}
        for sf, scan in rows:
            flat = flatten_stylometric_and_ai_columns(sf) if isinstance(sf, dict) else {}
            sc = scan if isinstance(scan, dict) else {}
            merged = dict(flat)
            merged["internal_neural_perplexity"] = sc.get("neural_perplexity")
            merged["internal_perplexity_burstiness_cv"] = sc.get("perplexity_burstiness_cv")
            merged["internal_fast_detectgpt_curvature"] = sc.get("fast_detectgpt_curvature")
            merged["internal_binoculars_ratio"] = sc.get("binoculars_ratio")
            merged["internal_detect_lrr_score"] = sc.get("detect_lrr_score")
            merged["internal_gltr_top10_pct"] = sc.get("gltr_top10_pct")
            for k in buckets:
                v = merged.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                    buckets[k].append(float(v))

        out: Dict[str, Dict[str, Any]] = {}
        for k, vals in buckets.items():
            if len(vals) >= 5:
                vals.sort()
                mu = statistics.fmean(vals)
                sd = statistics.stdev(vals) if len(vals) >= 2 else 1.0
                out[k] = {"mean": mu, "sd": max(sd, 1e-6), "sorted": vals, "n": len(vals)}
        return out
    except Exception:
        return {}


def _percentile_rank(sorted_vals: Sequence[float], val: float) -> float:
    if not sorted_vals:
        return 50.0
    below = sum(1 for x in sorted_vals if x < val)
    equal = sum(1 for x in sorted_vals if x == val)
    return round(((below + 0.5 * equal) / len(sorted_vals)) * 100.0, 1)


def _level_label_from_z(z: float, pct: Optional[float] = None) -> str:
    if pct is not None:
        if pct >= 85.0:
            return "Very High"
        if pct >= 65.0:
            return "High"
        if pct <= 15.0:
            return "Very Low"
        if pct <= 35.0:
            return "Low"
        return "Moderate"
    if z >= 1.25:
        return "Very High"
    if z >= 0.45:
        return "High"
    if z <= -1.25:
        return "Very Low"
    if z <= -0.45:
        return "Low"
    return "Moderate"


def build_bidirectional_feature_explanations(
    flat_feats: Dict[str, Any],
    *,
    scan_metrics: Optional[Dict[str, Any]] = None,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
    local_shap_map: Optional[Dict[str, float]] = None,
    ensemble_score_pct: float = 0.0,
) -> Dict[str, Any]:
    """Build a complete, transparent, bidirectional list of ALL thesis features explaining
    both what pushed this document's AI score UP (+) and what pulled it DOWN (-),
    integrating exact out-of-fold SHAP values when available."""
    sc = scan_metrics or {}
    baselines = corpus_baselines or {}
    shap_map = local_shap_map or {}

    merged = dict(flat_feats or {})
    merged["internal_neural_perplexity"] = sc.get("neural_perplexity")
    merged["internal_perplexity_burstiness_cv"] = sc.get("perplexity_burstiness_cv")
    merged["internal_fast_detectgpt_curvature"] = sc.get("fast_detectgpt_curvature")
    merged["internal_binoculars_ratio"] = sc.get("binoculars_ratio")
    merged["internal_detect_lrr_score"] = sc.get("detect_lrr_score")
    merged["internal_gltr_top10_pct"] = sc.get("gltr_top10_pct")

    all_items: List[Dict[str, Any]] = []
    for spec in EXPLAINABLE_FEATURE_SPECS:
        k = spec["key"]
        raw_v = merged.get(k)
        if not isinstance(raw_v, (int, float)) or isinstance(raw_v, bool) or not math.isfinite(raw_v):
            continue
        val = float(raw_v)
        base = baselines.get(k)
        if base:
            mu = float(base["mean"])
            sd = max(float(base["sd"]), 1e-6)
            pct = _percentile_rank(base["sorted"], val)
            baseline_src = f"corpus_n={base['n']}"
        else:
            mu = float(spec["fallback_mean"])
            sd = max(float(spec["fallback_sd"]), 1e-6)
            # Approximate Gaussian CDF percentile from z
            z_tmp = (val - mu) / sd
            pct = round(0.5 * (1.0 + math.erf(z_tmp / math.sqrt(2.0))) * 100.0, 1)
            baseline_src = "academic_prior"

        z = max(-3.5, min(3.5, (val - mu) / sd))
        level = _level_label_from_z(z, pct if base else None)
        ai_dir = int(spec["ai_direction"])
        std_signed = round(z * ai_dir * float(spec["weight"]), 4)

        # If exact out-of-fold SHAP exists for this feature, attach it and use it for ranking!
        shap_val = shap_map.get(k)
        if isinstance(shap_val, (int, float)) and math.isfinite(shap_val):
            signed_contribution = round(float(shap_val), 4)
            attribution_source = "out_of_fold_shap"
            # Direction from SHAP when magnitude is meaningful
            if signed_contribution >= 0.015:
                direction = "pushes_ai_up"
            elif signed_contribution <= -0.015:
                direction = "pulls_human_down"
            else:
                direction = "neutral"
        else:
            signed_contribution = std_signed
            attribution_source = "standardized_stylometric_z"
            if std_signed >= 0.35:
                direction = "pushes_ai_up"
            elif std_signed <= -0.35:
                direction = "pulls_human_down"
            else:
                direction = "neutral"

        is_high_side = z >= 0
        reason = spec["high_desc"] if is_high_side else spec["low_desc"]
        unit = spec["unit"]
        if unit == "%":
            fmt_val = f"{val:.1f}%"
        elif unit == "/1k":
            fmt_val = f"{val:.2f}/1k"
        elif unit == "bits":
            fmt_val = f"{val:.2f} bits"
        elif unit == "w":
            fmt_val = f"{val:.1f} words"
        else:
            fmt_val = f"{val:.3f}" if abs(val) < 10 else f"{val:.2f}"

        all_items.append(
            {
                "feature": k,
                "label": spec["label"],
                "family": spec["family"],
                "value": round(val, 4),
                "formatted_value": fmt_val,
                "corpus_mean": round(mu, 4),
                "corpus_percentile": pct,
                "z_score": round(z, 3),
                "level": level,
                "ai_direction_rule": "higher_increases_ai" if ai_dir > 0 else "lower_increases_ai",
                "direction": direction,
                "signed_contribution": signed_contribution,
                "shap_value": round(float(shap_val), 5) if isinstance(shap_val, (int, float)) else None,
                "attribution_source": attribution_source,
                "baseline_source": baseline_src,
                "explanation": reason,
            }
        )

    # Sort descending by absolute contribution so strongest drivers (positive OR negative) rise to the top
    all_items.sort(key=lambda x: abs(float(x["signed_contribution"])), reverse=True)

    pushing_up = [x for x in all_items if x["direction"] == "pushes_ai_up"]
    pushing_up.sort(key=lambda x: float(x["signed_contribution"]), reverse=True)

    pulling_down = [x for x in all_items if x["direction"] == "pulls_human_down"]
    pulling_down.sort(key=lambda x: float(x["signed_contribution"]))  # most negative first

    # Build plain-English document-specific verdict explaining WHY the score is high or low
    band = classify_internal_ai_band(ensemble_score_pct)
    top_up_str = ", ".join(f"{x['label']} ({x['level']}: {x['formatted_value']})" for x in pushing_up[:3])
    top_down_str = ", ".join(f"{x['label']} ({x['level']}: {x['formatted_value']})" for x in pulling_down[:3])

    if band == "high_fp_risk":
        verdict = (
            f"High false-positive risk ({ensemble_score_pct:.1f}% AI). "
            + (f"Primary features pushing AI score UP: {top_up_str}. " if top_up_str else "")
            + (f"Offsetting human-like features pulling score DOWN: {top_down_str}." if top_down_str else "")
        )
    elif band == "moderate_fp_risk":
        verdict = (
            f"Moderate false-positive risk ({ensemble_score_pct:.1f}% AI) with mixed signals. "
            + (f"Features pushing score UP: {top_up_str}. " if top_up_str else "")
            + (f"Features pulling score DOWN toward human: {top_down_str}." if top_down_str else "")
        )
    else:
        verdict = (
            f"Low AI score ({ensemble_score_pct:.1f}% — classified Human-like). "
            + (f"Key features keeping this score LOW: {top_down_str}. " if top_down_str else "")
            + (f"Minor features slightly nudging AI risk: {top_up_str}." if top_up_str else "")
        )

    # Key level lookups for CSV
    by_key = {x["feature"]: x for x in all_items}

    def _lvl(key: str) -> str:
        it = by_key.get(key)
        return f"{it['level']} ({it['formatted_value']}, P{int(round(it['corpus_percentile']))})" if it else ""

    csv_explain = {
        "explain_perplexity_level": _lvl("internal_neural_perplexity"),
        "explain_burstiness_level": _lvl("ling_burstiness_cv"),
        "explain_lexical_diversity_level": _lvl("stylo_mtld"),
        "explain_formality_level": _lvl("stylo_heylighen_formality_f"),
        "explain_syntactic_complexity_level": _lvl("ling_mean_dependency_distance"),
        "explain_kenyan_framing_level": _lvl("ke_formulaic_thesis_phrases_per_1k"),
        "explain_top_ai_pushing_features": "; ".join(
            f"{x['label']}={x['formatted_value']} ({x['level']}, +{abs(x['signed_contribution']):.2f})"
            for x in pushing_up[:5]
        ),
        "explain_top_human_pulling_features": "; ".join(
            f"{x['label']}={x['formatted_value']} ({x['level']}, -{abs(x['signed_contribution']):.2f})"
            for x in pulling_down[:5]
        ),
    }

    # Backwards-compatible false_positive_drivers list (top AI-pushing items)
    legacy_drivers = [
        {
            "feature": x["feature"],
            "label": x["label"],
            "value": x["formatted_value"],
            "severity": "high" if abs(x["signed_contribution"]) >= 1.1 else "moderate",
            "explanation": x["explanation"],
        }
        for x in pushing_up[:8]
    ]

    return {
        "score_explanation_summary": verdict.strip(),
        "feature_contributions": all_items,
        "top_ai_pushing": pushing_up[:8],
        "top_human_pulling": pulling_down[:8],
        "false_positive_drivers": legacy_drivers,
        "csv_explain_columns": csv_explain,
    }


def _build_per_model_explanations(
    *,
    rob_v1: Optional[Dict[str, Any]],
    rob_openai: Optional[Dict[str, Any]],
    rob_acad: Optional[Dict[str, Any]],
    lm_res: Optional[Dict[str, Any]],
    stylo_pct: float,
    top_up: Sequence[Dict[str, Any]],
    top_down: Sequence[Dict[str, Any]],
    desklib_res: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Generate a clear, transparent breakdown explaining WHY each individual AI detector
    scored high or low on this document."""
    up_hint = ", ".join(f"{x['label']} ({x['level']})" for x in top_up[:2]) or "formal academic patterns"
    down_hint = ", ".join(f"{x['label']} ({x['level']})" for x in top_down[:2]) or "natural human variation"
    out: List[Dict[str, Any]] = []

    if desklib_res:
        p = float(desklib_res.get("doc_calibrated_pct") or desklib_res["mean_ai_pct"])
        out.append({
            "key": "desklib_deberta",
            "name": "Desklib DeBERTa-v3-Large (RAID #1 SOTA)",
            "model_id": DESKLIB_MODEL_ID,
            "paradigm": "Disentangled-Attention Multi-LLM Transformer",
            "score_pct": p,
            "flag": 1 if p >= 50.0 else 0,
            "metric_detail": f"Mean: {desklib_res['mean_ai_pct']}% · Max chunk: {desklib_res['max_chunk_pct']}%",
            "why": (
                f"Flagged HIGH ({p:.1f}%): RAID #1 DeBERTa-v3-Large detected strong multi-LLM structural patterns aligned with {up_hint}."
                if p >= 50.0
                else f"Scored MODERATE ({p:.1f}%): localized passage hit {desklib_res['max_chunk_pct']:.1f}% while overall chapters stayed human-like ({down_hint})."
                if p >= 20.0
                else f"Scored LOW ({p:.1f}%): RAID #1 DeBERTa-v3-Large confirms authentic human academic authorship ({down_hint})."
            ),
        })

    if rob_v1:
        p = rob_v1["mean_ai_pct"]
        out.append({
            "key": "roberta_ai_v1",
            "name": "RoBERTa-AI-v1 (Modern LLM)",
            "model_id": ROBERTA_AI_V1_MODEL_ID,
            "paradigm": "Supervised Transformer",
            "score_pct": p,
            "flag": 1 if p >= 50.0 else 0,
            "metric_detail": f"Max chunk: {rob_v1['max_chunk_pct']}% · Flagged chunks: {rob_v1['flagged_chunks_pct']}%",
            "why": (
                f"Flagged HIGH ({p:.1f}%): {rob_v1['flagged_chunks_pct']:.0f}% of passages triggered modern ChatGPT/GPT-4 surface patterns, aligning with {up_hint}."
                if p >= 50.0
                else f"Scored MODERATE ({p:.1f}%): localized peak passage hit {rob_v1['max_chunk_pct']:.1f}% while other sections stayed human-like ({down_hint})."
                if p >= 20.0
                else f"Scored LOW ({p:.1f}%): passages consistently read as human-authored ({down_hint})."
            ),
        })

    if rob_openai:
        p = rob_openai["mean_ai_pct"]
        out.append({
            "key": "roberta_openai",
            "name": "RoBERTa-OpenAI (Classic Baseline)",
            "model_id": ROBERTA_OPENAI_MODEL_ID,
            "paradigm": "Supervised Transformer",
            "score_pct": p,
            "flag": 1 if p >= 50.0 else 0,
            "metric_detail": f"Max chunk: {rob_openai['max_chunk_pct']}% · Flagged chunks: {rob_openai['flagged_chunks_pct']}%",
            "why": (
                f"Flagged HIGH ({p:.1f}%): classic GPT-2-era classifier reacted to formal repetition / predictable transitions ({up_hint})."
                if p >= 50.0
                else f"Scored LOW/MODERATE ({p:.1f}%): prose did not trigger classic GPT-2 supervised artifacts ({down_hint})."
            ),
        })

    if rob_acad:
        p = rob_acad["mean_ai_pct"]
        out.append({
            "key": "roberta_academic",
            "name": "RoBERTa-Academic (Scholarly Domain)",
            "model_id": ROBERTA_ACADEMIC_MODEL_ID,
            "paradigm": "Supervised Academic Transformer",
            "score_pct": p,
            "flag": 1 if p >= 50.0 else 0,
            "metric_detail": f"Max chunk: {rob_acad['max_chunk_pct']}% · Flagged chunks: {rob_acad['flagged_chunks_pct']}%",
            "why": (
                f"Flagged HIGH ({p:.1f}%): even an academic-domain classifier flagged this document's phrasing ({up_hint})."
                if p >= 50.0
                else f"Scored LOW ({p:.1f}%): academic-domain training correctly recognizes scholarly conventions as human prose ({down_hint})."
            ),
        })

    if lm_res:
        p_fd = lm_res["fast_detectgpt_ai_pct"]
        curv = lm_res["fast_detectgpt_curvature"]
        ppl = lm_res["neural_perplexity"]
        gltr10 = lm_res["gltr_top10_pct"]
        out.append({
            "key": "fast_detectgpt",
            "name": "Fast-DetectGPT (DistilGPT2)",
            "model_id": PERFORMER_LM_MODEL_ID,
            "paradigm": "Zero-Shot Probability Curvature",
            "score_pct": p_fd,
            "flag": 1 if p_fd >= 50.0 else 0,
            "metric_detail": f"Curvature: {curv:.3f} · PPL: {ppl:.1f} · GLTR Top-10: {gltr10:.1f}%",
            "why": (
                f"Scored HIGH ({p_fd:.1f}%): low neural perplexity ({ppl:.1f}) and elevated probability curvature ({curv:.2f}) show high token predictability."
                if p_fd >= 50.0
                else f"Scored LOW ({p_fd:.1f}%): high neural perplexity ({ppl:.1f}) and negative curvature ({curv:.2f}) confirm unpredictable human word choices."
            ),
        })

        if lm_res.get("binoculars_ai_pct") is not None:
            p_b = float(lm_res["binoculars_ai_pct"])
            br = float(lm_res["binoculars_ratio"])
            out.append({
                "key": "binoculars",
                "name": "Binoculars-Lite (GPT-2 / DistilGPT2)",
                "model_id": f"{OBSERVER_LM_MODEL_ID} / {PERFORMER_LM_MODEL_ID}",
                "paradigm": "Zero-Shot Cross-Perplexity Ratio",
                "score_pct": p_b,
                "flag": 1 if p_b >= 50.0 else 0,
                "metric_detail": f"Cross-PPL Ratio: {br:.4f} (< 0.85 => AI-like)",
                "why": (
                    f"Scored HIGH ({p_b:.1f}%): compressed Binoculars ratio ({br:.3f} < 0.85) means GPT-2 predicts this text almost as easily as the performer LM."
                    if p_b >= 50.0
                    else f"Scored LOW ({p_b:.1f}%): elevated Binoculars ratio ({br:.3f}) separates human prose from machine cross-perplexity."
                ),
            })

        if lm_res.get("detect_lrr_ai_pct") is not None:
            p_lrr = float(lm_res["detect_lrr_ai_pct"])
            lrr = float(lm_res["detect_lrr_score"])
            out.append({
                "key": "detect_lrr",
                "name": "DetectLRR + GLTR (GPT-2)",
                "model_id": OBSERVER_LM_MODEL_ID,
                "paradigm": "Zero-Shot Log-Rank Ratio",
                "score_pct": p_lrr,
                "flag": 1 if p_lrr >= 50.0 else 0,
                "metric_detail": f"LRR: {lrr:.3f} · GLTR Top-10: {gltr10:.1f}% · Top-100: {lm_res['gltr_top100_pct']:.1f}%",
                "why": (
                    f"Scored HIGH ({p_lrr:.1f}%): elevated log-likelihood/log-rank ratio ({lrr:.3f}) shows consistently top-ranked token selections."
                    if p_lrr >= 50.0
                    else f"Scored LOW ({p_lrr:.1f}%): moderate/low LRR ({lrr:.3f}) reflects human lexical rank diversity."
                ),
            })

    out.append({
        "key": "stylometric_baseline",
        "name": "Stylometric Baseline (Ch. 1-3 Features)",
        "model_id": "arh_stylometric_v4",
        "paradigm": "Transparent Feature-Based Classifier",
        "score_pct": round(stylo_pct, 2),
        "flag": 1 if stylo_pct >= 50.0 else 0,
        "metric_detail": "Deterministic burstiness, entropy, formality & Kenyan/L2 composite",
        "why": (
            f"Elevated stylometric predictability ({stylo_pct:.1f}%), led by {up_hint}."
            if stylo_pct >= 50.0
            else f"Moderate/Low stylometric predictability ({stylo_pct:.1f}%), anchored by {down_hint}."
        ),
    })

    return out


def explain_false_positive_drivers(
    flat_feats: Dict[str, Any],
    *,
    neural_ppl: Optional[float] = None,
    curvature: Optional[float] = None,
    gltr_top10: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Backwards-compatible helper returning top AI-pushing drivers."""
    res = build_bidirectional_feature_explanations(
        flat_feats,
        scan_metrics={
            "neural_perplexity": neural_ppl,
            "fast_detectgpt_curvature": curvature,
            "gltr_top10_pct": gltr_top10,
        },
        ensemble_score_pct=50.0,
    )
    return res["false_positive_drivers"]


def scan_text_internal_ai(
    text: str,
    *,
    stylometric_features: Optional[Dict[str, Any]] = None,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
    local_shap_map: Optional[Dict[str, float]] = None,
    use_neural: bool = True,
    include_desklib: bool = False,
    max_chunks: int = 5,
) -> Dict[str, Any]:
    """Run the 6-Model Open-Source Neural Ensemble AI Scanner + Bidirectional Feature Explainability
    on clean academic prose (View A)."""
    raw = (text or "").strip()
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
            "roberta_openai_pct": None,
            "roberta_academic_pct": None,
            "fast_detectgpt_ai_pct": None,
            "fast_detectgpt_curvature": None,
            "binoculars_ai_pct": None,
            "binoculars_ratio": None,
            "detect_lrr_ai_pct": None,
            "detect_lrr_score": None,
            "neural_perplexity": None,
            "perplexity_burstiness_cv": None,
            "gltr_top10_pct": None,
            "gltr_top100_pct": None,
            "gltr_top1000_pct": None,
            "gltr_gt1000_pct": None,
            "stylometric_ai_pct": 0.0,
            "chunks_analyzed": 0,
            "top_flagged_passages": [],
            "model_scores": [],
            "score_explanation_summary": "Insufficient text length (<80 chars) for AI detection.",
            "feature_contributions": [],
            "top_ai_pushing": [],
            "top_human_pulling": [],
            "false_positive_drivers": [],
            "csv_explain_columns": {},
        }

    feats = stylometric_features if isinstance(stylometric_features, dict) else extract_linguistic_features(raw, use_spacy=False)
    flat = flatten_stylometric_and_ai_columns(feats)
    stylo_pct = _calibrate_stylometric_ai_pct(flat)

    passages = _split_stratified_passages(raw, target_words=240, max_chunks=max_chunks)

    rob_v1: Optional[Dict[str, Any]] = None
    rob_openai: Optional[Dict[str, Any]] = None
    rob_acad: Optional[Dict[str, Any]] = None
    lm_res: Optional[Dict[str, Any]] = None
    turnitin_res: Optional[Dict[str, Any]] = None
    desklib_res: Optional[Dict[str, Any]] = None

    if use_neural and not _is_offline_mode() and passages:
        # 1. Primary Academic-Domain Transformer + RAID #1 SOTA DeBERTa-v3-Large + Comparative Transformers
        rob_acad = _score_seq_classifier(ROBERTA_ACADEMIC_MODEL_ID, passages, max_length=320)
        desklib_res = _score_desklib_resident(passages, max_passages=3)
        rob_v1 = _score_seq_classifier(ROBERTA_AI_V1_MODEL_ID, passages, max_length=320)
        oa_passages = [passages[0], passages[len(passages) // 2], passages[-1]] if len(passages) > 3 else passages
        rob_openai = _score_seq_classifier(ROBERTA_OPENAI_MODEL_ID, oa_passages, max_length=288)
        lm_res = _score_causal_lm_suite(passages)

        # 2. Turnitin-Style Overlapping Sliding-Window Sentence-Aggregator powered by Academic RoBERTa,
        #    cross-calibrated with Desklib DeBERTa-v3-Large when paraphrased-LLM document consensus holds
        desk_prior = float(desklib_res["doc_calibrated_pct"]) / 100.0 if desklib_res else None
        desk_consistent = bool(
            desklib_res
            and float(desklib_res.get("flagged_chunks_pct", 0.0)) >= 66.0
            and (rob_v1 is None or _platt_calibrate_general_pct(float(rob_v1["doc_calibrated_pct"])) >= 50.0)
        )

        def _score_turnitin_windows(win_texts: Sequence[str]) -> List[float]:
            loaded = _load_model_guarded(ROBERTA_ACADEMIC_MODEL_ID, "seq_cls")
            if loaded is None or not win_texts:
                return [0.0 for _ in win_texts]
            tok, mdl, meta = loaded
            ai_idx = int(meta.get("ai_idx", 1))
            import torch

            acad_probs: List[float] = []
            w_list = list(win_texts)
            for s_i in range(0, len(w_list), 4):
                enc = tok(w_list[s_i : s_i + 4], padding=True, truncation=True, max_length=320, return_tensors="pt")
                with torch.no_grad():
                    acad_probs.extend(torch.softmax(mdl(**enc).logits, dim=-1)[:, ai_idx].tolist())
            if desk_prior is not None and desk_consistent:
                return [float(0.35 * float(ap) + 0.65 * desk_prior) if float(ap) < 0.25 else float(0.62 * float(ap) + 0.38 * desk_prior) for ap in acad_probs]
            if desk_prior is not None:
                return [float(0.88 * float(ap) + 0.12 * min(float(ap) + 0.15, desk_prior)) for ap in acad_probs]
            return [float(ap) for ap in acad_probs]

        turnitin_res = compute_turnitin_style_replication(
            raw,
            score_windows_fn=_score_turnitin_windows,
            fallback_ai_pct=rob_acad["doc_calibrated_pct"] if rob_acad else stylo_pct,
            sentence_threshold=0.75,
        )
    else:
        turnitin_res = compute_turnitin_style_replication(
            raw,
            score_windows_fn=None,
            fallback_ai_pct=stylo_pct,
            sentence_threshold=0.75,
        )

    desk_doc_pct = float(desklib_res["doc_calibrated_pct"]) if desklib_res else None
    desk_flagged_pct = float(desklib_res.get("flagged_chunks_pct", 0.0)) if desklib_res else None
    acad_doc_pct = float(rob_acad["doc_calibrated_pct"]) if rob_acad else None
    acad_max_pct = float(rob_acad.get("max_chunk_pct", acad_doc_pct or 0.0)) if rob_acad else None
    v1_doc_pct = float(rob_v1["doc_calibrated_pct"]) if rob_v1 else None

    drillbit_res = compute_drillbit_style_replication(
        flat,
        rob_v1_pct=v1_doc_pct,
        rob_oa_pct=rob_openai["doc_calibrated_pct"] if rob_openai else None,
        rob_acad_pct=acad_doc_pct,
        rob_acad_max_pct=acad_max_pct,
        desklib_pct=desk_doc_pct,
        desklib_flagged_pct=desk_flagged_pct,
        lm_res=lm_res,
        stylo_pct=stylo_pct,
    )
    gptzero_res = compute_gptzero_style_replication(
        flat,
        rob_v1_pct=v1_doc_pct,
        rob_acad_pct=acad_doc_pct,
        rob_acad_max_pct=acad_max_pct,
        desklib_pct=desk_doc_pct,
        desklib_flagged_pct=desk_flagged_pct,
        lm_res=lm_res,
        turnitin_res=turnitin_res,
        stylo_pct=stylo_pct,
    )
    quillbot_res = compute_quillbot_style_replication(
        desklib_chunks=desklib_res["chunk_probs_pct"] if desklib_res else None,
        rob_acad_chunks=rob_acad["chunk_probs_pct"] if rob_acad else None,
        rob_v1_chunks=rob_v1["chunk_probs_pct"] if rob_v1 else None,
        lm_res=lm_res,
        fallback_pct=stylo_pct,
    )

    # v3.0 Multi-Regime Academic-Calibrated SOTA Ensemble:
    active_names: List[str] = []
    if desklib_res:
        active_names.append("Desklib-DeBERTa-v3-Large")
    if rob_acad:
        active_names.append("RoBERTa-Academic")
    if rob_v1:
        active_names.append("RoBERTa-AI-v1-Calibrated")
    if rob_openai:
        active_names.append("RoBERTa-OpenAI")
    if lm_res:
        active_names.extend(["Fast-DetectGPT", "Binoculars-Lite", "DetectLRR"])

    zs_terms: List[Tuple[float, float]] = []
    if lm_res:
        zs_terms.append((0.45, float(lm_res["fast_detectgpt_ai_pct"])))
        if lm_res.get("binoculars_ai_pct") is not None:
            zs_terms.append((0.35, float(lm_res["binoculars_ai_pct"])))
        if lm_res.get("detect_lrr_ai_pct") is not None:
            zs_terms.append((0.20, float(lm_res["detect_lrr_ai_pct"])))
    p_zs = (sum(w * v for w, v in zs_terms) / sum(w for w, _ in zs_terms)) if zs_terms else stylo_pct
    p_gen_cal = _platt_calibrate_general_pct(v1_doc_pct) if v1_doc_pct is not None else stylo_pct

    if desk_doc_pct is not None and acad_doc_pct is not None:
        dk_flg = float(desk_flagged_pct or 0.0)
        ac_max = float(acad_max_pct if acad_max_pct is not None else acad_doc_pct)
        if desk_doc_pct >= 65.0 and acad_doc_pct >= 65.0:
            # Regime 1: Dual-backbone high-confidence LLM agreement
            combined = 0.52 * float(desklib_res["mean_ai_pct"]) + 0.45 * float(rob_acad["mean_ai_pct"]) + 0.03 * max(p_gen_cal, p_zs)
        elif desk_doc_pct >= 70.0 and dk_flg >= 66.0 and p_gen_cal >= 55.0:
            # Regime 2: Paraphrased / humanized LLM consensus (multi-passage DeBERTa + calibrated RoBERTa-v1)
            combined = 0.68 * desk_doc_pct + 0.22 * p_gen_cal + 0.06 * p_zs + 0.04 * stylo_pct
        elif acad_doc_pct < 5.0 and ac_max < 25.0 and dk_flg < 66.0:
            # Regime 3: In-domain Academic RoBERTa confirms Human across all chapters; dampen isolated boilerplate spike
            combined = 0.58 * acad_doc_pct + 0.26 * desk_doc_pct + 0.06 * p_gen_cal + 0.06 * p_zs + 0.04 * stylo_pct
        else:
            # Regime 4: Mixed human/AI or multi-chunk structural false-positive candidate
            combined = 0.44 * desk_doc_pct + 0.42 * acad_doc_pct + 0.06 * p_gen_cal + 0.05 * p_zs + 0.03 * stylo_pct
    elif acad_doc_pct is not None:
        combined = 0.72 * acad_doc_pct + 0.14 * p_gen_cal + 0.09 * p_zs + 0.05 * stylo_pct
    elif desk_doc_pct is not None:
        combined = 0.76 * desk_doc_pct + 0.10 * p_gen_cal + 0.09 * p_zs + 0.05 * stylo_pct
    elif v1_doc_pct is not None:
        combined = 0.65 * p_gen_cal + 0.25 * p_zs + 0.10 * stylo_pct
    else:
        combined = stylo_pct

    combined_pct = round(max(0.0, min(100.0, combined)), 2)
    band = classify_internal_ai_band(combined_pct)

    if len(active_names) >= 4:
        engine = f"arh_calibrated_sota_v3 ({' + '.join(active_names)})"
    elif active_names:
        engine = f"arh_calibrated_v3 ({' + '.join(active_names)})"
    else:
        engine = "arh_statistical_fallback_v3"

    # Build top highlighted passages with calibrated per-passage ensemble scores
    chunk_rows: List[Dict[str, Any]] = []
    for idx, (word_off, ptxt) in enumerate(passages):
        dk = desklib_res["chunk_probs_pct"][idx] if (desklib_res and idx < len(desklib_res["chunk_probs_pct"])) else desk_doc_pct
        r1 = rob_v1["chunk_probs_pct"][idx] if (rob_v1 and idx < len(rob_v1["chunk_probs_pct"])) else None
        r2 = rob_openai["chunk_probs_pct"][idx] if (rob_openai and idx < len(rob_openai["chunk_probs_pct"])) else None
        r3 = rob_acad["chunk_probs_pct"][idx] if (rob_acad and idx < len(rob_acad["chunk_probs_pct"])) else None
        fd = lm_res["chunk_fd_pcts"][idx] if (lm_res and idx < len(lm_res["chunk_fd_pcts"])) else None
        bi = lm_res["chunk_bino_pcts"][idx] if (lm_res and idx < len(lm_res["chunk_bino_pcts"])) else None
        ppl = lm_res["chunk_ppls"][idx] if (lm_res and idx < len(lm_res["chunk_ppls"])) else None

        c_terms = []
        if dk is not None:
            c_terms.append((0.46, dk))
        if r3 is not None:
            c_terms.append((0.42, r3))
        if r1 is not None:
            c_terms.append((0.05, _platt_calibrate_general_pct(r1)))
        if fd is not None:
            c_terms.append((0.04, fd))
        if bi is not None:
            c_terms.append((0.03, bi))
        c_score = round(sum(w * v for w, v in c_terms) / sum(w for w, _ in c_terms), 2) if c_terms else combined_pct

        chunk_rows.append(
            {
                "chunk_index": idx + 1,
                "word_offset": word_off,
                "chunk_ai_pct": c_score,
                "desklib_pct": dk,
                "roberta_pct": r1,
                "roberta_openai_pct": r2,
                "roberta_academic_pct": r3,
                "fast_detectgpt_pct": fd,
                "binoculars_pct": bi,
                "neural_perplexity": ppl,
                "excerpt_preview": ptxt[:420] + ("..." if len(ptxt) > 420 else ""),
            }
        )
    chunk_rows.sort(key=lambda x: x["chunk_ai_pct"], reverse=True)

    # Full bidirectional feature attribution (explains BOTH high AND low scores!)
    scan_metrics_for_explain = {
        "neural_perplexity": lm_res["neural_perplexity"] if lm_res else None,
        "perplexity_burstiness_cv": lm_res["perplexity_burstiness_cv"] if lm_res else None,
        "fast_detectgpt_curvature": lm_res["fast_detectgpt_curvature"] if lm_res else None,
        "binoculars_ratio": lm_res.get("binoculars_ratio") if lm_res else None,
        "detect_lrr_score": lm_res.get("detect_lrr_score") if lm_res else None,
        "gltr_top10_pct": lm_res["gltr_top10_pct"] if lm_res else None,
    }
    bidir = build_bidirectional_feature_explanations(
        flat,
        scan_metrics=scan_metrics_for_explain,
        corpus_baselines=corpus_baselines,
        local_shap_map=local_shap_map,
        ensemble_score_pct=combined_pct,
    )

    model_scores = _build_per_model_explanations(
        rob_v1=rob_v1,
        rob_openai=rob_openai,
        rob_acad=rob_acad,
        lm_res=lm_res,
        stylo_pct=stylo_pct,
        top_up=bidir["top_ai_pushing"],
        top_down=bidir["top_human_pulling"],
        desklib_res=desklib_res,
    )

    return {
        "scanner_version": AI_SCANNER_VERSION,
        "scanner_engine": engine,
        "models_used": {
            "desklib_deberta": DESKLIB_MODEL_ID if desklib_res else None,
            "roberta_academic": ROBERTA_ACADEMIC_MODEL_ID if rob_acad else None,
            "roberta_ai_v1": ROBERTA_AI_V1_MODEL_ID if rob_v1 else None,
            "roberta_openai": ROBERTA_OPENAI_MODEL_ID if rob_openai else None,
            "fast_detectgpt_performer": PERFORMER_LM_MODEL_ID if lm_res else None,
            "binoculars_observer": OBSERVER_LM_MODEL_ID if (lm_res and lm_res.get("binoculars_ai_pct") is not None) else None,
        },
        "internal_ai_score_pct": combined_pct,
        "internal_ai_band": band,
        "internal_ai_fp_flag": 1 if combined_pct >= 50.0 else 0,
        # Individual detector scores & sub-metrics
        "roberta_ai_pct": rob_v1["mean_ai_pct"] if rob_v1 else None,
        "roberta_max_chunk_pct": rob_v1["max_chunk_pct"] if rob_v1 else None,
        "roberta_min_chunk_pct": rob_v1.get("min_chunk_pct") if rob_v1 else None,
        "roberta_chunk_sd": rob_v1.get("chunk_sd") if rob_v1 else None,
        "roberta_flagged_chunks_pct": rob_v1["flagged_chunks_pct"] if rob_v1 else None,
        "roberta_openai_pct": rob_openai["mean_ai_pct"] if rob_openai else None,
        "roberta_openai_max_chunk_pct": rob_openai["max_chunk_pct"] if rob_openai else None,
        "roberta_openai_flagged_chunks_pct": rob_openai["flagged_chunks_pct"] if rob_openai else None,
        "roberta_academic_pct": rob_acad["mean_ai_pct"] if rob_acad else None,
        "roberta_academic_max_chunk_pct": rob_acad["max_chunk_pct"] if rob_acad else None,
        "roberta_academic_flagged_chunks_pct": rob_acad["flagged_chunks_pct"] if rob_acad else None,
        "fast_detectgpt_ai_pct": lm_res["fast_detectgpt_ai_pct"] if lm_res else None,
        "fast_detectgpt_curvature": lm_res["fast_detectgpt_curvature"] if lm_res else None,
        "binoculars_ai_pct": lm_res.get("binoculars_ai_pct") if lm_res else None,
        "binoculars_ratio": lm_res.get("binoculars_ratio") if lm_res else None,
        "observer_perplexity": lm_res.get("observer_perplexity") if lm_res else None,
        "detect_lrr_ai_pct": lm_res.get("detect_lrr_ai_pct") if lm_res else None,
        "detect_lrr_score": lm_res.get("detect_lrr_score") if lm_res else None,
        "neural_perplexity": lm_res["neural_perplexity"] if lm_res else None,
        "perplexity_min": lm_res.get("perplexity_min") if lm_res else None,
        "perplexity_max": lm_res.get("perplexity_max") if lm_res else None,
        "perplexity_sd": lm_res.get("perplexity_sd") if lm_res else None,
        "perplexity_burstiness_cv": lm_res["perplexity_burstiness_cv"] if lm_res else None,
        "gltr_top10_pct": lm_res["gltr_top10_pct"] if lm_res else None,
        "gltr_top100_pct": lm_res["gltr_top100_pct"] if lm_res else None,
        "gltr_top1000_pct": lm_res["gltr_top1000_pct"] if lm_res else None,
        "gltr_gt1000_pct": lm_res["gltr_gt1000_pct"] if lm_res else None,
        "stylometric_ai_pct": round(stylo_pct, 2),
        "chunks_analyzed": len(passages),
        "top_flagged_passages": chunk_rows[:4],
        "model_scores": model_scores,
        # Full bidirectional explainability
        "score_explanation_summary": bidir["score_explanation_summary"],
        "feature_contributions": bidir["feature_contributions"],
        "top_ai_pushing": bidir["top_ai_pushing"],
        "top_human_pulling": bidir["top_human_pulling"],
        "false_positive_drivers": bidir["false_positive_drivers"],
        "csv_explain_columns": bidir["csv_explain_columns"],
        # Commercial-Style Open-Source Architectural Replications (transparently labelled!)
        "commercial_replications": {
            "turnitin_style": {k: v for k, v in (turnitin_res or {}).items() if k != "sentence_probs"},
            "drillbit_style": drillbit_res,
            "gptzero_style": gptzero_res,
            "quillbot_style": quillbot_res,
            "desklib_deberta": desklib_res,
        },
        "turnitin_style_coverage_pct": turnitin_res["coverage_pct"] if turnitin_res else None,
        "turnitin_style_flag": turnitin_res["operational_flag"] if turnitin_res else None,
        "turnitin_style_status": turnitin_res["status"] if turnitin_res else None,
        "drillbit_style_ai_pct": drillbit_res["ai_pct"] if drillbit_res else None,
        "drillbit_style_flag": drillbit_res["flag"] if drillbit_res else None,
        "gptzero_style_ai_pct": gptzero_res["ai_pct"] if gptzero_res else None,
        "gptzero_style_class": gptzero_res["classification"] if gptzero_res else None,
        "gptzero_style_flag": gptzero_res["flag"] if gptzero_res else None,
        "quillbot_style_ai_pct": quillbot_res["ai_pct"] if quillbot_res else None,
        "quillbot_style_ai_generated_pct": quillbot_res["ai_generated_pct"] if quillbot_res else None,
        "quillbot_style_ai_refined_pct": quillbot_res["ai_refined_pct"] if quillbot_res else None,
        "quillbot_style_human_pct": quillbot_res["human_pct"] if quillbot_res else None,
        "quillbot_style_flag": quillbot_res["flag"] if quillbot_res else None,
        "desklib_deberta_ai_pct": desklib_res.get("doc_calibrated_pct", desklib_res["mean_ai_pct"]) if desklib_res else None,
        "desklib_deberta_flag": desklib_res["flag"] if desklib_res else None,
        "desklib_deberta_max_chunk_pct": desklib_res.get("max_chunk_pct") if desklib_res else None,
        "desklib_deberta_flagged_chunks_pct": desklib_res.get("flagged_chunks_pct") if desklib_res else None,
    }


def _flag_or_blank(val: Any, threshold: float = 50.0) -> Any:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return 1 if float(val) >= threshold else 0
    return ""


def flatten_internal_ai_columns(
    doc_or_scan: Any,
    *,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Flatten EVERY open-source AI detector score, sub-feature, per-model explanation,
    commercial-style replication pillar/breakdown, and ALL 25 per-document signed feature
    attributions (exact OOF SHAP when available, else corpus-calibrated Z-attribution)
    into flat CSV columns. Accepts either a DocumentFile ORM instance or a raw scan dict."""
    if isinstance(doc_or_scan, dict):
        scan = dict(doc_or_scan)
        score = scan.get("internal_ai_score_pct", "")
        band = scan.get("internal_ai_band", "")
        flat_feats: Dict[str, Any] = {}
        local_shap: Optional[Dict[str, float]] = None
        oof_prob: Any = ""
    else:
        doc = doc_or_scan
        scan = dict(doc.internal_ai_scan_json) if isinstance(doc.internal_ai_scan_json, dict) else {}
        if doc.internal_ai_score_pct is None and not scan:
            return {col: "" for col in INTERNAL_AI_CSV_COLUMNS}
        score = doc.internal_ai_score_pct if doc.internal_ai_score_pct is not None else scan.get("internal_ai_score_pct", "")
        band = doc.internal_ai_band or scan.get("internal_ai_band", "")
        flat_feats = flatten_stylometric_and_ai_columns(doc.stylometric_features) if isinstance(doc.stylometric_features, dict) else {}
        local_shap_obj = doc.local_shap_json if isinstance(doc.local_shap_json, dict) else {}
        local_shap = local_shap_obj.get("feature_shap") if isinstance(local_shap_obj.get("feature_shap"), dict) else None
        raw_oof = local_shap_obj.get("oof_pred_prob")
        oof_prob = round(float(raw_oof) * 100.0, 2) if isinstance(raw_oof, (int, float)) else ""

    # Lazily compute bidirectional explainability & per-feature signed attributions so NO row is ever blank
    bidir = build_bidirectional_feature_explanations(
        flat_feats,
        scan_metrics=scan,
        corpus_baselines=corpus_baselines,
        local_shap_map=local_shap,
        ensemble_score_pct=float(score) if isinstance(score, (int, float)) else 0.0,
    )
    csv_exp = bidir["csv_explain_columns"]
    contrib_list = bidir.get("feature_contributions") or []
    contrib_by_key = {c["feature"]: c for c in contrib_list if isinstance(c, dict) and c.get("feature")}
    score_summary = scan.get("score_explanation_summary") or bidir.get("score_explanation_summary") or ""

    # Synthesize per-model explanations if missing on older cached scans
    model_scores_list = scan.get("model_scores")
    if not isinstance(model_scores_list, list) or not model_scores_list:
        rob_v1_s = (
            {
                "mean_ai_pct": float(scan["roberta_ai_pct"]),
                "max_chunk_pct": float(scan.get("roberta_max_chunk_pct") or scan["roberta_ai_pct"]),
                "flagged_chunks_pct": float(scan.get("roberta_flagged_chunks_pct") or 0.0),
            }
            if scan.get("roberta_ai_pct") is not None
            else None
        )
        rob_oa_s = (
            {
                "mean_ai_pct": float(scan["roberta_openai_pct"]),
                "max_chunk_pct": float(scan.get("roberta_openai_max_chunk_pct") or scan["roberta_openai_pct"]),
                "flagged_chunks_pct": float(scan.get("roberta_openai_flagged_chunks_pct") or 0.0),
            }
            if scan.get("roberta_openai_pct") is not None
            else None
        )
        rob_ac_s = (
            {
                "mean_ai_pct": float(scan["roberta_academic_pct"]),
                "max_chunk_pct": float(scan.get("roberta_academic_max_chunk_pct") or scan["roberta_academic_pct"]),
                "flagged_chunks_pct": float(scan.get("roberta_academic_flagged_chunks_pct") or 0.0),
            }
            if scan.get("roberta_academic_pct") is not None
            else None
        )
        lm_s = (
            {
                "fast_detectgpt_ai_pct": float(scan.get("fast_detectgpt_ai_pct") or 0.0),
                "fast_detectgpt_curvature": float(scan.get("fast_detectgpt_curvature") or 0.0),
                "binoculars_ai_pct": scan.get("binoculars_ai_pct"),
                "binoculars_ratio": scan.get("binoculars_ratio"),
                "detect_lrr_ai_pct": scan.get("detect_lrr_ai_pct"),
                "detect_lrr_score": scan.get("detect_lrr_score"),
                "neural_perplexity": float(scan.get("neural_perplexity") or 0.0),
                "gltr_top10_pct": float(scan.get("gltr_top10_pct") or 0.0),
                "gltr_top100_pct": float(scan.get("gltr_top100_pct") or 0.0),
            }
            if scan.get("fast_detectgpt_ai_pct") is not None
            else None
        )
        model_scores_list = _build_per_model_explanations(
            rob_v1=rob_v1_s,
            rob_openai=rob_oa_s,
            rob_acad=rob_ac_s,
            lm_res=lm_s,
            stylo_pct=float(scan.get("stylometric_ai_pct") or 0.0),
            top_up=bidir["top_ai_pushing"],
            top_down=bidir["top_human_pulling"],
        )
    ms_why = {m.get("key"): m.get("why", "") for m in (model_scores_list or []) if isinstance(m, dict)}

    # Lazily compute DrillBit-Style, GPTZero-Style, and QuillBot-Style for older cached v2.0 scans
    creps = dict(scan.get("commercial_replications") or {}) if isinstance(scan.get("commercial_replications"), dict) else {}
    if not creps and (scan.get("roberta_ai_pct") is not None or scan.get("fast_detectgpt_ai_pct") is not None):
        creps = _synthesize_lazy_commercial_replications(scan, flat_feats)

    t_rep = creps.get("turnitin_style") if isinstance(creps.get("turnitin_style"), dict) else {}
    d_rep = creps.get("drillbit_style") if isinstance(creps.get("drillbit_style"), dict) else {}
    g_rep = creps.get("gptzero_style") if isinstance(creps.get("gptzero_style"), dict) else {}
    q_rep = creps.get("quillbot_style") if isinstance(creps.get("quillbot_style"), dict) else {}
    dk_rep = creps.get("desklib_deberta") if isinstance(creps.get("desklib_deberta"), dict) else {}
    d_comp = d_rep.get("components") if isinstance(d_rep.get("components"), dict) else {}
    d_pil = d_rep.get("pillars") if isinstance(d_rep.get("pillars"), dict) else {}

    def _v(key: str) -> Any:
        val = scan.get(key)
        return val if val is not None else ""

    def _rv(d: Dict[str, Any], key: str, top_key: Optional[str] = None, alt_key: Optional[str] = None) -> Any:
        v = d.get(key)
        if v is None and alt_key:
            v = d.get(alt_key)
        if v is None and top_key:
            v = scan.get(top_key)
        return v if v is not None else ""

    passages_cached = scan.get("top_flagged_passages") if isinstance(scan.get("top_flagged_passages"), list) else []
    rob_chunks_cached = [float(p["roberta_pct"]) for p in passages_cached if isinstance(p, dict) and p.get("roberta_pct") is not None]
    ppl_chunks_cached = [float(p["neural_perplexity"]) for p in passages_cached if isinstance(p, dict) and p.get("neural_perplexity") is not None]

    rob_min = scan.get("roberta_min_chunk_pct")
    if rob_min is None and rob_chunks_cached:
        rob_min = round(min(rob_chunks_cached), 2)
    rob_sd = scan.get("roberta_chunk_sd")
    if rob_sd is None and len(rob_chunks_cached) >= 2:
        rob_sd = round(statistics.stdev(rob_chunks_cached), 2)

    ppl_min = scan.get("perplexity_min")
    if ppl_min is None and ppl_chunks_cached:
        ppl_min = round(min(ppl_chunks_cached), 2)
    ppl_max = scan.get("perplexity_max")
    if ppl_max is None and ppl_chunks_cached:
        ppl_max = round(max(ppl_chunks_cached), 2)
    ppl_sd = scan.get("perplexity_sd")
    if ppl_sd is None and len(ppl_chunks_cached) >= 2:
        ppl_sd = round(statistics.stdev(ppl_chunks_cached), 2)

    rob_v1 = scan.get("roberta_ai_pct")
    rob_oa = scan.get("roberta_openai_pct")
    rob_ac = scan.get("roberta_academic_pct")
    fd = scan.get("fast_detectgpt_ai_pct")
    bi = scan.get("binoculars_ai_pct")
    lrr = scan.get("detect_lrr_ai_pct")
    st = scan.get("stylometric_ai_pct")

    out_row: Dict[str, Any] = {
        "internal_ai_score_pct": score,
        "internal_ai_band": band,
        "internal_ai_fp_flag": scan.get("internal_ai_fp_flag", _flag_or_blank(score)),
        "internal_chunks_analyzed": _v("chunks_analyzed"),
        "internal_score_explanation_summary": score_summary,
        # Detector 1: RoBERTa-AI-v1
        "internal_roberta_ai_pct": _v("roberta_ai_pct"),
        "internal_roberta_max_chunk_pct": _v("roberta_max_chunk_pct"),
        "internal_roberta_min_chunk_pct": rob_min if rob_min is not None else "",
        "internal_roberta_chunk_sd": rob_sd if rob_sd is not None else "",
        "internal_roberta_flagged_chunks_pct": _v("roberta_flagged_chunks_pct"),
        "internal_roberta_ai_flag": _flag_or_blank(rob_v1),
        "internal_roberta_ai_why": ms_why.get("roberta_ai_v1", ""),
        # Detector 2: RoBERTa-OpenAI
        "internal_roberta_openai_pct": _v("roberta_openai_pct"),
        "internal_roberta_openai_max_chunk_pct": _v("roberta_openai_max_chunk_pct"),
        "internal_roberta_openai_flagged_chunks_pct": _v("roberta_openai_flagged_chunks_pct"),
        "internal_roberta_openai_flag": _flag_or_blank(rob_oa),
        "internal_roberta_openai_why": ms_why.get("roberta_openai", ""),
        # Detector 3: RoBERTa-Academic
        "internal_roberta_academic_pct": _v("roberta_academic_pct"),
        "internal_roberta_academic_max_chunk_pct": _v("roberta_academic_max_chunk_pct"),
        "internal_roberta_academic_flagged_chunks_pct": _v("roberta_academic_flagged_chunks_pct"),
        "internal_roberta_academic_flag": _flag_or_blank(rob_ac),
        "internal_roberta_academic_why": ms_why.get("roberta_academic", ""),
        # Detector 4: Fast-DetectGPT
        "internal_fast_detectgpt_ai_pct": _v("fast_detectgpt_ai_pct"),
        "internal_fast_detectgpt_curvature": _v("fast_detectgpt_curvature"),
        "internal_fast_detectgpt_flag": _flag_or_blank(fd),
        "internal_fast_detectgpt_why": ms_why.get("fast_detectgpt", ""),
        # Detector 5: Binoculars-Lite
        "internal_binoculars_ai_pct": _v("binoculars_ai_pct"),
        "internal_binoculars_ratio": _v("binoculars_ratio"),
        "internal_observer_perplexity": _v("observer_perplexity"),
        "internal_binoculars_flag": _flag_or_blank(bi),
        "internal_binoculars_why": ms_why.get("binoculars", ""),
        # Detector 6: DetectLRR + GLTR + Neural Perplexity
        "internal_detect_lrr_ai_pct": _v("detect_lrr_ai_pct"),
        "internal_detect_lrr_score": _v("detect_lrr_score"),
        "internal_detect_lrr_flag": _flag_or_blank(lrr),
        "internal_detect_lrr_why": ms_why.get("detect_lrr", ""),
        "internal_neural_perplexity": _v("neural_perplexity"),
        "internal_perplexity_min": ppl_min if ppl_min is not None else "",
        "internal_perplexity_max": ppl_max if ppl_max is not None else "",
        "internal_perplexity_sd": ppl_sd if ppl_sd is not None else "",
        "internal_perplexity_burstiness_cv": _v("perplexity_burstiness_cv"),
        "internal_gltr_top10_pct": _v("gltr_top10_pct"),
        "internal_gltr_top100_pct": _v("gltr_top100_pct"),
        "internal_gltr_top1000_pct": _v("gltr_top1000_pct"),
        "internal_gltr_gt1000_pct": _v("gltr_gt1000_pct"),
        # Detector 7: Stylometric Baseline
        "internal_stylometric_ai_pct": _v("stylometric_ai_pct"),
        "internal_stylometric_flag": _flag_or_blank(st),
        "internal_stylometric_why": ms_why.get("stylometric_baseline", ""),
        # Explainability qualitative levels & summaries
        "explain_perplexity_level": csv_exp.get("explain_perplexity_level", ""),
        "explain_burstiness_level": csv_exp.get("explain_burstiness_level", ""),
        "explain_lexical_diversity_level": csv_exp.get("explain_lexical_diversity_level", ""),
        "explain_formality_level": csv_exp.get("explain_formality_level", ""),
        "explain_syntactic_complexity_level": csv_exp.get("explain_syntactic_complexity_level", ""),
        "explain_kenyan_framing_level": csv_exp.get("explain_kenyan_framing_level", ""),
        "explain_top_ai_pushing_features": csv_exp.get("explain_top_ai_pushing_features", ""),
        "explain_top_human_pulling_features": csv_exp.get("explain_top_human_pulling_features", ""),
        "explain_attribution_source": "out_of_fold_shap" if local_shap else "corpus_z_attribution",
        "explain_oof_fp_prob_pct": oof_prob,
        "internal_scanner_engine": _v("scanner_engine"),
        # Commercial-style open-source replications + all individual pillar/sub-feature metrics
        "turnitin_style_coverage_pct": _rv(t_rep, "coverage_pct", "turnitin_style_coverage_pct"),
        "turnitin_style_flag": _rv(t_rep, "operational_flag", "turnitin_style_flag", "flag"),
        "turnitin_style_status": _rv(t_rep, "status", "turnitin_style_status"),
        "turnitin_style_flagged_sentences": _rv(t_rep, "flagged_sentences"),
        "turnitin_style_total_sentences": _rv(t_rep, "evaluated_sentences", None, "total_sentences"),
        "turnitin_style_windows_evaluated": _rv(t_rep, "windows_evaluated"),
        "turnitin_style_mean_window_prob_pct": _rv(t_rep, "mean_window_prob_pct"),
        "turnitin_style_why": _rv(t_rep, "why", None, "explanation"),
        "drillbit_style_ai_pct": _rv(d_rep, "ai_pct", "drillbit_style_ai_pct"),
        "drillbit_style_flag": _rv(d_rep, "flag", "drillbit_style_flag"),
        "drillbit_style_pillar_transformer_pct": d_comp.get("transformer_pillar_pct", d_pil.get("transformer_pct", "")),
        "drillbit_style_pillar_ppl_burst_pct": d_comp.get("perplexity_burstiness_pillar_pct", d_pil.get("perplexity_burstiness_pct", "")),
        "drillbit_style_pillar_stylometry_pct": d_comp.get("stylometric_uniformity_pillar_pct", d_pil.get("stylometric_uniformity_pct", "")),
        "drillbit_style_pillar_ngram_cohesion_pct": d_comp.get("ngram_cohesion_pillar_pct", d_pil.get("ngram_cohesion_pct", "")),
        "drillbit_style_why": _rv(d_rep, "why", None, "explanation"),
        "gptzero_style_ai_pct": _rv(g_rep, "ai_pct", "gptzero_style_ai_pct"),
        "gptzero_style_class": _rv(g_rep, "classification", "gptzero_style_class"),
        "gptzero_style_flag": _rv(g_rep, "flag", "gptzero_style_flag"),
        "gptzero_style_mean_perplexity": _rv(g_rep, "mean_perplexity"),
        "gptzero_style_ppl_burstiness_sd": _rv(g_rep, "ppl_burstiness_sd"),
        "gptzero_style_flagged_sent_pct": _rv(g_rep, "flagged_sentences_pct"),
        "gptzero_style_why": _rv(g_rep, "why", None, "explanation"),
        "quillbot_style_ai_pct": _rv(q_rep, "ai_pct", "quillbot_style_ai_pct"),
        "quillbot_style_ai_generated_pct": _rv(q_rep, "ai_generated_pct", "quillbot_style_ai_generated_pct"),
        "quillbot_style_ai_refined_pct": _rv(q_rep, "ai_refined_pct", "quillbot_style_ai_refined_pct"),
        "quillbot_style_human_pct": _rv(q_rep, "human_pct", "quillbot_style_human_pct"),
        "quillbot_style_flag": _rv(q_rep, "flag", "quillbot_style_flag"),
        "quillbot_style_why": _rv(q_rep, "why", None, "explanation"),
        "desklib_deberta_ai_pct": _rv(dk_rep, "mean_ai_pct", "desklib_deberta_ai_pct"),
        "desklib_deberta_flag": _rv(dk_rep, "flag", "desklib_deberta_flag"),
        "desklib_deberta_max_chunk_pct": _rv(dk_rep, "max_chunk_pct"),
        "desklib_deberta_flagged_chunks_pct": _rv(dk_rep, "flagged_chunks_pct"),
    }

    # Populate ALL 25 per-document signed feature attributions (exact OOF SHAP if present, else corpus Z-attribution)
    for col in FEATURE_ATTRIBUTION_CSV_COLUMNS:
        fkey = col[len("attr_"):]
        fc = contrib_by_key.get(fkey)
        if fc is not None:
            val = fc.get("shap_value") if fc.get("shap_value") is not None else fc.get("signed_contribution")
            out_row[col] = round(float(val), 4) if isinstance(val, (int, float)) and math.isfinite(val) else ""
        else:
            out_row[col] = ""

    return out_row


def _synthesize_lazy_commercial_replications(
    scan: Dict[str, Any],
    flat_feats: Dict[str, Any],
) -> Dict[str, Any]:
    """Lazily compute DrillBit-Style, GPTZero-Style & QuillBot-Style from cached v2.0 scan outputs
    (Turnitin-Style overlapping sliding windows activate automatically on v2.1 scan/re-scan)."""
    passages = scan.get("top_flagged_passages") if isinstance(scan.get("top_flagged_passages"), list) else []
    chunk_ppls = [float(ch["neural_perplexity"]) for ch in passages if isinstance(ch, dict) and ch.get("neural_perplexity") is not None]
    chunk_fd = [float(ch["fast_detectgpt_pct"]) for ch in passages if isinstance(ch, dict) and ch.get("fast_detectgpt_pct") is not None]
    chunk_bi = [float(ch["binoculars_pct"]) for ch in passages if isinstance(ch, dict) and ch.get("binoculars_pct") is not None]
    rob_chunks = [float(ch["roberta_pct"]) for ch in passages if isinstance(ch, dict) and ch.get("roberta_pct") is not None]

    lm_cached = (
        {
            "fast_detectgpt_ai_pct": float(scan.get("fast_detectgpt_ai_pct") or 0.0),
            "binoculars_ai_pct": scan.get("binoculars_ai_pct"),
            "detect_lrr_ai_pct": scan.get("detect_lrr_ai_pct"),
            "neural_perplexity": float(scan.get("neural_perplexity") or 0.0),
            "perplexity_burstiness_cv": float(scan.get("perplexity_burstiness_cv") or 0.0),
            "gltr_top10_pct": float(scan.get("gltr_top10_pct") or 60.0),
            "chunk_ppls": chunk_ppls,
            "chunk_fd_pcts": chunk_fd,
            "chunk_bino_pcts": chunk_bi,
        }
        if scan.get("fast_detectgpt_ai_pct") is not None or scan.get("neural_perplexity") is not None
        else None
    )
    rob_v1_pct = float(scan["roberta_ai_pct"]) if scan.get("roberta_ai_pct") is not None else None
    rob_oa_pct = float(scan["roberta_openai_pct"]) if scan.get("roberta_openai_pct") is not None else None
    rob_ac_pct = float(scan["roberta_academic_pct"]) if scan.get("roberta_academic_pct") is not None else None
    stylo_pct = float(scan.get("stylometric_ai_pct") or 0.0)

    d_lazy = compute_drillbit_style_replication(
        flat_feats,
        rob_v1_pct=rob_v1_pct,
        rob_oa_pct=rob_oa_pct,
        lm_res=lm_cached,
        stylo_pct=stylo_pct,
    )
    g_lazy = compute_gptzero_style_replication(
        flat_feats,
        rob_v1_pct=rob_v1_pct,
        rob_acad_pct=rob_ac_pct,
        lm_res=lm_cached,
        turnitin_res=None,
        stylo_pct=stylo_pct,
    )
    q_lazy = compute_quillbot_style_replication(
        rob_v1_chunks=rob_chunks or ([rob_v1_pct] if rob_v1_pct is not None else None),
        lm_res=lm_cached,
        fallback_pct=float(scan.get("internal_ai_score_pct") or stylo_pct),
    )
    return {
        "turnitin_style": None,
        "drillbit_style": d_lazy,
        "gptzero_style": g_lazy,
        "quillbot_style": q_lazy,
        "desklib_deberta": None,
    }


def enrich_scan_with_live_explainability(
    db: Session,
    doc: DocumentFile,
    scan: Dict[str, Any],
    *,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Ensure any cached or fresh AI scan payload includes up-to-date corpus-calibrated
    bidirectional feature contributions and out-of-fold SHAP values (when available)."""
    out = dict(scan or {})
    flat = flatten_stylometric_and_ai_columns(doc.stylometric_features) if isinstance(doc.stylometric_features, dict) else {}
    local_shap = (doc.local_shap_json or {}).get("feature_shap") if isinstance(doc.local_shap_json, dict) else None
    baselines = corpus_baselines if corpus_baselines is not None else _get_corpus_feature_baselines(db)
    score = float(out.get("internal_ai_score_pct") or doc.internal_ai_score_pct or 0.0)

    bidir = build_bidirectional_feature_explanations(
        flat,
        scan_metrics=out,
        corpus_baselines=baselines,
        local_shap_map=local_shap,
        ensemble_score_pct=score,
    )
    out["score_explanation_summary"] = bidir["score_explanation_summary"]
    out["feature_contributions"] = bidir["feature_contributions"]
    out["top_ai_pushing"] = bidir["top_ai_pushing"]
    out["top_human_pulling"] = bidir["top_human_pulling"]
    out["false_positive_drivers"] = bidir["false_positive_drivers"]
    out["csv_explain_columns"] = bidir["csv_explain_columns"]
    out["has_out_of_fold_shap"] = bool(local_shap)
    out["shap_model_name"] = (doc.local_shap_json or {}).get("model_name") if isinstance(doc.local_shap_json, dict) else None
    out["shap_target_detector"] = (doc.local_shap_json or {}).get("target_detector") if isinstance(doc.local_shap_json, dict) else None

    if not out.get("model_scores"):
        # Synthesize model_scores cleanly for v1 cached scans too
        rob_v1 = (
            {
                "mean_ai_pct": out["roberta_ai_pct"],
                "max_chunk_pct": out.get("roberta_max_chunk_pct") or out["roberta_ai_pct"],
                "flagged_chunks_pct": out.get("roberta_flagged_chunks_pct") or 0.0,
            }
            if out.get("roberta_ai_pct") is not None
            else None
        )
        rob_oa = (
            {
                "mean_ai_pct": out["roberta_openai_pct"],
                "max_chunk_pct": out.get("roberta_openai_max_chunk_pct") or out["roberta_openai_pct"],
                "flagged_chunks_pct": 0.0,
            }
            if out.get("roberta_openai_pct") is not None
            else None
        )
        rob_ac = (
            {
                "mean_ai_pct": out["roberta_academic_pct"],
                "max_chunk_pct": out.get("roberta_academic_max_chunk_pct") or out["roberta_academic_pct"],
                "flagged_chunks_pct": 0.0,
            }
            if out.get("roberta_academic_pct") is not None
            else None
        )
        lm_res = (
            {
                "fast_detectgpt_ai_pct": out.get("fast_detectgpt_ai_pct") or 0.0,
                "fast_detectgpt_curvature": out.get("fast_detectgpt_curvature") or 0.0,
                "binoculars_ai_pct": out.get("binoculars_ai_pct"),
                "binoculars_ratio": out.get("binoculars_ratio"),
                "detect_lrr_ai_pct": out.get("detect_lrr_ai_pct"),
                "detect_lrr_score": out.get("detect_lrr_score"),
                "neural_perplexity": out.get("neural_perplexity") or 0.0,
                "gltr_top10_pct": out.get("gltr_top10_pct") or 0.0,
                "gltr_top100_pct": out.get("gltr_top100_pct") or 0.0,
            }
            if out.get("fast_detectgpt_ai_pct") is not None
            else None
        )
        out["model_scores"] = _build_per_model_explanations(
            rob_v1=rob_v1,
            rob_openai=rob_oa,
            rob_acad=rob_ac,
            lm_res=lm_res,
            stylo_pct=float(out.get("stylometric_ai_pct") or 0.0),
            top_up=bidir["top_ai_pushing"],
            top_down=bidir["top_human_pulling"],
        )
    if not out.get("commercial_replications") and (
        out.get("roberta_ai_pct") is not None or out.get("fast_detectgpt_ai_pct") is not None
    ):
        creps_lazy = _synthesize_lazy_commercial_replications(out, flat)
        out["commercial_replications"] = creps_lazy
        d_lazy = creps_lazy["drillbit_style"]
        g_lazy = creps_lazy["gptzero_style"]
        q_lazy = creps_lazy["quillbot_style"]
        out["drillbit_style_ai_pct"] = d_lazy["ai_pct"]
        out["drillbit_style_flag"] = d_lazy["flag"]
        out["gptzero_style_ai_pct"] = g_lazy["ai_pct"]
        out["gptzero_style_class"] = g_lazy["classification"]
        out["gptzero_style_flag"] = g_lazy["flag"]
        out["quillbot_style_ai_pct"] = q_lazy["ai_pct"]
        out["quillbot_style_ai_generated_pct"] = q_lazy["ai_generated_pct"]
        out["quillbot_style_ai_refined_pct"] = q_lazy["ai_refined_pct"]
        out["quillbot_style_human_pct"] = q_lazy["human_pct"]
        out["quillbot_style_flag"] = q_lazy["flag"]

    return out


def scan_document_internal_ai(
    db: Session,
    doc: DocumentFile,
    *,
    force_rescan: bool = False,
    use_neural: bool = True,
    include_desklib: bool = False,
    keep_models_resident: bool = False,
    corpus_baselines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Run the 6-Model Internal Open-Source Neural AI Scanner + 4 Commercial-Style Architectural
    Replications + Optional On-Demand Desklib DeBERTa-v3-Large on a DocumentFile."""
    cached_ok = (
        not force_rescan
        and doc.internal_ai_score_pct is not None
        and isinstance(doc.internal_ai_scan_json, dict)
        and doc.internal_ai_scan_json.get("scanner_version") == AI_SCANNER_VERSION
    )
    if cached_ok:
        # Fast path: if only on-demand Desklib was requested on an already v2.1-scanned doc, run Desklib only!
        if include_desklib and not doc.internal_ai_scan_json.get("desklib_deberta_ai_pct"):
            text_dk = ""
            if doc.view_a_path and Path(doc.view_a_path).is_file():
                text_dk = Path(doc.view_a_path).read_text(encoding="utf-8", errors="replace").strip()
            if len(text_dk) >= 80:
                with _MODEL_LOCK:
                    _MODEL_LRU.clear()
                    gc.collect()
                passages_dk = _split_stratified_passages(text_dk, target_words=260, max_chunks=4)
                cache_dir = str((get_settings().data_dir / "hf_models_cache").resolve())
                dk_res = score_desklib_deberta_on_demand(passages_dk, cache_dir, max_passages=4)
                if dk_res:
                    updated = dict(doc.internal_ai_scan_json)
                    creps = dict(updated.get("commercial_replications") or {})
                    creps["desklib_deberta"] = dk_res
                    updated["commercial_replications"] = creps
                    updated["desklib_deberta_ai_pct"] = dk_res["mean_ai_pct"]
                    updated["desklib_deberta_flag"] = dk_res["flag"]
                    doc.internal_ai_scan_json = updated
                    enriched = enrich_scan_with_live_explainability(db, doc, updated, corpus_baselines=corpus_baselines)
                    return True, "desklib_added", enriched
        enriched = enrich_scan_with_live_explainability(
            db,
            doc,
            doc.internal_ai_scan_json,
            corpus_baselines=corpus_baselines,
        )
        return True, "cached", enriched

    if not is_current_feature_schema(doc.stylometric_features) or not doc.view_a_path or not Path(doc.view_a_path).is_file():
        ok_feat, feat_code = extract_features_for_document(db, doc, force_reextract=False, use_spacy=True)
        if not ok_feat and not (doc.view_a_path and Path(doc.view_a_path).is_file()):
            return False, feat_code, None

    text = ""
    if doc.view_a_path and Path(doc.view_a_path).is_file():
        text = Path(doc.view_a_path).read_text(encoding="utf-8", errors="replace").strip()
    elif doc.extracted_text_path and Path(doc.extracted_text_path).is_file():
        text = Path(doc.extracted_text_path).read_text(encoding="utf-8", errors="replace").strip()

    if len(text) < 80:
        return False, "insufficient_text", None

    baselines = corpus_baselines if corpus_baselines is not None else _get_corpus_feature_baselines(db)
    local_shap = (doc.local_shap_json or {}).get("feature_shap") if isinstance(doc.local_shap_json, dict) else None

    result = scan_text_internal_ai(
        text,
        stylometric_features=doc.stylometric_features,
        corpus_baselines=baselines,
        local_shap_map=local_shap,
        use_neural=use_neural,
        include_desklib=include_desklib,
    )
    result["has_out_of_fold_shap"] = bool(local_shap)
    result["shap_model_name"] = (doc.local_shap_json or {}).get("model_name") if isinstance(doc.local_shap_json, dict) else None
    result["shap_target_detector"] = (doc.local_shap_json or {}).get("target_detector") if isinstance(doc.local_shap_json, dict) else None

    doc.internal_ai_score_pct = float(result["internal_ai_score_pct"])
    doc.internal_ai_band = str(result["internal_ai_band"])
    doc.internal_ai_scan_json = result
    doc.internal_ai_scanned_at = datetime.now(timezone.utc)
    if use_neural and not keep_models_resident:
        _release_loaded_models(only_heavy=True)
    return True, "scanned", result


def run_bulk_internal_ai_scan(
    *,
    job_id: Optional[str] = None,
    repository_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    document_ids: Optional[List[int]] = None,
    included_only: bool = False,
    force_rescan: bool = False,
    use_neural: bool = True,
    batch_size: int = 25,
    auto_chain: bool = True,
) -> Dict[str, Any]:
    """Self-healing, memory-safe chunked background Celery worker job to scan all matching
    downloaded documents with the 6-model Open-Source Neural Ensemble AI Scanner. Processes
    safe batches (default 25 docs), commits every document immediately, clears memory, and
    automatically chains the next batch until 100% of pending documents complete."""
    from backend.app.services.background_pipeline_service import (
        acquire_stage_lock,
        mark_stage_desired,
        refresh_stage_lock,
        release_stage_lock,
    )

    jid = job_id or f"aiscan_{uuid.uuid4().hex[:12]}"
    lock_owner = f"{jid}:{uuid.uuid4().hex[:6]}"
    if not acquire_stage_lock("ai", lock_owner, ttl_seconds=600):
        existing = get_ai_scan_job_progress()
        return existing or {"job_id": jid, "status": "running", "note": "Another AI scanner worker is already active."}

    _clear_scan_cancel(jid)
    t0 = time.monotonic()
    started_iso = datetime.now(timezone.utc).isoformat()
    settings = get_settings()
    should_chain_next = False
    final_state: Dict[str, Any] = {}

    try:
        with SessionLocal() as db:
            base_q = _query_downloaded_documents(
                db,
                repository_id=repository_id,
                campaign_id=campaign_id,
                document_ids=document_ids,
                included_only=included_only,
            )
            total_corpus = base_q.count()
            already_scanned = base_q.filter(DocumentFile.internal_ai_score_pct.isnot(None)).count()
            existing_high = base_q.filter(DocumentFile.internal_ai_score_pct >= 50.0).count()
            existing_mod = base_q.filter(
                DocumentFile.internal_ai_score_pct >= 20.0,
                DocumentFile.internal_ai_score_pct < 50.0,
            ).count()
            existing_low = base_q.filter(
                DocumentFile.internal_ai_score_pct.isnot(None),
                DocumentFile.internal_ai_score_pct < 20.0,
            ).count()

            if force_rescan:
                target_q = base_q
            else:
                target_q = base_q.filter(
                    DocumentFile.internal_ai_score_pct.is_(None),
                    DocumentFile.feature_extraction_error.is_(None),
                )

            effective_batch = (
                max(1, batch_size)
                if (auto_chain and not settings.celery_task_always_eager and not force_rescan)
                else max(total_corpus, 1)
            )
            doc_ids = [
                row[0]
                for row in target_q.with_entities(DocumentFile.id).order_by(DocumentFile.id.asc()).limit(effective_batch).all()
            ]
            corpus_baselines = _get_corpus_feature_baselines(db)

            prev_state = get_ai_scan_job_progress(jid) or {}
            prev_scanned = int(prev_state.get("scanned", 0)) if prev_state.get("job_id") == jid else 0
            prev_failed = int(prev_state.get("failed", 0)) if prev_state.get("job_id") == jid else 0
            base_processed = 0 if force_rescan else already_scanned

            state: Dict[str, Any] = {
                "job_id": jid,
                "status": "running",
                "started_at": prev_state.get("started_at") or started_iso,
                "updated_at": started_iso,
                "total": total_corpus,
                "processed": base_processed,
                "scanned": prev_scanned,
                "cached": 0 if force_rescan else already_scanned,
                "skipped_cached": 0 if force_rescan else already_scanned,
                "failed": prev_failed,
                "high_fp_count": 0 if force_rescan else existing_high,
                "moderate_fp_count": 0 if force_rescan else existing_mod,
                "low_human_count": 0 if force_rescan else existing_low,
                "low_count": 0 if force_rescan else existing_low,
                "current_file": "Initializing 6-model neural ensemble..." if doc_ids else "",
                "scanner_engine": prev_state.get("scanner_engine") or "initializing",
                "elapsed_seconds": 0.0,
                "background_persistent": True,
                "scope": {
                    "repository_id": repository_id,
                    "campaign_id": campaign_id,
                    "included_only": included_only,
                    "force_rescan": force_rescan,
                },
            }
            _save_scan_progress(jid, state, persist_db=True)

            was_cancelled = False
            for idx, doc_id in enumerate(doc_ids, start=1):
                if _is_scan_cancelled(jid):
                    was_cancelled = True
                    break
                doc = db.get(DocumentFile, doc_id)
                if not doc:
                    continue
                fname = Path(doc.local_path).name if doc.local_path else doc.original_filename
                state["current_file"] = fname
                refresh_stage_lock("ai", lock_owner, ttl_seconds=600)
                _save_scan_progress(jid, state, persist_db=False)
                try:
                    ok, code, res = scan_document_internal_ai(
                        db,
                        doc,
                        force_rescan=force_rescan,
                        use_neural=use_neural,
                        keep_models_resident=True,
                        corpus_baselines=corpus_baselines,
                    )
                    if ok and res:
                        if code == "cached":
                            state["cached"] += 1
                            state["skipped_cached"] = state["cached"]
                        else:
                            state["scanned"] += 1
                            db.commit()
                        state["scanner_engine"] = res.get("scanner_engine", state["scanner_engine"])
                        band = res.get("internal_ai_band")
                        if band == "high_fp_risk":
                            state["high_fp_count"] += 1
                        elif band == "moderate_fp_risk":
                            state["moderate_fp_count"] += 1
                        else:
                            state["low_human_count"] += 1
                            state["low_count"] = state["low_human_count"]
                    else:
                        if code in {"insufficient_text", "empty_text", "parse_error"} and not doc.feature_extraction_error:
                            doc.feature_extraction_error = f"AI_SCAN_SKIPPED:{code.upper()}"
                            db.commit()
                        state["failed"] += 1
                except Exception as exc:
                    logger.warning("Internal AI scan failed on doc %s: %s", doc_id, exc)
                    db.rollback()
                    state["failed"] += 1

                state["processed"] = min(total_corpus, base_processed + idx)
                state["elapsed_seconds"] = round(time.monotonic() - t0, 2)
                state["updated_at"] = datetime.now(timezone.utc).isoformat()

                if idx % 3 == 0 or idx == len(doc_ids):
                    try:
                        db.commit()
                    except Exception:
                        db.rollback()
                    _save_scan_progress(jid, state, persist_db=True)
                if idx % 5 == 0:
                    gc.collect()

            try:
                db.commit()
            except Exception:
                db.rollback()

            remaining_pending = (
                0
                if force_rescan
                else base_q.filter(
                    DocumentFile.internal_ai_score_pct.is_(None),
                    DocumentFile.feature_extraction_error.is_(None),
                ).count()
            )

            snapshot_meta = None
            if was_cancelled or remaining_pending == 0 or not auto_chain or settings.celery_task_always_eager:
                if state["scanned"] > 0 or state["cached"] > 0:
                    try:
                        snapshot_meta = save_scan_snapshot_csv(
                            db,
                            job_id=jid,
                            repository_id=repository_id,
                            campaign_id=campaign_id,
                            included_only=included_only,
                            label="stopped_partial" if was_cancelled else "completed",
                        )
                    except Exception as snap_exc:
                        logger.warning("Could not write scan CSV snapshot: %s", snap_exc)

            if was_cancelled:
                _clear_scan_cancel(jid)
                state["status"] = "stopped"
                state["current_file"] = ""
                state["completed_at"] = datetime.now(timezone.utc).isoformat()
                mark_stage_desired("ai", desired_running=False, disable_auto=True)
            elif remaining_pending > 0 and auto_chain and not settings.celery_task_always_eager:
                state["status"] = "running"
                state["current_file"] = f"Continuing background AI scan ({remaining_pending} remaining)..."
                should_chain_next = True
            else:
                _clear_scan_cancel(jid)
                state["status"] = "completed"
                state["processed"] = total_corpus
                state["current_file"] = ""
                state["completed_at"] = datetime.now(timezone.utc).isoformat()
                mark_stage_desired("ai", desired_running=False)

            state["saved_snapshot"] = snapshot_meta
            state["snapshot_filename"] = snapshot_meta["filename"] if isinstance(snapshot_meta, dict) else None
            state["elapsed_seconds"] = round(time.monotonic() - t0, 2)
            state["updated_at"] = datetime.now(timezone.utc).isoformat()
            _save_scan_progress(jid, state, persist_db=True)
            final_state = dict(state)
    finally:
        release_stage_lock("ai", lock_owner)
        # Release model cache & trim glibc heap at end of each 25-doc batch so idle Celery prefork children stay slim
        _release_loaded_models(only_heavy=False)

    if should_chain_next:
        from workers.tasks import dispatch_internal_ai_scan

        dispatch_internal_ai_scan(
            job_id=jid,
            repository_id=repository_id,
            campaign_id=campaign_id,
            document_ids=document_ids,
            included_only=included_only,
            force_rescan=False,
            use_neural=use_neural,
        )

    return final_state
