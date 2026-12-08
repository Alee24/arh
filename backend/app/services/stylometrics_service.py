from __future__ import annotations

import math
import platform
import re
import statistics
import threading
import zlib
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.app.services.excerpt_engine import WORD_TOKEN_RE

FEATURE_SCHEMA_VERSION = "2.0"
AI_SCORING_METHOD = "arh_local_statistical_v1"

FUNCTION_WORDS = {
    "the", "of", "and", "to", "in", "a", "is", "that", "for", "it", "as", "was", "with", "be", "by",
    "on", "not", "he", "i", "this", "are", "or", "his", "from", "at", "which", "but", "have", "an",
    "had", "they", "you", "were", "their", "one", "all", "we", "can", "her", "has", "there", "been",
    "if", "more", "when", "will", "would", "who", "so", "no", "into", "than", "also", "such", "may",
    "should", "could", "must", "however", "therefore", "thus", "although", "whereas", "while", "since",
    "because", "between", "through", "during", "within", "without", "among", "under", "over", "after",
    "before", "about", "these", "those", "its", "our", "them", "being", "does", "did",
}

SUBORDINATORS = {
    "although", "though", "whereas", "while", "because", "since", "unless", "until", "whenever",
    "wherever", "whether", "provided", "assuming", "that", "which", "who", "whom", "whose", "if",
}

# Excess lexical & discourse markers documented in LLM academic prose studies
# (e.g., Liang et al. 2024; Kobak et al. 2024) — used ONLY as one transparent statistical signal.
LLM_SINGLE_WORD_MARKERS = {
    "delve", "delves", "delving", "delved", "tapestry", "pivotal", "multifaceted",
    "underscore", "underscores", "underscoring", "underscored", "nuanced", "realm",
    "paramount", "testament", "foster", "fosters", "fostering", "leverage", "leveraging",
    "intricate", "holistic", "streamline", "streamlining", "noteworthy", "commendable",
    "meticulous", "meticulously", "ever-evolving", "boast", "boasts", "cornerstone",
    "synergy", "unprecedented", "groundbreaking", "transformative", "embark", "beacon",
    "furthermore", "moreover", "additionally", "consequently", "nonetheless", "ultimately",
}

LLM_PHRASE_MARKERS = (
    "in conclusion",
    "it is worth noting",
    "it is important to note",
    "plays a crucial role",
    "plays a pivotal role",
    "shed light on",
    "sheds light on",
    "a comprehensive understanding",
    "pave the way",
    "in summary",
    "on the other hand",
    "in today's",
    "a wide range of",
    "serves as a testament",
    "highlights the importance",
    "underscores the importance",
)

TRANSITION_STARTERS = {
    "furthermore", "moreover", "additionally", "however", "consequently", "therefore",
    "thus", "nonetheless", "nevertheless", "overall", "ultimately", "specifically",
    "notably", "importantly", "finally", "secondly", "thirdly", "firstly",
}

PUNCT_MARKS = (",", ".", ";", ":", "?", "!", "-", "(", ")", '"', "'")

# Cleanly grouped, flat, tabular columns appended to dataset CSVs in logical order:
#   Block 3: Stylometric & Lexical Diversity Features (stylo_*)
#   Block 4: Syntactic, Punctuation, POS & Readability Linguistic Features (ling_*)
#   Block 5: Statistical AI Predictability & Forensics Scores (ai_*)
STYLOMETRIC_CSV_COLUMNS: List[str] = [
    "stylo_word_count",
    "stylo_sentence_count",
    "stylo_char_count",
    "stylo_avg_sentence_length",
    "stylo_sentence_length_std",
    "stylo_sentence_length_variance",
    "stylo_avg_word_length",
    "stylo_avg_syllables_per_word",
    "stylo_complex_word_ratio",
    "stylo_type_token_ratio",
    "stylo_mattr",
    "stylo_guiraud_r",
    "stylo_yules_k",
    "stylo_honores_r",
    "stylo_vocab_size",
    "stylo_hapax_count",
    "stylo_hapax_ratio",
    "stylo_function_word_ratio",
    "stylo_lexical_density",
]

