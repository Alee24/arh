from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.app.services.content_exclusion import CleanProseSegment, anonymize_pii_text, detect_pii_in_text

# Documented, deterministic, reproducible word tokenization rule:
# Matches contiguous Unicode alphanumeric word tokens allowing internal apostrophes or hyphens
# (e.g., "don't", "decision-making", "2020", "socio-economic").
WORD_TOKEN_RE = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*", re.UNICODE)
TOKENIZATION_RULE_DOC = "regex:[^\\W_]+(?:['’-][^\\W_]+)* (Unicode word tokens with internal apostrophe/hyphen preserved)"

SENTENCE_END_RE = re.compile(r"[.!?][\"”'\)\]]*\s*$")


def tokenize_words_with_spans(text: str) -> List[Tuple[str, int, int]]:
    """Return list of (token, start_char, end_char) using the documented tokenization rule."""
    return [(m.group(0), m.start(), m.end()) for m in WORD_TOKEN_RE.finditer(text)]


def count_words(text: str) -> int:
    """Reproducible word count matching exact tokenization rule."""
    return len(WORD_TOKEN_RE.findall(text))


@dataclass
class IndexedWord:
    token: str
    char_start: int
    char_end: int
    page_num: int
    section_name: str
    chapter_name: Optional[str]
    is_sentence_start: bool
    is_sentence_end: bool


@dataclass
class ExtractedExcerptCandidate:
    excerpt_text: str
    anonymized_text: Optional[str]
    target_word_count: int
    actual_word_count: int
    section_name: str
    chapter_name: Optional[str]
    start_page: int
    end_page: int
    start_word_offset: int
    end_word_offset: int
    extraction_strategy: str
    extraction_method: str
    extraction_seed: int
    is_nested: bool = False
    parent_passage_id: Optional[str] = None
    overlap_group_id: Optional[str] = None
    pii_detected: bool = False
    pii_types: List[str] = field(default_factory=list)


@dataclass
class ExtractionFailureRecord:
    target_word_count: int
    strategy: str
    section_name: Optional[str]
    reason: str
    available_words: int


@dataclass
class ExcerptExtractionOutcome:
    excerpts: List[ExtractedExcerptCandidate] = field(default_factory=list)
    failures: List[ExtractionFailureRecord] = field(default_factory=list)
    total_eligible_words: int = 0
    tokenization_rule: str = TOKENIZATION_RULE_DOC


def _build_word_stream(segments: Sequence[CleanProseSegment]) -> Tuple[str, List[IndexedWord]]:
    """Concatenate clean prose segments into an indexed word stream preserving verbatim text
    and mapping every word to its original page, section, chapter, and sentence boundaries."""
    parts: List[str] = []
    words: List[IndexedWord] = []
    cursor = 0

    for idx, seg in enumerate(segments):
        if idx > 0:
            parts.append("\n\n")
            cursor += 2
        text = seg.text
        parts.append(text)
        spans = tokenize_words_with_spans(text)
        for w_i, (tok, s_c, e_c) in enumerate(spans):
            # Look at gap before token to determine sentence start
            if w_i == 0:
                is_sent_start = True
            else:
                prev_end = spans[w_i - 1][2]
                gap_before = text[prev_end:s_c]
                is_sent_start = bool(re.search(r"[.!?][\"”'\)\]]*\s+$", gap_before))

            # Look at trailing punctuation right after token to determine sentence end
            next_start = spans[w_i + 1][1] if w_i + 1 < len(spans) else len(text)
            gap_after = text[e_c:next_start]
            is_sent_end = bool(re.match(r"^[\"”'\)\]]*[.!?](?:[\"”'\)\]]*)?(?:\s|$)", gap_after)) or (
                w_i == len(spans) - 1 and bool(SENTENCE_END_RE.search(text[s_c:]))
            )

            words.append(
                IndexedWord(
                    token=tok,
                    char_start=cursor + s_c,
                    char_end=cursor + e_c,
                    page_num=seg.page_num,
                    section_name=seg.section_name,
                    chapter_name=seg.chapter_name,
                    is_sentence_start=is_sent_start,
                    is_sentence_end=is_sent_end,
                )
            )
        cursor += len(text)

    return "".join(parts), words


