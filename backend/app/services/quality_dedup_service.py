from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from backend.app.services.content_exclusion import (
    NAV_BOILERPLATE_RE,
    REFERENCE_ENTRY_RE,
)
from backend.app.services.excerpt_engine import WORD_TOKEN_RE

DEFAULT_QUALITY_THRESHOLDS: Dict[str, Any] = {
    "min_quality_score": 0.55,
    "required_language": None,  # e.g., "en" or None for any language
    "min_language_confidence": 0.50,
    "min_alphabetic_ratio": 0.65,
    "min_sentence_completeness": 0.50,
    "min_ocr_confidence": 0.65,
    "max_whitespace_ratio": 0.25,
    "max_broken_char_frequency": 0.015,
    "max_numeric_ratio": 0.15,
    "max_repeated_text_frequency": 0.22,
    "max_table_contamination": 0.20,
    "max_reference_contamination": 0.25,
    "max_boilerplate_contamination": 0.15,
    "simhash_max_distance": 5,
    "minhash_jaccard_threshold": 0.78,
}

# Stopword sets for deterministic offline fallback when langid is unavailable
_LANG_STOPWORDS: Dict[str, set[str]] = {
    "en": {"the", "and", "of", "to", "in", "is", "that", "for", "with", "as", "on", "this", "by", "from", "were", "was", "are", "be", "which", "have"},
    "fr": {"le", "la", "les", "de", "des", "du", "et", "dans", "pour", "est", "une", "que", "qui", "par", "sur", "avec", "sont", "plus"},
    "es": {"el", "la", "los", "las", "de", "del", "en", "que", "por", "para", "con", "una", "como", "son", "este", "esta", "entre"},
    "de": {"der", "die", "das", "und", "von", "zu", "den", "mit", "ist", "eine", "auf", "für", "nicht", "sich", "als", "auch", "werden"},
    "sw": {"na", "ya", "wa", "kwa", "katika", "ni", "la", "za", "au", "kama", "kuwa", "hii", "hiyo", "ambayo", "kutoka", "baada"},
    "pt": {"de", "da", "do", "em", "para", "com", "uma", "que", "por", "mais", "como", "dos", "das", "foi", "são", "entre"},
}

_LANGID_IDENTIFIER = None


def _get_langid_identifier():
    global _LANGID_IDENTIFIER
    if _LANGID_IDENTIFIER is None:
        try:
            from langid.langid import LanguageIdentifier, model

            ident = LanguageIdentifier.from_modelstring(model, norm_probs=True)
            _LANGID_IDENTIFIER = ident
        except Exception:
            _LANGID_IDENTIFIER = False
    return _LANGID_IDENTIFIER if _LANGID_IDENTIFIER is not False else None


def detect_language_local(text: str) -> Tuple[str, float, str]:
    """Detect language locally without paid APIs.
    Uses langid probabilistic n-gram model (normalized confidence) with deterministic stopword fallback.
    Returns (iso_code, confidence_0_to_1, detector_name).
    """
    sample = (text or "").strip()[:3000]
    if not sample:
        return "unknown", 0.0, "empty"

    ident = _get_langid_identifier()
    if ident is not None:
        try:
            lang, prob = ident.classify(sample)
            return str(lang), round(float(max(0.0, min(1.0, prob))), 4), "langid"
        except Exception:
            pass

    # Deterministic offline stopword fallback
    tokens = [t.lower() for t in WORD_TOKEN_RE.findall(sample)]
    if not tokens:
        return "unknown", 0.0, "heuristic_fallback"
    scores = {lang: sum(1 for t in tokens if t in sw) / len(tokens) for lang, sw in _LANG_STOPWORDS.items()}
    best_lang, best_score = max(scores.items(), key=lambda kv: kv[1])
    if best_score < 0.03:
        return "en", 0.55, "heuristic_fallback"
    conf = min(0.98, round(0.45 + best_score * 1.8, 4))
    return best_lang, conf, "heuristic_fallback"