LINGUISTIC_CSV_COLUMNS: List[str] = [
    "ling_punctuation_per_100_words",
    "ling_punctuation_entropy",
    "ling_comma_per_100_words",
    "ling_semicolon_per_100_words",
    "ling_subordinators_per_sentence",
    "ling_mean_dependency_distance",
    "ling_clauses_per_sentence_est",
    "ling_burstiness_index",
    "ling_burstiness_cv",
    "ling_flesch_reading_ease",
    "ling_flesch_kincaid_grade",
    "ling_automated_readability_index",
    "ling_gunning_fog",
    "ling_pos_noun_ratio",
    "ling_pos_verb_ratio",
    "ling_pos_adj_ratio",
    "ling_pos_adv_ratio",
    "ling_pos_pron_ratio",
    "ling_pos_adp_ratio",
]

AI_PREDICTABILITY_CSV_COLUMNS: List[str] = [
    "ai_predictability_score",
    "ai_predictability_pct",
    "ai_predictability_band",
    "ai_shannon_token_entropy",
    "ai_bigram_conditional_entropy",
    "ai_local_perplexity_proxy",
    "ai_compression_ratio",
    "ai_lz_predictability_index",
    "ai_sentence_uniformity_score",
    "ai_ngram_repetition_rate",
    "ai_discourse_marker_per_1k",
    "ai_scoring_method",
]

STYLOMETRIC_AI_CSV_COLUMNS: List[str] = (
    STYLOMETRIC_CSV_COLUMNS + LINGUISTIC_CSV_COLUMNS + AI_PREDICTABILITY_CSV_COLUMNS
)

_SPACY_NLP = None
_SPACY_INFO: Dict[str, str] = {}
_SPACY_LOAD_LOCK = threading.Lock()


def _load_spacy():
    global _SPACY_NLP, _SPACY_INFO
    if _SPACY_NLP is not None:
        return _SPACY_NLP if _SPACY_NLP is not False else None
    with _SPACY_LOAD_LOCK:
        if _SPACY_NLP is not None:
            return _SPACY_NLP if _SPACY_NLP is not False else None
        try:
            import spacy

            spacy_ver = getattr(spacy, "__version__", "unknown")
            for model_name in ("en_core_web_sm", "en_core_web_md", "en_core_web_lg"):
                try:
                    # Disable NER for speed — we only need tokenizer, tagger, morphologizer, parser
                    _SPACY_NLP = spacy.load(model_name, disable=["ner"])
                    _SPACY_INFO = {
                        "library": "spacy",
                        "spacy_version": spacy_ver,
                        "model_name": model_name,
                        "model_version": str(_SPACY_NLP.meta.get("version", "unknown")),
                    }
                    return _SPACY_NLP
                except Exception:
                    continue
            _SPACY_NLP = spacy.blank("en")
            if "sentencizer" not in _SPACY_NLP.pipe_names:
                _SPACY_NLP.add_pipe("sentencizer")
            _SPACY_INFO = {
                "library": "spacy_blank_plus_heuristic",
                "spacy_version": spacy_ver,
                "model_name": "blank:en",
                "model_version": spacy_ver,
            }
            return _SPACY_NLP
        except Exception:
            _SPACY_NLP = False
            _SPACY_INFO = {
                "library": "arh_deterministic_stylometrics",
                "spacy_version": "not_installed",
                "model_name": "rule_based_fallback",
                "model_version": "1.0.0",
            }
            return None


def _count_syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    groups = re.findall(r"[aeiouy]{1,2}", w)
    return max(1, len(groups))


def _compute_mattr(tokens: List[str], window: int = 50) -> float:
    n = len(tokens)
    if n == 0:
        return 0.0
    if n <= window:
        return round(len(set(tokens)) / n, 4)
    counts = Counter(tokens[:window])
    ttr_sum = len(counts) / window
    steps = n - window
    for i in range(steps):
        out_tok = tokens[i]
        in_tok = tokens[i + window]
        counts[out_tok] -= 1
        if counts[out_tok] == 0:
            del counts[out_tok]
        counts[in_tok] += 1
        ttr_sum += len(counts) / window
    return round(ttr_sum / (steps + 1), 4)