def _slice_verbatim_excerpt(full_text: str, words: List[IndexedWord], start_idx: int, end_idx: int) -> str:
    """Slice verbatim text from start_idx (inclusive) to end_idx (exclusive), keeping trailing
    punctuation immediately attached to the final word without altering prose."""
    c_start = words[start_idx].char_start
    c_end = words[end_idx - 1].char_end
    # Include immediate closing punctuation attached to the last token (e.g. '.', '."', '?)')
    tail_lookahead = full_text[c_end : c_end + 4]
    m_punct = re.match(r"^[,.;:!?\"”'\)\]]+", tail_lookahead)
    if m_punct:
        c_end += len(m_punct.group(0))
    return full_text[c_start:c_end].strip()


def _adjust_for_sentence_integrity(
    words: List[IndexedWord],
    start_idx: int,
    target_len: int,
    min_bound: int,
    max_bound: int,
    tolerance_pct: float,
) -> Optional[Tuple[int, int]]:
    """Adjust [start_idx, end_idx) to align with complete sentence boundaries within
    configurable +/- tolerance_pct deviation of target_len."""
    n = len(words)
    max_bound = min(max_bound, n)
    min_bound = max(min_bound, 0)
    tol_words = max(5, int(round(target_len * (tolerance_pct / 100.0))))
    min_len = max(1, target_len - tol_words)
    max_len = target_len + tol_words

    # Find nearest sentence start near start_idx
    best_start = start_idx
    if not words[start_idx].is_sentence_start:
        # Search forward first within tolerance, then backward
        fwd = next(
            (i for i in range(start_idx, min(max_bound - min_len + 1, start_idx + tol_words + 1)) if words[i].is_sentence_start),
            None,
        )
        bwd = next(
            (i for i in range(start_idx - 1, max(min_bound - 1, start_idx - tol_words - 1), -1) if words[i].is_sentence_start),
            None,
        )
        if fwd is not None and bwd is not None:
            best_start = fwd if (fwd - start_idx) <= (start_idx - bwd) else bwd
        elif fwd is not None:
            best_start = fwd
        elif bwd is not None:
            best_start = bwd

    ideal_end = best_start + target_len
    if best_start + min_len > max_bound:
        return None

    # Search for sentence end closest to ideal_end within [min_len, max_len]
    low_end = max(best_start + min_len, min_bound + 1)
    high_end = min(best_start + max_len, max_bound)
    candidates = [e for e in range(low_end, high_end + 1) if words[e - 1].is_sentence_end]
    if candidates:
        best_end = min(candidates, key=lambda e: abs(e - ideal_end))
        return best_start, best_end

    # Fallback: clip at ideal_end if bounded
    if ideal_end <= max_bound:
        return best_start, ideal_end
    return best_start, max_bound


def _overlaps_any(start: int, end: int, occupied: List[Tuple[int, int]]) -> bool:
    return any(start < o_end and end > o_start for o_start, o_end in occupied)