def compute_text_sha256(text: str) -> str:
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def compute_simhash64(text: str) -> str:
    """Compute 64-bit SimHash over lowercase 3-word shingles; return 16-char hex string."""
    tokens = [t.lower() for t in WORD_TOKEN_RE.findall(text or "")]
    if not tokens:
        return "0" * 16
    shingles = (
        [" ".join(tokens[i : i + 3]) for i in range(len(tokens) - 2)]
        if len(tokens) >= 3
        else tokens
    )
    vec = [0] * 64
    for sh, weight in Counter(shingles).items():
        h = int(hashlib.blake2b(sh.encode("utf-8"), digest_size=8).hexdigest(), 16)
        for bit in range(64):
            if (h >> bit) & 1:
                vec[bit] += weight
            else:
                vec[bit] -= weight
    fp = 0
    for bit in range(64):
        if vec[bit] >= 0:
            fp |= 1 << bit
    return f"{fp:016x}"


def simhash_hamming_distance(hex_a: str, hex_b: str) -> int:
    try:
        return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
    except Exception:
        return 64


# Deterministic 64-hash MinHash coefficients (seeded prime modular hashing)
_MINHASH_PRIME = (1 << 61) - 1
_MINHASH_COEFFS: List[Tuple[int, int]] = [
    (((i * 2654435761 + 17) % (_MINHASH_PRIME - 1)) + 1, (i * 1597334677 + 31) % _MINHASH_PRIME)
    for i in range(64)
]


def compute_minhash_signature(text: str, num_hashes: int = 64) -> List[int]:
    """Compute reproducible MinHash signature over 3-word shingles."""
    tokens = [t.lower() for t in WORD_TOKEN_RE.findall(text or "")]
    if not tokens:
        return [0] * num_hashes
    shingles = (
        {" ".join(tokens[i : i + 3]) for i in range(len(tokens) - 2)}
        if len(tokens) >= 3
        else set(tokens)
    )
    shingle_hashes = [int(hashlib.blake2b(s.encode("utf-8"), digest_size=8).hexdigest(), 16) % _MINHASH_PRIME for s in shingles]
    sig: List[int] = []
    for a, b in _MINHASH_COEFFS[:num_hashes]:
        sig.append(min((a * x + b) % _MINHASH_PRIME for x in shingle_hashes))
    return sig


def minhash_jaccard(sig_a: Sequence[int], sig_b: Sequence[int]) -> float:
    if not sig_a or not sig_b or len(sig_a) != len(sig_b):
        return 0.0
    matches = sum(1 for x, y in zip(sig_a, sig_b) if x == y)
    return round(matches / len(sig_a), 4)


@dataclass
class ExcerptQualityResult:
    quality_score: float
    validation_status: str  # accepted, rejected
    language: str
    language_confidence: float
    rejection_reasons: List[str] = field(default_factory=list)
    contamination_flags: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)


