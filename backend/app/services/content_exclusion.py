from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from backend.app.services.document_parser import ParsedBlock
from backend.app.services.segmentation_engine import DetectedSection

# Configurable default exclusion rules matching Section 8
DEFAULT_EXCLUSION_CONFIG: Dict[str, Any] = {
    "exclude_front_matter": True,
    "exclude_abstract": True,  # Abstracts excluded by default, configurable
    "exclude_toc": True,
    "exclude_references": True,
    "exclude_appendices": True,
    "exclude_tables": True,
    "exclude_equations": True,
    "exclude_code": True,
    "exclude_captions": True,
    "exclude_footnotes": True,
    "exclude_headers_footers": True,
    "exclude_page_numbers": True,
    "exclude_watermarks": True,
    "exclude_questionnaires": True,
    "exclude_abbreviations": True,
    "exclude_block_quotes": True,
    "exclude_corrupted_ocr": True,
    "exclude_boilerplate": True,
    "exclude_navigation": True,
    "detect_pii": True,
    "exclude_pii_blocks": False,
}

CAPTION_RE = re.compile(
    r"^\s*(?:fig(?:ure)?\.?|table|tbl\.?|chart|plate|map|diagram|equation|eq\.?|scheme|box)\s+\d+(?:[\.\-]\d+)*\s*[:.\-–—]",
    re.IGNORECASE,
)
SOURCE_LINE_RE = re.compile(r"^\s*(?:source|adapted\s+from|note)\s*:\s*", re.IGNORECASE)
TOC_LEADER_RE = re.compile(r"\.{4,}\s*(?:\d+|[ivxlcdm]+)\s*$", re.IGNORECASE)
ABBREV_LINE_RE = re.compile(r"^\s*[A-Z]{2,10}(?:/[A-Z]{2,6})?\s*[:\-–—\t]+\s*[A-Z][a-zA-Z\s,()&]{4,90}$")

# Mathematical equations
MATH_SYMBOLS_RE = re.compile(r"[∑∏∫√∞≈≠≤≥±∂∇∈∉∀∃λμσθαβγδΔΩπ]|\\(?:frac|sum|int|alpha|beta|begin\{equation\}|sqrt|mathbb)")
EQUATION_NUM_RE = re.compile(r"\(\s*\d+(?:\.\d+)*\s*\)\s*$")
MATH_OPS_RE = re.compile(r"[=<>±×÷^_+\-*/{}\[\]]")

# Programming code blocks
CODE_LINE_RE = re.compile(
    r"(?:^\s*(?:def\s+\w+\s*\(|class\s+\w+\s*[\(:]|import\s+\w+|from\s+[\w.]+\s+import\b|#include\s*<|public\s+(?:static\s+)?(?:void|class|int)|function\s+\w+\s*\(|const\s+\w+\s*=|let\s+\w+\s*=|SELECT\s+.+\s+FROM\s+|CREATE\s+TABLE\s+|```)"
    r"|;\s*$|=>\s*\{|\{\s*$|\}\s*(?:else|catch|finally)?\s*$)",
    re.MULTILINE,
)

# Questionnaire / Survey forms
SURVEY_RE = re.compile(
    r"(?:strongly\s+agree|strongly\s+disagree|neither\s+agree\s+nor\s+disagree|tick\s+(?:where|as)\s+appropriate"
    r"|please\s+(?:tick|check|circle|indicate)\s+|likert\s+scale|\[ ?\]|\(\s*\)\s*(?:yes|no|male|female)"
    r"|^\s*(?:q\d+|item\s+\d+)\s*[\.\):]\s+)",
    re.IGNORECASE | re.MULTILINE,
)

# Reference / Bibliography entry pattern (APA / Harvard / IEEE)
REFERENCE_ENTRY_RE = re.compile(
    r"(?:^\s*\[\d+\]\s+[A-Z]|^\s*[A-Z][a-zA-Z\-]+,\s*(?:[A-Z]\.\s*){1,3}\(?\d{4}[a-z]?\)?\."
    r"|doi:\s*10\.\d{4,9}/|https?://doi\.org/10\.|et\s+al\.\s*\(\d{4}\).*pp\.\s*\d+)",
    re.IGNORECASE | re.MULTILINE,
)

# Web navigation / Repository boilerplate
NAV_BOILERPLATE_RE = re.compile(
    r"(?:skip\s+to\s+main\s+content|cookie\s+policy|privacy\s+policy|terms\s+of\s+use|sign\s+in\s+to\s+download"
    r"|downloaded\s+from\s+https?://|this\s+work\s+is\s+licensed\s+under|creative\s+commons\s+attribution"
    r"|all\s+rights\s+reserved|institutional\s+repository\s+handle|view/open\s+pdf)",
    re.IGNORECASE,
)