def _find_non_overlapping_window(
    words: List[IndexedWord],
    *,
    target_len: int,
    window_start: int,
    window_end: int,
    occupied: List[Tuple[int, int]],
    strategy: str,
    extraction_method: str,
    tolerance_pct: float,
    rng: random.Random,
) -> Optional[Tuple[int, int]]:
    """Find an eligible [start, end) word window respecting strategy, sentence integrity,
    and non-overlapping constraints."""
    avail = window_end - window_start
    if avail < target_len and extraction_method == "exact_word_count":
        return None
    tol_words = max(5, int(round(target_len * (tolerance_pct / 100.0))))
    if extraction_method == "sentence_preserving" and avail < max(1, target_len - tol_words):
        return None

    max_start = max(window_start, window_end - target_len)

    # Generate candidate start positions according to strategy
    candidate_starts: List[int] = []
    if strategy == "random":
        # Sample up to 32 deterministic random positions
        pool_size = max_start - window_start + 1
        if pool_size <= 32:
            candidate_starts = list(range(window_start, max_start + 1))
            rng.shuffle(candidate_starts)
        else:
            candidate_starts = [rng.randint(window_start, max_start) for _ in range(40)]
    else:
        # Center-outward search (for middle_body, section_specific, stratified)
        mid = window_start + max((avail - target_len) // 2, 0)
        step = max(1, target_len // 4)
        candidate_starts.append(mid)
        offset = step
        while mid - offset >= window_start or mid + offset <= max_start:
            if mid + offset <= max_start:
                candidate_starts.append(mid + offset)
            if mid - offset >= window_start:
                candidate_starts.append(mid - offset)
            offset += step
        # Also test exact boundary starts
        candidate_starts.extend([window_start, max_start])

    seen_s: set[int] = set()
    for s in candidate_starts:
        s = max(window_start, min(s, max_start))
        if s in seen_s:
            continue
        seen_s.add(s)

        if extraction_method == "sentence_preserving":
            adjusted = _adjust_for_sentence_integrity(
                words, s, target_len, window_start, window_end, tolerance_pct
            )
            if not adjusted:
                continue
            cand_s, cand_e = adjusted
        else:
            cand_s, cand_e = s, s + target_len
            if cand_e > window_end:
                continue

        if not _overlaps_any(cand_s, cand_e, occupied):
            return cand_s, cand_e

    # Exhaustive linear scan fallback if sparse gaps remain
    pos = window_start
    while pos + target_len <= window_end:
        if extraction_method == "sentence_preserving":
            adjusted = _adjust_for_sentence_integrity(
                words, pos, target_len, window_start, window_end, tolerance_pct
            )
            if adjusted and not _overlaps_any(adjusted[0], adjusted[1], occupied):
                return adjusted
        else:
            if not _overlaps_any(pos, pos + target_len, occupied):
                return pos, pos + target_len
        pos += max(10, target_len // 5)

    return None


def extract_academic_excerpts(
    segments: Sequence[CleanProseSegment],
    *,
    word_lengths: Optional[List[int]] = None,
    excerpts_per_length: int = 1,
    strategy: str = "middle_body",  # middle_body, random, section_specific, stratified
    extraction_method: str = "exact_word_count",  # exact_word_count, sentence_preserving
    sentence_tolerance_pct: float = 15.0,
    middle_start_pct: float = 30.0,
    middle_end_pct: float = 70.0,
    selected_sections: Optional[List[str]] = None,
    nested_mode: bool = False,
    allow_overlap: bool = False,
    seed: int = 42,
    document_key: str = "doc",
) -> ExcerptExtractionOutcome:
    """Extract configurable academic prose excerpts with exact/sentence-preserving word counts,
    reproducible seeding, non-overlapping default, optional nested passages, and honest failure reporting."""
    lengths = sorted({int(x) for x in (word_lengths or [100, 250, 500, 1000]) if int(x) >= 20})
    if not lengths:
        lengths = [250]

    # Filter segments for section-specific extraction if requested
    working_segments = list(segments)
    if strategy == "section_specific" and selected_sections:
        wanted = {s.lower().strip() for s in selected_sections}
        working_segments = [seg for seg in segments if seg.section_name.lower() in wanted]

    full_text, words = _build_word_stream(working_segments)
    total_words = len(words)

    if total_words == 0:
        failures = [
            ExtractionFailureRecord(
                target_word_count=L,
                strategy=strategy,
                section_name=",".join(selected_sections) if selected_sections else None,
                reason="No eligible academic prose remained after segmentation and content exclusion.",
                available_words=0,
            )
            for L in lengths
        ]
        return ExcerptExtractionOutcome(excerpts=[], failures=failures, total_eligible_words=0)

    # Deterministic per-document RNG
    doc_seed_int = int(hashlib.sha256(f"{seed}:{document_key}".encode("utf-8")).hexdigest()[:12], 16)
    rng = random.Random(doc_seed_int)

    # Compute eligible window bounds for each strategy
    if strategy == "middle_body":
        w_start = int(total_words * (middle_start_pct / 100.0))
        w_end = int(total_words * (middle_end_pct / 100.0))
        # Ensure window covers at least the largest requested length if full body is sufficient
        max_len = max(lengths)
        if (w_end - w_start) < max_len and total_words >= max_len:
            center = total_words // 2
            half = max_len // 2
            w_start = max(0, center - half)
            w_end = min(total_words, w_start + max_len)
    else:
        w_start, w_end = 0, total_words

    # Section spans for stratified extraction
    section_ranges: List[Tuple[str, int, int]] = []
    if strategy == "stratified":
        cur_sec = words[0].section_name
        sec_s = 0
        for idx, w in enumerate(words):
            if w.section_name != cur_sec:
                section_ranges.append((cur_sec, sec_s, idx))
                cur_sec = w.section_name
                sec_s = idx
        section_ranges.append((cur_sec, sec_s, total_words))

    excerpts: List[ExtractedExcerptCandidate] = []
    failures: List[ExtractionFailureRecord] = []
    occupied: List[Tuple[int, int]] = []

    if nested_mode:
        # Controlled nested mode: select anchor window(s) large enough for the maximum length,
        # then slice all requested word lengths from the SAME starting passage!
        max_len = max(lengths)
        for rep in range(max(1, excerpts_per_length)):
            anchor = _find_non_overlapping_window(
                words,
                target_len=max_len,
                window_start=w_start,
                window_end=w_end,
                occupied=[] if allow_overlap else occupied,
                strategy=strategy,
                extraction_method=extraction_method,
                tolerance_pct=sentence_tolerance_pct,
                rng=rng,
            )
            if not anchor:
                # Try falling back to full eligible body if middle window was narrower
                if (w_start, w_end) != (0, total_words):
                    anchor = _find_non_overlapping_window(
                        words,
                        target_len=max_len,
                        window_start=0,
                        window_end=total_words,
                        occupied=[] if allow_overlap else occupied,
                        strategy=strategy,
                        extraction_method=extraction_method,
                        tolerance_pct=sentence_tolerance_pct,
                        rng=rng,
                    )
            if not anchor:
                for L in lengths:
                    failures.append(
                        ExtractionFailureRecord(
                            target_word_count=L,
                            strategy=strategy,
                            section_name=None,
                            reason=f"Insufficient eligible prose for nested passage of {max_len} words (available: {total_words}).",
                            available_words=total_words,
                        )
                    )
                continue

            anchor_s, anchor_e = anchor
            occupied.append((anchor_s, anchor_e))
            overlap_gid = f"OVL-{hashlib.sha256(f'{document_key}:{seed}:{anchor_s}:{anchor_e}'.encode()).hexdigest()[:12].upper()}"
            parent_pid = f"PAS-{hashlib.sha256(f'{document_key}:{seed}:{anchor_s}:{anchor_e}'.encode()).hexdigest()[:12].upper()}"

            for L in lengths:
                if extraction_method == "sentence_preserving":
                    sub_win = _adjust_for_sentence_integrity(
                        words, anchor_s, L, anchor_s, anchor_e, sentence_tolerance_pct
                    )
                    if not sub_win:
                        sub_s, sub_e = anchor_s, min(anchor_s + L, anchor_e)
                    else:
                        sub_s, sub_e = sub_win
                else:
                    sub_s, sub_e = anchor_s, min(anchor_s + L, total_words)

                txt = _slice_verbatim_excerpt(full_text, words, sub_s, sub_e)
                actual_wc = count_words(txt)
                pii_found, pii_types = detect_pii_in_text(txt)
                excerpts.append(
                    ExtractedExcerptCandidate(
                        excerpt_text=txt,
                        anonymized_text=anonymize_pii_text(txt) if pii_found else txt,
                        target_word_count=L,
                        actual_word_count=actual_wc,
                        section_name=words[sub_s].section_name,
                        chapter_name=words[sub_s].chapter_name,
                        start_page=words[sub_s].page_num,
                        end_page=words[sub_e - 1].page_num,
                        start_word_offset=sub_s,
                        end_word_offset=sub_e,
                        extraction_strategy=strategy,
                        extraction_method=extraction_method,
                        extraction_seed=seed,
                        is_nested=True,
                        parent_passage_id=parent_pid,
                        overlap_group_id=overlap_gid,
                        pii_detected=pii_found,
                        pii_types=pii_types,
                    )
                )
        return ExcerptExtractionOutcome(
            excerpts=excerpts,
            failures=failures,
            total_eligible_words=total_words,
        )

    # Standard (non-overlapping by default) multi-length extraction
    # Process larger lengths first so they get clean contiguous blocks without fragmentation
    ordered_lengths = sorted(lengths, reverse=True)
    strat_cursor = 0

    for L in ordered_lengths:
        for _rep in range(max(1, excerpts_per_length)):
            win: Optional[Tuple[int, int]] = None

            if strategy == "stratified" and section_ranges:
                # Try rotating across eligible sections so samples distribute across sections
                for attempt in range(len(section_ranges)):
                    sec_name, s_lo, s_hi = section_ranges[(strat_cursor + attempt) % len(section_ranges)]
                    win = _find_non_overlapping_window(
                        words,
                        target_len=L,
                        window_start=s_lo,
                        window_end=s_hi,
                        occupied=[] if allow_overlap else occupied,
                        strategy="middle_body",
                        extraction_method=extraction_method,
                        tolerance_pct=sentence_tolerance_pct,
                        rng=rng,
                    )
                    if win:
                        strat_cursor = (strat_cursor + attempt + 1) % len(section_ranges)
                        break

            if not win:
                win = _find_non_overlapping_window(
                    words,
                    target_len=L,
                    window_start=w_start,
                    window_end=w_end,
                    occupied=[] if allow_overlap else occupied,
                    strategy=strategy,
                    extraction_method=extraction_method,
                    tolerance_pct=sentence_tolerance_pct,
                    rng=rng,
                )

            # If central 30–70% window already filled by other lengths, allow remaining clean body
            if not win and (w_start, w_end) != (0, total_words):
                win = _find_non_overlapping_window(
                    words,
                    target_len=L,
                    window_start=0,
                    window_end=total_words,
                    occupied=[] if allow_overlap else occupied,
                    strategy=strategy,
                    extraction_method=extraction_method,
                    tolerance_pct=sentence_tolerance_pct,
                    rng=rng,
                )

            if not win:
                failures.append(
                    ExtractionFailureRecord(
                        target_word_count=L,
                        strategy=strategy,
                        section_name=",".join(selected_sections) if selected_sections else None,
                        reason=f"Insufficient non-overlapping eligible academic prose for {L}-word excerpt (total eligible words: {total_words}).",
                        available_words=total_words,
                    )
                )
                continue

            cand_s, cand_e = win
            overlap_gid: Optional[str] = None
            if allow_overlap and _overlaps_any(cand_s, cand_e, occupied):
                overlap_gid = f"OVL-{hashlib.sha256(f'{document_key}:{cand_s}'.encode()).hexdigest()[:10].upper()}"
            occupied.append((cand_s, cand_e))

            txt = _slice_verbatim_excerpt(full_text, words, cand_s, cand_e)
            actual_wc = count_words(txt)
            # Guarantee exact word count if trailing punctuation caused mismatch in exact mode
            if extraction_method == "exact_word_count" and actual_wc != L:
                # Re-slice strictly to exact token end
                txt = full_text[words[cand_s].char_start : words[cand_e - 1].char_end].strip()
                actual_wc = count_words(txt)

            pii_found, pii_types = detect_pii_in_text(txt)
            excerpts.append(
                ExtractedExcerptCandidate(
                    excerpt_text=txt,
                    anonymized_text=anonymize_pii_text(txt) if pii_found else txt,
                    target_word_count=L,
                    actual_word_count=actual_wc,
                    section_name=words[cand_s].section_name,
                    chapter_name=words[cand_s].chapter_name,
                    start_page=words[cand_s].page_num,
                    end_page=words[cand_e - 1].page_num,
                    start_word_offset=cand_s,
                    end_word_offset=cand_e,
                    extraction_strategy=strategy,
                    extraction_method=extraction_method,
                    extraction_seed=seed,
                    is_nested=False,
                    overlap_group_id=overlap_gid,
                    pii_detected=pii_found,
                    pii_types=pii_types,
                )
            )

    # Sort returned excerpts ascending by target_word_count, then start_word_offset
    excerpts.sort(key=lambda e: (e.target_word_count, e.start_word_offset))
    return ExcerptExtractionOutcome(
        excerpts=excerpts,
        failures=failures,
        total_eligible_words=total_words,
    )