def evaluate_excerpt_quality(
    text: str,
    *,
    ocr_used: bool = False,
    ocr_confidence: Optional[float] = None,
    thresholds: Optional[Dict[str, Any]] = None,
) -> ExcerptQualityResult:
    """Evaluate an extracted excerpt across all 12 Section 11 quality metrics.
    IMPORTANT: Never uses AI-detection scores to decide inclusion/exclusion (prevents circular bias)."""
    cfg = dict(DEFAULT_QUALITY_THRESHOLDS)
    if thresholds:
        cfg.update(thresholds)

    raw = text or ""
    total_chars = max(len(raw), 1)
    non_ws = re.sub(r"\s+", "", raw)
    non_ws_len = max(len(non_ws), 1)

    # 1. Language detection
    lang, lang_conf, lang_detector = detect_language_local(raw)

    # 2. Alphabetic character ratio
    alpha_chars = sum(1 for c in non_ws if c.isalpha())
    alphabetic_ratio = round(alpha_chars / non_ws_len, 4)

    # 3. Numeric character ratio
    digit_chars = sum(1 for c in non_ws if c.isdigit())
    numeric_ratio = round(digit_chars / non_ws_len, 4)

    # 4. Excessive whitespace ratio
    ws_chars = sum(1 for c in raw if c.isspace())
    multi_ws_chars = sum(len(m.group(0)) - 1 for m in re.finditer(r"\s{2,}", raw))
    whitespace_ratio = round((ws_chars + multi_ws_chars) / total_chars, 4)

    # 5. Broken character frequency
    broken_chars = sum(
        1
        for c in non_ws
        if c == "\ufffd" or ord(c) < 32 or c in "§¤¦¨¬¯°±²³´µ¶·¸¹º»¼½¾"
    )
    broken_char_frequency = round(broken_chars / non_ws_len, 4)

    # 6. Sentence completeness
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw.strip()) if s.strip()]
    if sentences:
        complete_sents = sum(
            1
            for s in sentences
            if len(s.split()) >= 3 and re.search(r"[.!?][\"”'\)\]]*$", s)
        )
        sentence_completeness = round(complete_sents / len(sentences), 4)
    else:
        sentence_completeness = 0.0

    # 7. Repeated text frequency (4-gram repetition)
    tokens = [t.lower() for t in WORD_TOKEN_RE.findall(raw)]
    if len(tokens) >= 8:
        fourgrams = [tuple(tokens[i : i + 4]) for i in range(len(tokens) - 3)]
        counts = Counter(fourgrams)
        repeated = sum(c - 1 for c in counts.values() if c > 1)
        repeated_text_frequency = round(repeated / max(len(fourgrams), 1), 4)
    else:
        repeated_text_frequency = 0.0

    # 8. Table contamination score
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    tab_lines = sum(1 for ln in lines if len(re.split(r"\t+|\s{3,}", ln.strip())) >= 3)
    num_tokens = sum(1 for t in tokens if re.match(r"^\d+(?:[.,]\d+)?$", t))
    table_contamination = round(
        min(1.0, (tab_lines / max(len(lines), 1)) * 0.7 + max(0.0, (num_tokens / max(len(tokens), 1)) - 0.12) * 1.5),
        4,
    )

    # 9. Reference contamination score
    ref_hits = len(REFERENCE_ENTRY_RE.findall(raw))
    in_text_cites = len(re.findall(r"\([A-Z][a-zA-Z\s,&.-]{2,40},?\s*(?:19|20)\d{2}[a-z]?\)", raw))
    doi_urls = len(re.findall(r"(?:https?://|doi:\s*10\.|pp\.\s*\d+-\d+)", raw, re.IGNORECASE))
    reference_contamination = round(
        min(1.0, ref_hits * 0.35 + doi_urls * 0.15 + max(0, in_text_cites - 4) * 0.05),
        4,
    )

    # 10. Boilerplate contamination score
    bp_hits = len(NAV_BOILERPLATE_RE.findall(raw))
    boilerplate_contamination = round(min(1.0, bp_hits * 0.35), 4)

    # Compute weighted composite quality score [0.0, 1.0]
    penalties = 0.0
    if alphabetic_ratio < 0.75:
        penalties += (0.75 - alphabetic_ratio) * 1.2
    if numeric_ratio > 0.10:
        penalties += (numeric_ratio - 0.10) * 1.1
    penalties += broken_char_frequency * 6.0
    penalties += repeated_text_frequency * 0.9
    penalties += table_contamination * 0.8
    penalties += reference_contamination * 0.7
    penalties += boilerplate_contamination * 0.9
    if sentence_completeness < 0.60:
        penalties += (0.60 - sentence_completeness) * 0.35
    if ocr_used and ocr_confidence is not None and ocr_confidence < 0.80:
        penalties += (0.80 - ocr_confidence) * 0.6

    quality_score = round(max(0.0, min(1.0, 1.0 - penalties)), 4)

    rejection_reasons: List[str] = []
    contamination_flags: List[str] = []

    req_lang = cfg.get("required_language")
    if req_lang and req_lang.lower() not in {"any", "all", "*"} and lang.lower() != req_lang.lower():
        rejection_reasons.append(f"language_mismatch:{lang}!={req_lang}")
    if lang_conf < float(cfg.get("min_language_confidence", 0.50)):
        rejection_reasons.append(f"low_language_confidence:{lang_conf:.2f}")
    if alphabetic_ratio < float(cfg.get("min_alphabetic_ratio", 0.65)):
        rejection_reasons.append(f"low_alphabetic_ratio:{alphabetic_ratio:.2f}")
    if numeric_ratio > float(cfg.get("max_numeric_ratio", 0.15)):
        rejection_reasons.append(f"high_numeric_ratio:{numeric_ratio:.2f}")
        contamination_flags.append("numeric_heavy")
    if broken_char_frequency > float(cfg.get("max_broken_char_frequency", 0.015)):
        rejection_reasons.append(f"broken_characters:{broken_char_frequency:.3f}")
        contamination_flags.append("broken_encoding")
    if whitespace_ratio > float(cfg.get("max_whitespace_ratio", 0.25)):
        rejection_reasons.append(f"excessive_whitespace:{whitespace_ratio:.2f}")
    if repeated_text_frequency > float(cfg.get("max_repeated_text_frequency", 0.22)):
        rejection_reasons.append(f"repeated_text:{repeated_text_frequency:.2f}")
        contamination_flags.append("repetitive_text")
    if table_contamination > float(cfg.get("max_table_contamination", 0.20)):
        rejection_reasons.append(f"table_contamination:{table_contamination:.2f}")
        contamination_flags.append("table_contamination")
    if reference_contamination > float(cfg.get("max_reference_contamination", 0.25)):
        rejection_reasons.append(f"reference_contamination:{reference_contamination:.2f}")
        contamination_flags.append("reference_contamination")
    if boilerplate_contamination > float(cfg.get("max_boilerplate_contamination", 0.15)):
        rejection_reasons.append(f"boilerplate_contamination:{boilerplate_contamination:.2f}")
        contamination_flags.append("boilerplate_contamination")
    if ocr_used and ocr_confidence is not None and ocr_confidence < float(cfg.get("min_ocr_confidence", 0.65)):
        rejection_reasons.append(f"low_ocr_confidence:{ocr_confidence:.2f}")
        contamination_flags.append("low_ocr_confidence")
    if quality_score < float(cfg.get("min_quality_score", 0.55)):
        rejection_reasons.append(f"quality_below_threshold:{quality_score:.2f}")

    validation_status = "rejected" if rejection_reasons else "accepted"
    metrics = {
        "language": lang,
        "language_confidence": lang_conf,
        "language_detector": lang_detector,
        "alphabetic_ratio": alphabetic_ratio,
        "numeric_ratio": numeric_ratio,
        "sentence_completeness": sentence_completeness,
        "ocr_used": ocr_used,
        "ocr_confidence": ocr_confidence,
        "whitespace_ratio": whitespace_ratio,
        "broken_char_frequency": broken_char_frequency,
        "repeated_text_frequency": repeated_text_frequency,
        "table_contamination": table_contamination,
        "reference_contamination": reference_contamination,
        "boilerplate_contamination": boilerplate_contamination,
    }
    return ExcerptQualityResult(
        quality_score=quality_score,
        validation_status=validation_status,
        language=lang,
        language_confidence=lang_conf,
        rejection_reasons=rejection_reasons,
        contamination_flags=contamination_flags,
        metrics=metrics,
    )


def find_duplicate_match(
    *,
    text_sha256: str,
    simhash64: str,
    minhash_sig: Sequence[int],
    existing_candidates: Iterable[Tuple[int, str, Optional[str], Optional[List[int]], Optional[str]]],
    simhash_max_distance: int = 5,
    minhash_jaccard_threshold: float = 0.78,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Compare an excerpt against existing excerpts (id, sha256, simhash64, minhash_sig, dup_group_id).
    Returns (is_duplicate, duplicate_group_id, match_type)."""
    for ex_id, ex_sha, ex_sim, ex_mh, ex_gid in existing_candidates:
        if ex_sha == text_sha256:
            gid = ex_gid or f"DUP-{ex_sha[:12].upper()}"
            return True, gid, "exact_sha256"
        if ex_sim and simhash_hamming_distance(simhash64, ex_sim) <= simhash_max_distance:
            gid = ex_gid or f"DUP-SIM-{ex_sim[:10].upper()}"
            return True, gid, "near_simhash"
        if ex_mh and minhash_sig and minhash_jaccard(minhash_sig, ex_mh) >= minhash_jaccard_threshold:
            gid = ex_gid or f"DUP-MH-{ex_id:06d}"
            return True, gid, "near_minhash"
    return False, None, None