# Direct / Block quotation detection
DIRECT_QUOTE_RE = re.compile(r'^(?:["“\'][^"”\']{80,}["”\']\s*(?:\([^)]{2,60}\))?\.?)$', re.DOTALL)

# PII patterns (configurable)
EMAIL_PII_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_PII_RE = re.compile(r"(?:\+\d{1,3}[\s\-]?)?(?:\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{3,4})")
ID_NUMBER_PII_RE = re.compile(r"\b(?:reg(?:istration)?\.?\s*no\.?|student\s+id|national\s+id|passport\s+no\.?)\s*[:#]?\s*[A-Z0-9/\-]{5,20}\b", re.IGNORECASE)


@dataclass
class CleanProseSegment:
    text: str  # Original verbatim prose (no rewriting or grammar modification!)
    section_name: str
    chapter_name: Optional[str]
    page_num: int
    pii_detected: bool = False
    pii_types: List[str] = field(default_factory=list)


@dataclass
class ExclusionResult:
    segments: List[CleanProseSegment] = field(default_factory=list)
    excluded_counts: Dict[str, int] = field(default_factory=dict)
    total_blocks_seen: int = 0
    total_blocks_kept: int = 0


def detect_pii_in_text(text: str) -> Tuple[bool, List[str]]:
    types: List[str] = []
    if EMAIL_PII_RE.search(text):
        types.append("email")
    if PHONE_PII_RE.search(text):
        # Avoid matching years or page ranges like 2015-2020
        for m in PHONE_PII_RE.finditer(text):
            digits = re.sub(r"\D", "", m.group(0))
            if len(digits) >= 9:
                types.append("phone")
                break
    if ID_NUMBER_PII_RE.search(text):
        types.append("identifier_number")
    return bool(types), types