def _heuristic_pos_tag(tok: str) -> str:
    low = tok.lower()
    if low in {"the", "a", "an", "this", "that", "these", "those", "some", "any", "each", "every"}:
        return "DET"
    if low in {"in", "on", "at", "by", "for", "with", "from", "to", "of", "between", "through", "during", "among", "under", "over"}:
        return "ADP"
    if low in {"and", "or", "but", "nor", "yet"}:
        return "CCONJ"
    if low in SUBORDINATORS:
        return "SCONJ"
    if low in {"i", "we", "you", "he", "she", "it", "they", "them", "their", "our", "its", "his", "her"}:
        return "PRON"
    if low in {"is", "are", "was", "were", "be", "been", "being", "has", "have", "had", "can", "could", "will", "would", "shall", "should", "may", "might", "must"}:
        return "AUX"
    if re.match(r"^\d+(?:[.,]\d+)?$", low):
        return "NUM"
    if low.endswith("ly") and len(low) > 4:
        return "ADV"
    if low.endswith(("ing", "ed", "ize", "ise", "ate", "ify")) and len(low) > 4:
        return "VERB"
    if low.endswith(("ous", "ive", "al", "ic", "able", "ible", "ful", "less")) and len(low) > 4:
        return "ADJ"
    return "NOUN"


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _classify_ai_band(score: float) -> str:
    if score < 0.35:
        return "low_predictability_human_like"
    if score < 0.55:
        return "moderate_predictability"
    if score < 0.72:
        return "elevated_predictability"
    return "high_predictability_ai_like"


