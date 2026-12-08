from __future__ import annotations

import math
import platform
import re
import statistics
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from backend.app.services.excerpt_engine import WORD_TOKEN_RE

FUNCTION_WORDS = {
    "the", "of", "and", "to", "in", "a", "is", "that", "for", "it", "as", "was", "with", "be", "by",
    "on", "not", "he", "i", "this", "are", "or", "his", "from", "at", "which", "but", "have", "an",
    "had", "they", "you", "were", "their", "one", "all", "we", "can", "her", "has", "there", "been",
    "if", "more", "when", "will", "would", "who", "so", "no", "into", "than", "also", "such", "may",
    "should", "could", "must", "however", "therefore", "thus", "although", "whereas", "while", "since",
    "because", "between", "through", "during", "within", "without", "among", "under", "over", "after",
    "before", "about", "these", "those", "its", "our", "them", "been", "being", "does", "did",
}

SUBORDINATORS = {
    "although", "though", "whereas", "while", "because", "since", "unless", "until", "whenever",
    "wherever", "whether", "provided", "assuming", "that", "which", "who", "whom", "whose", "if",
}

PUNCT_MARKS = (",", ".", ";", ":", "?", "!", "-", "(", ")", '"', "'")

_SPACY_NLP = None
_SPACY_INFO: Dict[str, str] = {}


def _load_spacy():
    global _SPACY_NLP, _SPACY_INFO
    if _SPACY_NLP is not None:
        return _SPACY_NLP if _SPACY_NLP is not False else None
    try:
        import spacy

        spacy_ver = getattr(spacy, "__version__", "unknown")
        for model_name in ("en_core_web_sm", "en_core_web_md", "en_core_web_lg"):
            try:
                _SPACY_NLP = spacy.load(model_name)
                _SPACY_INFO = {
                    "library": "spacy",
                    "spacy_version": spacy_ver,
                    "model_name": model_name,
                    "model_version": str(_SPACY_NLP.meta.get("version", "unknown")),
                }
                return _SPACY_NLP
            except Exception:
                continue
        # Blank tokenizer fallback with spaCy installed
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


def extract_linguistic_features(text: str) -> Dict[str, Any]:
    """Compute all 20 Section 16 linguistic & stylometric features without modifying the original text.
    Records library and model versions for full research reproducibility."""
    raw = text or ""
    tokens = WORD_TOKEN_RE.findall(raw)
    lower_tokens = [t.lower() for t in tokens]
    word_count = len(tokens)
    char_count = len(raw)

    # Sentences
    nlp = _load_spacy()
    pos_counts: Counter[str] = Counter()
    dep_counts: Counter[str] = Counter()
    dep_distances: List[int] = []
    sentences: List[str] = []

    if nlp is not None and "parser" in nlp.pipe_names and "tagger" in nlp.pipe_names:
        doc = nlp(raw)
        sentences = [s.text.strip() for s in doc.sents if s.text.strip()]
        for token in doc:
            if not token.is_space:
                pos_counts[token.pos_ or "X"] += 1
                if token.dep_:
                    dep_counts[token.dep_] += 1
                    dep_distances.append(abs(token.i - token.head.i))
    else:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw.strip()) if s.strip()]
        for tok in tokens:
            pos_counts[_heuristic_pos_tag(tok)] += 1
        # Lightweight clause-structure proxy when full dependency parser isn't loaded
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
    # Goh-Barabasi burstiness index: (sigma - mu) / (sigma + mu) in [-1, 1] + CV
    burstiness_index = (
        round((sent_std - avg_sentence_length) / (sent_std + avg_sentence_length), 4)
        if (sent_std + avg_sentence_length) > 0
        else 0.0
    )
    burstiness_cv = round(sent_std / avg_sentence_length, 4) if avg_sentence_length > 0 else 0.0

    # Word length
    avg_word_length = round(sum(len(t) for t in tokens) / word_count, 4) if word_count > 0 else 0.0

    # Lexical diversity / vocabulary richness / hapax legomena
    vocab_counts = Counter(lower_tokens)
    vocab_size = len(vocab_counts)
    ttr = round(vocab_size / word_count, 4) if word_count > 0 else 0.0
    mattr = _compute_mattr(lower_tokens, window=50)
    guiraud_r = round(vocab_size / math.sqrt(word_count), 4) if word_count > 0 else 0.0

    hapax_count = sum(1 for c in vocab_counts.values() if c == 1)
    hapax_ratio = round(hapax_count / word_count, 4) if word_count > 0 else 0.0
    # Honore's R = 100 * log(N) / (1 - V1/V)
    if word_count > 1 and vocab_size > 0 and hapax_count < vocab_size:
        honores_r = round((100.0 * math.log(word_count)) / (1.0 - (hapax_count / vocab_size)), 4)
    else:
        honores_r = 0.0
    # Yule's K
    freq_spectrum = Counter(vocab_counts.values())
    m2 = sum((m * m) * vm for m, vm in freq_spectrum.items())
    yules_k = round(10000.0 * (m2 - word_count) / (word_count * word_count), 4) if word_count > 0 else 0.0

    # Punctuation frequency & Shannon entropy
    punct_counts = {p: raw.count(p) for p in PUNCT_MARKS}
    total_punct = sum(punct_counts.values())
    punct_per_100_words = round((total_punct / word_count) * 100.0, 4) if word_count > 0 else 0.0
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
    total_dep = max(sum(dep_counts.values()), 1)
    dependency_distribution = {k: round(v / total_dep, 4) for k, v in dep_counts.most_common(15)}

    # Syntactic complexity
    subord_count = sum(1 for t in lower_tokens if t in SUBORDINATORS)
    subord_per_sent = round(subord_count / max(sentence_count, 1), 4)
    mean_dep_dist = round(sum(dep_distances) / len(dep_distances), 4) if dep_distances else None

    # Readability scores
    total_syllables = sum(_count_syllables(t) for t in tokens)
    complex_words = sum(1 for t in tokens if _count_syllables(t) >= 3)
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

    return {
        "word_count": word_count,
        "sentence_count": sentence_count,
        "char_count": char_count,
        "avg_sentence_length": avg_sentence_length,
        "sentence_length_variance": sentence_length_variance,
        "avg_word_length": avg_word_length,
        "type_token_ratio": ttr,
        "mattr": mattr,
        "lexical_diversity": {
            "guiraud_r": guiraud_r,
            "yules_k": yules_k,
        },
        "punctuation_frequency": {
            "per_100_words": punct_per_100_words,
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
        "extractor_metadata": {
            **_SPACY_INFO,
            "python_version": platform.python_version(),
        },
    }