def anonymize_pii_text(text: str) -> str:
    out = EMAIL_PII_RE.sub("[REDACTED_EMAIL]", text)
    out = ID_NUMBER_PII_RE.sub("[REDACTED_ID]", out)

    def _mask_phone(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return "[REDACTED_PHONE]" if len(digits) >= 9 else m.group(0)

    out = PHONE_PII_RE.sub(_mask_phone, out)
    return out


def _is_tabular_text(text: str) -> bool:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    # Multiple tabs or wide multi-space columns
    multi_col = sum(1 for ln in lines if len(re.split(r"\t+|\s{3,}", ln.strip())) >= 3)
    if multi_col >= max(2, int(len(lines) * 0.55)):
        return True
    # High density of numbers and short tokens across lines
    tokens = text.split()
    if len(tokens) >= 8:
        num_tokens = sum(1 for t in tokens if re.match(r"^[\d,.\-%()$£€]+$", t))
        if (num_tokens / len(tokens)) >= 0.45:
            return True
    return False


def _is_equation_block(text: str) -> bool:
    if MATH_SYMBOLS_RE.search(text):
        sym_count = len(MATH_SYMBOLS_RE.findall(text))
        if sym_count >= 2 or len(text.split()) <= 25:
            return True
    ops = len(MATH_OPS_RE.findall(text))
    non_space = max(len(re.sub(r"\s+", "", text)), 1)
    if (ops / non_space) >= 0.16 and len(text.split()) <= 45:
        return True
    if EQUATION_NUM_RE.search(text.strip()) and (ops >= 3 or "=" in text):
        return True
    return False


def _is_code_block(text: str) -> bool:
    matches = CODE_LINE_RE.findall(text)
    if len(matches) >= 2:
        return True
    if len(matches) == 1 and len(text.splitlines()) <= 6 and any(ch in text for ch in ("{", "}", "();", "==", "!=", "def ", "SELECT ")):
        return True
    return False


def _is_corrupted_ocr(text: str) -> bool:
    non_ws = re.sub(r"\s+", "", text)
    if not non_ws:
        return True
    broken = sum(1 for c in non_ws if c == "\ufffd" or ord(c) < 32 or c in "§¤¦¨¬¯°±²³´µ¶·¸¹º»¼½¾")
    if (broken / len(non_ws)) >= 0.04:
        return True
    alpha = sum(1 for c in non_ws if c.isalpha())
    if len(non_ws) >= 30 and (alpha / len(non_ws)) < 0.45:
        return True
    # Excessive single-character fragmented tokens (classic bad OCR)
    words = text.split()
    if len(words) >= 15:
        single_char = sum(1 for w in words if len(w) == 1 and w.lower() not in {"a", "i"})
        if (single_char / len(words)) >= 0.30:
            return True
    return False


def _is_reference_cluster(text: str) -> bool:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    hits = len(REFERENCE_ENTRY_RE.findall(text))
    if hits >= 2:
        return True
    if hits == 1 and len(text.split()) <= 60 and re.search(r"\b(?:19\d{2}|20\d{2})\b", text):
        return True
    return False


def _normalize_line_breaks_preserving_prose(text: str) -> str:
    """Rejoin PDF hard line-breaks inside a paragraph without altering spelling,
    punctuation, capitalization, or grammatical structure."""
    # Fix soft end-of-line hyphenation (e.g. "metho-\ndology" -> "methodology")
    out = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
    # Replace internal single newlines with a single space while keeping exact wording
    out = re.sub(r"\s*\n\s*", " ", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip()


def apply_content_exclusion(
    sections: List[DetectedSection],
    exclusion_config: Optional[Dict[str, Any]] = None,
) -> ExclusionResult:
    """Filter segmented blocks through configurable non-prose exclusion rules while preserving
    authentic original academic prose verbatim."""
    cfg = dict(DEFAULT_EXCLUSION_CONFIG)
    if exclusion_config:
        cfg.update(exclusion_config)

    excluded_counts: Counter[str] = Counter()
    segments: List[CleanProseSegment] = []
    total_seen = 0

    # Detect repeated boilerplate blocks across the document
    block_freq: Counter[str] = Counter()
    for sec in sections:
        for b in sec.blocks:
            norm = re.sub(r"\s+", " ", b.text.strip().lower())
            if 10 <= len(norm) <= 300:
                block_freq[norm] += 1

    for sec in sections:
        if not sec.is_eligible_body:
            excluded_counts[f"section:{sec.section_name}"] += len(sec.blocks)
            continue

        for b in sec.blocks:
            total_seen += 1
            raw = b.text.strip()
            if not raw:
                continue

            if cfg.get("exclude_headers_footers", True) and b.is_header_footer:
                excluded_counts["header_footer"] += 1
                continue
            if cfg.get("exclude_page_numbers", True) and b.is_page_number:
                excluded_counts["page_number"] += 1
                continue
            if cfg.get("exclude_watermarks", True) and b.is_watermark:
                excluded_counts["watermark"] += 1
                continue
            if cfg.get("exclude_footnotes", True) and b.is_footnote:
                excluded_counts["footnote"] += 1
                continue
            if cfg.get("exclude_tables", True) and (b.is_table or _is_tabular_text(raw)):
                excluded_counts["table"] += 1
                continue
            if cfg.get("exclude_toc", True) and TOC_LEADER_RE.search(raw):
                excluded_counts["toc_line"] += 1
                continue
            if cfg.get("exclude_captions", True) and (CAPTION_RE.match(raw) or SOURCE_LINE_RE.match(raw)):
                excluded_counts["caption"] += 1
                continue
            if cfg.get("exclude_abbreviations", True) and ABBREV_LINE_RE.match(raw):
                excluded_counts["abbreviation_list"] += 1
                continue
            if cfg.get("exclude_equations", True) and _is_equation_block(raw):
                excluded_counts["equation"] += 1
                continue
            if cfg.get("exclude_code", True) and _is_code_block(raw):
                excluded_counts["code"] += 1
                continue
            if cfg.get("exclude_questionnaires", True) and SURVEY_RE.search(raw):
                excluded_counts["questionnaire"] += 1
                continue
            if cfg.get("exclude_references", True) and _is_reference_cluster(raw):
                excluded_counts["reference_contamination"] += 1
                continue
            if cfg.get("exclude_navigation", True) and NAV_BOILERPLATE_RE.search(raw):
                excluded_counts["navigation_boilerplate"] += 1
                continue
            if cfg.get("exclude_block_quotes", True) and (b.is_block_quote or DIRECT_QUOTE_RE.match(raw)):
                excluded_counts["direct_quote"] += 1
                continue
            if cfg.get("exclude_corrupted_ocr", True) and _is_corrupted_ocr(raw):
                excluded_counts["corrupted_ocr"] += 1
                continue

            norm_key = re.sub(r"\s+", " ", raw.lower())
            if cfg.get("exclude_boilerplate", True) and block_freq.get(norm_key, 0) >= 3 and len(raw.split()) < 60:
                excluded_counts["repeated_boilerplate"] += 1
                continue

            clean_prose = _normalize_line_breaks_preserving_prose(raw)
            if len(clean_prose.split()) < 4:
                excluded_counts["fragment"] += 1
                continue

            pii_found, pii_types = detect_pii_in_text(clean_prose) if cfg.get("detect_pii", True) else (False, [])
            if pii_found and cfg.get("exclude_pii_blocks", False):
                excluded_counts["pii_excluded"] += 1
                continue

            segments.append(
                CleanProseSegment(
                    text=clean_prose,
                    section_name=sec.section_name,
                    chapter_name=sec.chapter_name,
                    page_num=b.page_num,
                    pii_detected=pii_found,
                    pii_types=pii_types,
                )
            )

    return ExclusionResult(
        segments=segments,
        excluded_counts=dict(excluded_counts),
        total_blocks_seen=total_seen,
        total_blocks_kept=len(segments),
    )