def compute_ai_predictability(
    raw_text: str,
    lower_tokens: List[str],
    sentences: List[str],
    *,
    burstiness_cv: float,
    punct_entropy: float,
    mattr: float,
) -> Dict[str, Any]:
    """Compute a transparent, 100% local, reproducible multi-signal statistical AI predictability profile.

    Combines 5 orthogonal information-theoretic & stylometric dimensions:
      1. Length-calibrated DEFLATE/LZ compression predictability (lower compression ratio -> higher predictability)
      2. Sentence-length uniformity (inverse burstiness / low CV -> metronomic AI rhythm)
      3. Empirical token & smoothed bigram conditional entropy / local perplexity proxy
      4. Excess LLM academic lexical & discourse-marker density (per 1,000 words)
      5. Structural & n-gram repetition + sentence-starter uniformity

    IMPORTANT SCIENTIFIC NOTE:
      This is a statistical predictability index, NOT ground-truth proof of AI authorship,
      and is never used to filter out historical candidate_human documents.
    """
    n = len(lower_tokens)
    if n == 0:
        return {
            "ai_predictability_score": 0.0,
            "ai_predictability_pct": 0.0,
            "ai_predictability_band": "insufficient_text",
            "shannon_token_entropy": 0.0,
            "normalized_token_entropy": 0.0,
            "bigram_conditional_entropy": 0.0,
            "local_perplexity_proxy": 0.0,
            "compression_ratio": 1.0,
            "lz_predictability_index": 0.0,
            "sentence_uniformity_score": 0.0,
            "ngram_repetition_rate": 0.0,
            "sentence_starter_uniformity": 0.0,
            "discourse_marker_per_1k": 0.0,
            "scoring_method": AI_SCORING_METHOD,
            "component_scores": {},
        }

    # 1. Token Shannon entropy H(w) and Pielou normalized entropy H(w)/log2(V)
    uni_counts = Counter(lower_tokens)
    v = len(uni_counts)
    shannon_h = 0.0
    for c in uni_counts.values():
        p = c / n
        shannon_h -= p * math.log2(p)
    norm_h = shannon_h / math.log2(v) if v > 1 else 0.0

    # Smoothed empirical bigram conditional entropy H(w_t | w_{t-1}) & local perplexity proxy
    bigrams = [f"{lower_tokens[i]} {lower_tokens[i + 1]}" for i in range(max(0, n - 1))]
    trigrams = [f"{lower_tokens[i]} {lower_tokens[i + 1]} {lower_tokens[i + 2]}" for i in range(max(0, n - 2))]
    bi_counts = Counter(bigrams)
    tri_counts = Counter(trigrams)

    if len(bigrams) > 0:
        # Empirical conditional entropy H(W_t | W_{t-1}) = H(W_{t-1}, W_t) - H(W_{t-1})
        total_bi = len(bigrams)
        joint_h = -sum((c / total_bi) * math.log2(c / total_bi) for c in bi_counts.values())
        cond_h = max(0.0, joint_h - shannon_h)
        # Add-alpha smoothed bigram perplexity proxy (alpha = 0.1) so unseen transitions stay finite & length-comparable
        alpha = 0.1
        log_prob_sum = 0.0
        for i in range(total_bi):
            w_prev = lower_tokens[i]
            bg = bigrams[i]
            # Leave-one-out count for self-predictability
            c_bg = max(bi_counts[bg] - 1, 0)
            c_prev = max(uni_counts[w_prev] - 1, 0)
            prob = (c_bg + alpha) / (c_prev + alpha * max(v, 10))
            log_prob_sum += -math.log2(max(prob, 1e-12))
        smoothed_cond_h = log_prob_sum / total_bi
        local_ppl = round(min(2.0 ** smoothed_cond_h, 9999.0), 4)
    else:
        cond_h = 0.0
        smoothed_cond_h = 0.0
        local_ppl = 1.0

    # Lower smoothed conditional entropy -> more self-predictable prose
    # Typical human academic 100–1000w prose has smoothed_cond_h around 7.5–10.5 bits; repetitive/predictable prose < 7.0
    entropy_predictability = _clamp01((9.2 - smoothed_cond_h) / 4.2)

    # 2. Length-calibrated DEFLATE (zlib level 9) compression predictability
    encoded = raw_text.encode("utf-8", errors="ignore")
    raw_len = max(len(encoded), 1)
    comp_len = len(zlib.compress(encoded, level=9))
    comp_ratio = comp_len / raw_len
    # Longer English texts compress better simply due to sliding window warm-up; calibrate baseline by log(raw_len)
    # Typical human academic prose: ~0.58 at 600B, ~0.50 at 1.5KB, ~0.43 at 4KB, ~0.38 at 10KB
    expected_human_ratio = max(0.32, 0.78 - 0.043 * math.log(max(raw_len, 64)))
    # Positive deviation below expected human ratio -> more compressible/predictable than human baseline
    lz_predictability = _clamp01(0.45 + (expected_human_ratio - comp_ratio) * 3.8)

    # 3. Sentence-length uniformity (inverse burstiness CV)
    # Human academic prose CV typically 0.45–0.85; LLM metronomic prose typically 0.15–0.32
    if len(sentences) >= 3:
        sentence_uniformity = _clamp01((0.68 - burstiness_cv) / 0.52)
    else:
        sentence_uniformity = 0.40

    # 4. N-gram repetition & sentence-starter uniformity
    repeated_bi = sum(c - 1 for c in bi_counts.values() if c > 1)
    repeated_tri = sum(c - 1 for c in tri_counts.values() if c > 1)
    ngram_rep_rate = (
        (repeated_bi / max(len(bigrams), 1)) * 0.6
        + (repeated_tri / max(len(trigrams), 1)) * 0.4
    )

    starter_patterns: List[str] = []
    transition_starter_hits = 0
    for s in sentences:
        stoks = [t.lower() for t in WORD_TOKEN_RE.findall(s)]
        if stoks:
            starter_patterns.append(" ".join(stoks[:2]))
            if stoks[0] in TRANSITION_STARTERS:
                transition_starter_hits += 1
    if len(starter_patterns) >= 3:
        starter_dup_rate = 1.0 - (len(set(starter_patterns)) / len(starter_patterns))
        trans_rate = transition_starter_hits / len(starter_patterns)
        starter_uniformity = _clamp01(starter_dup_rate * 1.4 + trans_rate * 1.2)
    else:
        starter_uniformity = 0.25

    # Combine n-gram repetition, starter uniformity, and narrow punctuation diversity
    punct_regularity = _clamp01((2.2 - punct_entropy) / 1.8) if punct_entropy > 0 else 0.5
    structural_regularity = _clamp01(
        0.45 * _clamp01(ngram_rep_rate * 3.2)
        + 0.35 * starter_uniformity
        + 0.20 * punct_regularity
    )

    # 5. Excess LLM academic lexical & discourse marker density (per 1,000 words)
    single_hits = sum(1 for t in lower_tokens if t in LLM_SINGLE_WORD_MARKERS)
    raw_low = raw_text.lower()
    phrase_hits = sum(raw_low.count(p) for p in LLM_PHRASE_MARKERS)
    marker_per_1k = ((single_hits + 1.5 * phrase_hits) / max(n, 1)) * 1000.0
    # Human pre-2021 theses typically < 3.0 per 1k words; LLM prose often 12–40+ per 1k words
    discourse_signal = _clamp01(marker_per_1k / 18.0)

    # Composite calibrated score in [0, 1]
    composite = _clamp01(
        0.25 * lz_predictability
        + 0.25 * sentence_uniformity
        + 0.20 * entropy_predictability
        + 0.15 * discourse_signal
        + 0.15 * structural_regularity
    )
    score = round(composite, 4)
    pct = round(composite * 100.0, 2)

    return {
        "ai_predictability_score": score,
        "ai_predictability_pct": pct,
        "ai_predictability_band": _classify_ai_band(score),
        "shannon_token_entropy": round(shannon_h, 4),
        "normalized_token_entropy": round(norm_h, 4),
        "bigram_conditional_entropy": round(cond_h, 4),
        "local_perplexity_proxy": local_ppl,
        "compression_ratio": round(comp_ratio, 4),
        "lz_predictability_index": round(lz_predictability, 4),
        "sentence_uniformity_score": round(sentence_uniformity, 4),
        "ngram_repetition_rate": round(ngram_rep_rate, 4),
        "sentence_starter_uniformity": round(starter_uniformity, 4),
        "discourse_marker_per_1k": round(marker_per_1k, 2),
        "scoring_method": AI_SCORING_METHOD,
        "component_scores": {
            "lz_predictability": round(lz_predictability, 4),
            "sentence_uniformity": round(sentence_uniformity, 4),
            "entropy_predictability": round(entropy_predictability, 4),
            "discourse_marker_signal": round(discourse_signal, 4),
            "structural_regularity": round(structural_regularity, 4),
        },
    }


def _extract_from_text_and_doc(raw: str, spacy_doc: Any = None) -> Dict[str, Any]:
    tokens = WORD_TOKEN_RE.findall(raw)
    lower_tokens = [t.lower() for t in tokens]
    word_count = len(tokens)
    char_count = len(raw)

    pos_counts: Counter[str] = Counter()
    dep_counts: Counter[str] = Counter()
    dep_distances: List[int] = []
    sentences: List[str] = []

    if spacy_doc is not None and spacy_doc.has_annotation("DEP") and spacy_doc.has_annotation("POS"):
        sentences = [s.text.strip() for s in spacy_doc.sents if s.text.strip()]
        for token in spacy_doc:
            if not token.is_space:
                pos_counts[token.pos_ or "X"] += 1
                if token.dep_:
                    dep_counts[token.dep_] += 1
                    dep_distances.append(abs(token.i - token.head.i))
    else:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw.strip()) if s.strip()]
        for tok in tokens:
            pos_counts[_heuristic_pos_tag(tok)] += 1
        for tok in lower_tokens:
            if tok in SUBORDINATORS:
                dep_counts["mark_or_subord"] += 1
            elif tok in {"and", "or", "but"}:
                dep_counts["cc"] += 1

    sent_lengths = [len(WORD_TOKEN_RE.findall(s)) for s in sentences if WORD_TOKEN_RE.findall(s)]
    sentence_count = max(len(sent_lengths), 1 if word_count > 0 else 0)
    avg_sentence_length = round(sum(sent_lengths) / sentence_count, 4) if sentence_count > 0 else 0.0
    sentence_length_variance = (
        round(statistics.pvariance(sent_lengths), 4) if len(sent_lengths) >= 2 else 0.0
    )
    sent_std = math.sqrt(sentence_length_variance)
    burstiness_index = (
        round((sent_std - avg_sentence_length) / (sent_std + avg_sentence_length), 4)
        if (sent_std + avg_sentence_length) > 0
        else 0.0
    )
    burstiness_cv = round(sent_std / avg_sentence_length, 4) if avg_sentence_length > 0 else 0.0

    # Word length & syllable complexity
    avg_word_length = round(sum(len(t) for t in tokens) / word_count, 4) if word_count > 0 else 0.0
    syllable_counts = [_count_syllables(t) for t in tokens]
    total_syllables = sum(syllable_counts)
    complex_words = sum(1 for sc in syllable_counts if sc >= 3)
    avg_syllables_per_word = round(total_syllables / word_count, 4) if word_count > 0 else 0.0
    complex_word_ratio = round(complex_words / word_count, 4) if word_count > 0 else 0.0

    # Lexical diversity / vocabulary richness / hapax legomena
    vocab_counts = Counter(lower_tokens)
    vocab_size = len(vocab_counts)
    ttr = round(vocab_size / word_count, 4) if word_count > 0 else 0.0
    mattr = _compute_mattr(lower_tokens, window=50)
    guiraud_r = round(vocab_size / math.sqrt(word_count), 4) if word_count > 0 else 0.0

    hapax_count = sum(1 for c in vocab_counts.values() if c == 1)
    hapax_ratio = round(hapax_count / word_count, 4) if word_count > 0 else 0.0
    if word_count > 1 and vocab_size > 0 and hapax_count < vocab_size:
        honores_r = round((100.0 * math.log(word_count)) / (1.0 - (hapax_count / vocab_size)), 4)
    else:
        honores_r = 0.0
    freq_spectrum = Counter(vocab_counts.values())
    m2 = sum((m * m) * vm for m, vm in freq_spectrum.items())
    yules_k = round(10000.0 * (m2 - word_count) / (word_count * word_count), 4) if word_count > 0 else 0.0

    # Punctuation frequency & Shannon entropy
    punct_counts = {p: raw.count(p) for p in PUNCT_MARKS}
    total_punct = sum(punct_counts.values())
    punct_per_100_words = round((total_punct / word_count) * 100.0, 4) if word_count > 0 else 0.0
    comma_per_100_words = round((punct_counts[","] / word_count) * 100.0, 4) if word_count > 0 else 0.0
    semicolon_per_100_words = round((punct_counts[";"] / word_count) * 100.0, 4) if word_count > 0 else 0.0
    punct_entropy = 0.0
    if total_punct > 0:
        for c in punct_counts.values():
            if c > 0:
                p = c / total_punct
                punct_entropy -= p * math.log2(p)
        punct_entropy = round(punct_entropy, 4)

    # POS & Dependency normalized distributions
    total_pos = max(sum(pos_counts.values()), 1)
    pos_distribution = {k: round(v / total_pos, 4) for k, v in pos_counts.most_common(15)}
    pos_noun_ratio = round((pos_counts.get("NOUN", 0) + pos_counts.get("PROPN", 0)) / total_pos, 4)
    pos_verb_ratio = round((pos_counts.get("VERB", 0) + pos_counts.get("AUX", 0)) / total_pos, 4)
    pos_adj_ratio = round(pos_counts.get("ADJ", 0) / total_pos, 4)
    pos_adv_ratio = round(pos_counts.get("ADV", 0) / total_pos, 4)
    pos_pron_ratio = round(pos_counts.get("PRON", 0) / total_pos, 4)
    pos_adp_ratio = round(pos_counts.get("ADP", 0) / total_pos, 4)
    lexical_density = round(
        (pos_counts.get("NOUN", 0) + pos_counts.get("PROPN", 0) + pos_counts.get("VERB", 0) + pos_counts.get("ADJ", 0) + pos_counts.get("ADV", 0)) / total_pos,
        4,
    )

    total_dep = max(sum(dep_counts.values()), 1)
    dependency_distribution = {k: round(v / total_dep, 4) for k, v in dep_counts.most_common(15)}

    # Syntactic complexity
    subord_count = sum(1 for t in lower_tokens if t in SUBORDINATORS)
    subord_per_sent = round(subord_count / max(sentence_count, 1), 4)
    mean_dep_dist = round(sum(dep_distances) / len(dep_distances), 4) if dep_distances else None

    # Readability scores
    alnum_chars = sum(1 for c in raw if c.isalnum())
    if word_count > 0 and sentence_count > 0:
        wps = word_count / sentence_count
        spw = total_syllables / word_count
        flesch_ease = round(206.835 - 1.015 * wps - 84.6 * spw, 2)
        fk_grade = round(0.39 * wps + 11.8 * spw - 15.59, 2)
        ari = round(4.71 * (alnum_chars / word_count) + 0.5 * wps - 21.43, 2)
        gunning_fog = round(0.4 * (wps + 100.0 * (complex_words / word_count)), 2)
    else:
        flesch_ease = fk_grade = ari = gunning_fog = 0.0

    # Function word frequency
    fw_counts = Counter(t for t in lower_tokens if t in FUNCTION_WORDS)
    fw_total = sum(fw_counts.values())
    function_word_ratio = round(fw_total / word_count, 4) if word_count > 0 else 0.0

    # N-gram distributions (top bigrams & trigrams)
    bigrams = Counter(" ".join(lower_tokens[i : i + 2]) for i in range(max(0, word_count - 1)))
    trigrams = Counter(" ".join(lower_tokens[i : i + 3]) for i in range(max(0, word_count - 2)))

    # Statistical AI predictability profile
    ai_profile = compute_ai_predictability(
        raw,
        lower_tokens,
        sentences,
        burstiness_cv=burstiness_cv,
        punct_entropy=punct_entropy,
        mattr=mattr,
    )

    return {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "word_count": word_count,
        "sentence_count": sentence_count,
        "char_count": char_count,
        "avg_sentence_length": avg_sentence_length,
        "sentence_length_std": round(sent_std, 4),
        "sentence_length_variance": sentence_length_variance,
        "avg_word_length": avg_word_length,
        "avg_syllables_per_word": avg_syllables_per_word,
        "complex_word_ratio": complex_word_ratio,
        "type_token_ratio": ttr,
        "mattr": mattr,
        "lexical_density": lexical_density,
        "lexical_diversity": {
            "guiraud_r": guiraud_r,
            "yules_k": yules_k,
        },
        "punctuation_frequency": {
            "per_100_words": punct_per_100_words,
            "comma_per_100_words": comma_per_100_words,
            "semicolon_per_100_words": semicolon_per_100_words,
            "total": total_punct,
            "counts": punct_counts,
        },
        "punctuation_entropy": punct_entropy,
        "vocabulary_richness": {
            "vocab_size": vocab_size,
            "honores_r": honores_r,
        },
        "hapax_legomena": {
            "count": hapax_count,
            "ratio": hapax_ratio,
        },
        "pos_ratios": {
            "noun": pos_noun_ratio,
            "verb": pos_verb_ratio,
            "adj": pos_adj_ratio,
            "adv": pos_adv_ratio,
            "pron": pos_pron_ratio,
            "adp": pos_adp_ratio,
        },
        "pos_distribution": pos_distribution,
        "dependency_distribution": dependency_distribution,
        "syntactic_complexity": {
            "subordinators_per_sentence": subord_per_sent,
            "mean_dependency_distance": mean_dep_dist,
            "clauses_per_sentence_estimate": round(1.0 + subord_per_sent, 4),
        },
        "sentence_length_burstiness": {
            "burstiness_index": burstiness_index,
            "coefficient_of_variation": burstiness_cv,
        },
        "readability_scores": {
            "flesch_reading_ease": flesch_ease,
            "flesch_kincaid_grade": fk_grade,
            "automated_readability_index": ari,
            "gunning_fog": gunning_fog,
        },
        "function_word_frequency": {
            "ratio": function_word_ratio,
            "top_function_words": dict(fw_counts.most_common(15)),
        },
        "ngram_distributions": {
            "top_bigrams": dict(bigrams.most_common(10)),
            "top_trigrams": dict(trigrams.most_common(10)),
        },
        "ai_predictability": ai_profile,
        "extractor_metadata": {
            **_SPACY_INFO,
            "python_version": platform.python_version(),
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
        },
    }


def extract_linguistic_features(text: str, *, use_spacy: bool = True) -> Dict[str, Any]:
    """Compute all stylometric, linguistic & statistical AI predictability features
    without modifying the original text. Records library and model versions."""
    raw = text or ""
    spacy_doc = None
    if use_spacy:
        nlp = _load_spacy()
        if nlp is not None and "parser" in nlp.pipe_names and "tagger" in nlp.pipe_names:
            spacy_doc = nlp(raw[:150000])
    return _extract_from_text_and_doc(raw, spacy_doc)


def extract_linguistic_features_batch(
    texts: Sequence[str],
    batch_size: int = 64,
    *,
    use_spacy: bool = True,
) -> List[Dict[str, Any]]:
    """Fast batched stylometric, linguistic & AI predictability extraction via spaCy nlp.pipe()."""
    if not texts:
        return []
    raw_list = [t or "" for t in texts]
    if use_spacy:
        nlp = _load_spacy()
        if nlp is not None and "parser" in nlp.pipe_names and "tagger" in nlp.pipe_names:
            capped = [t[:150000] for t in raw_list]
            results: List[Dict[str, Any]] = []
            for raw, doc in zip(raw_list, nlp.pipe(capped, batch_size=batch_size)):
                results.append(_extract_from_text_and_doc(raw, doc))
            return results
    return [_extract_from_text_and_doc(raw, None) for raw in raw_list]


def is_current_feature_schema(feats: Optional[Dict[str, Any]]) -> bool:
    return (
        isinstance(feats, dict)
        and feats.get("feature_schema_version") == FEATURE_SCHEMA_VERSION
        and isinstance(feats.get("ai_predictability"), dict)
        and "ai_predictability_score" in feats["ai_predictability"]
    )


def flatten_stylometric_and_ai_columns(feats: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Flatten nested stylometric, linguistic & AI predictability features into
    cleanly named, flat tabular CSV columns (STYLOMETRIC_AI_CSV_COLUMNS)."""
    if not feats:
        return {col: "" for col in STYLOMETRIC_AI_CSV_COLUMNS}

    lex = feats.get("lexical_diversity") or {}
    punct = feats.get("punctuation_frequency") or {}
    vocab = feats.get("vocabulary_richness") or {}
    hapax = feats.get("hapax_legomena") or {}
    syn = feats.get("syntactic_complexity") or {}
    burst = feats.get("sentence_length_burstiness") or {}
    read = feats.get("readability_scores") or {}
    fw = feats.get("function_word_frequency") or {}
    pos_r = feats.get("pos_ratios") or {}
    ai = feats.get("ai_predictability") or {}

    return {
        # Block 3: Stylometric & Lexical Diversity
        "stylo_word_count": feats.get("word_count", ""),
        "stylo_sentence_count": feats.get("sentence_count", ""),
        "stylo_char_count": feats.get("char_count", ""),
        "stylo_avg_sentence_length": feats.get("avg_sentence_length", ""),
        "stylo_sentence_length_std": feats.get("sentence_length_std", ""),
        "stylo_sentence_length_variance": feats.get("sentence_length_variance", ""),
        "stylo_avg_word_length": feats.get("avg_word_length", ""),
        "stylo_avg_syllables_per_word": feats.get("avg_syllables_per_word", ""),
        "stylo_complex_word_ratio": feats.get("complex_word_ratio", ""),
        "stylo_type_token_ratio": feats.get("type_token_ratio", ""),
        "stylo_mattr": feats.get("mattr", ""),
        "stylo_guiraud_r": lex.get("guiraud_r", ""),
        "stylo_yules_k": lex.get("yules_k", ""),
        "stylo_honores_r": vocab.get("honores_r", ""),
        "stylo_vocab_size": vocab.get("vocab_size", ""),
        "stylo_hapax_count": hapax.get("count", ""),
        "stylo_hapax_ratio": hapax.get("ratio", ""),
        "stylo_function_word_ratio": fw.get("ratio", ""),
        "stylo_lexical_density": feats.get("lexical_density", ""),
        # Block 4: Syntactic, Punctuation, POS & Readability Linguistic Features
        "ling_punctuation_per_100_words": punct.get("per_100_words", ""),
        "ling_punctuation_entropy": feats.get("punctuation_entropy", ""),
        "ling_comma_per_100_words": punct.get("comma_per_100_words", ""),
        "ling_semicolon_per_100_words": punct.get("semicolon_per_100_words", ""),
        "ling_subordinators_per_sentence": syn.get("subordinators_per_sentence", ""),
        "ling_mean_dependency_distance": syn.get("mean_dependency_distance") if syn.get("mean_dependency_distance") is not None else "",
        "ling_clauses_per_sentence_est": syn.get("clauses_per_sentence_estimate", ""),
        "ling_burstiness_index": burst.get("burstiness_index", ""),
        "ling_burstiness_cv": burst.get("coefficient_of_variation", ""),
        "ling_flesch_reading_ease": read.get("flesch_reading_ease", ""),
        "ling_flesch_kincaid_grade": read.get("flesch_kincaid_grade", ""),
        "ling_automated_readability_index": read.get("automated_readability_index", ""),
        "ling_gunning_fog": read.get("gunning_fog", ""),
        "ling_pos_noun_ratio": pos_r.get("noun", ""),
        "ling_pos_verb_ratio": pos_r.get("verb", ""),
        "ling_pos_adj_ratio": pos_r.get("adj", ""),
        "ling_pos_adv_ratio": pos_r.get("adv", ""),
        "ling_pos_pron_ratio": pos_r.get("pron", ""),
        "ling_pos_adp_ratio": pos_r.get("adp", ""),
        # Block 5: Statistical AI Predictability & Forensics
        "ai_predictability_score": ai.get("ai_predictability_score", ""),
        "ai_predictability_pct": ai.get("ai_predictability_pct", ""),
        "ai_predictability_band": ai.get("ai_predictability_band", ""),
        "ai_shannon_token_entropy": ai.get("shannon_token_entropy", ""),
        "ai_bigram_conditional_entropy": ai.get("bigram_conditional_entropy", ""),
        "ai_local_perplexity_proxy": ai.get("local_perplexity_proxy", ""),
        "ai_compression_ratio": ai.get("compression_ratio", ""),
        "ai_lz_predictability_index": ai.get("lz_predictability_index", ""),
        "ai_sentence_uniformity_score": ai.get("sentence_uniformity_score", ""),
        "ai_ngram_repetition_rate": ai.get("ngram_repetition_rate", ""),
        "ai_discourse_marker_per_1k": ai.get("discourse_marker_per_1k", ""),
        "ai_scoring_method": ai.get("scoring_method", ""),
    }
