from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.app.services.content_exclusion import apply_content_exclusion
from backend.app.services.document_parser import parse_academic_document
from backend.app.services.segmentation_engine import segment_academic_document

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Kenya DPA 2019 PII Scrubbing (Non-Destructive: Preserves Prose Punctuation & Casing!)
# ---------------------------------------------------------------------------

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# Kenyan phone numbers: +254 7xx xxx xxx, +254 1xx xxx xxx, 2547xxxxxxxx, 07xx xxx xxx, 01xx xxx xxx
KENYAN_PHONE_RE = re.compile(
    r"(?:\+?254[\s\-]?(?:7|1)\d{2}[\s\-]?\d{3}[\s\-]?\d{3}\b|\b0(?:7|1)\d{2}[\s\-]?\d{3}[\s\-]?\d{3}\b)"
)

# Kenyan university registration / admission numbers:
# e.g. P58/12345/2018, D61/72345/2014, SCT211-0012/2016, E55/CE/23415/2012, REG. NO. ...
KENYAN_REG_NO_RE = re.compile(
    r"(?:\b(?:reg(?:istration)?\.?\s*no\.?|adm(?:ission)?\.?\s*no\.?|student\s*(?:id|no\.?)|index\s*no\.?)\s*[:#\-]?\s*[A-Z0-9][A-Z0-9/\-]{4,24}\b"
    r"|\b[A-Z]{1,4}\d{2,4}(?:[/-][A-Z0-9]{2,8}){1,3}/\d{2,4}\b)",
    re.I,
)

# Signature / declaration blocks
SIGNATURE_LINE_RE = re.compile(
    r"(?im)^[ \t]*(?:candidate(?:'s)?\s+signature|student(?:'s)?\s+signature|supervisor(?:'s)?\s+signature"
    r"|signature|signed|sign)\s*[:\-]?\s*[_.…\-\s]{3,}(?:date\s*[:\-]?.*)?$"
)

SUPERVISOR_INLINE_RE = re.compile(
    r"(?im)^[ \t]*(?:university\s+)?supervisor(?:s)?\s*[:\-]\s*(?:prof\.?|dr\.?|mr\.?|mrs\.?|ms\.?|rev\.?)?\s*[A-Z][A-Za-z'.\-]+(?:\s+[A-Z][A-Za-z'.\-]+){1,4}\s*$"
)


def _build_name_patterns(names: Sequence[str]) -> List[re.Pattern[str]]:
    """Build exact word-boundary patterns for student & supervisor names (including 'Last, First' and 'First Last')."""
    patterns: List[re.Pattern[str]] = []
    seen: set[str] = set()
    for raw in names or []:
        cleaned = re.sub(r"\s+", " ", (raw or "").strip())
        if len(cleaned) < 4:
            continue
        variants = [cleaned]
        if "," in cleaned:
            parts = [p.strip() for p in cleaned.split(",", 1) if p.strip()]
            if len(parts) == 2:
                variants.append(f"{parts[1]} {parts[0]}")
                variants.append(f"{parts[0]} {parts[1]}")
        for v in variants:
            # Strip honorific prefixes when matching
            v_no_title = re.sub(r"^(?:prof\.?|dr\.?|mr\.?|mrs\.?|ms\.?|eng\.?|rev\.?)\s+", "", v, flags=re.I).strip()
            for cand in (v, v_no_title):
                if len(cand) < 5 or " " not in cand:
                    continue
                key = cand.lower()
                if key in seen:
                    continue
                seen.add(key)
                # Flexible whitespace between name tokens
                toks = [re.escape(t) for t in cand.split() if t]
                if len(toks) >= 2:
                    patterns.append(re.compile(r"\b" + r"\s+".join(toks) + r"\b", re.I))
    return patterns


def scrub_pii_dpa2019(
    text: str,
    *,
    author_names: Optional[Sequence[str]] = None,
    supervisor_names: Optional[Sequence[str]] = None,
) -> Tuple[str, Dict[str, int]]:
    """Scrub Kenya DPA 2019 personal identifiers from View A body text while keeping
    surrounding academic prose vocabulary, spelling, capitalization, and punctuation 100% intact."""
    out = text or ""
    counts: Dict[str, int] = {
        "author_name": 0,
        "supervisor_name": 0,
        "registration_number": 0,
        "email": 0,
        "kenyan_phone": 0,
        "signature_block": 0,
    }

    # 1. Dynamic student/author names
    for pat in _build_name_patterns(author_names or []):
        out, n = pat.subn("[REDACTED_AUTHOR]", out)
        counts["author_name"] += n

    # 2. Dynamic supervisor names + inline supervisor lines
    for pat in _build_name_patterns(supervisor_names or []):
        out, n = pat.subn("[REDACTED_SUPERVISOR]", out)
        counts["supervisor_name"] += n
    out, n_sup = SUPERVISOR_INLINE_RE.subn("[REDACTED_SUPERVISOR_LINE]", out)
    counts["supervisor_name"] += n_sup

    # 3. Registration / admission numbers
    out, n_reg = KENYAN_REG_NO_RE.subn("[REDACTED_REG_NO]", out)
    counts["registration_number"] += n_reg

    # 4. Email addresses
    out, n_em = EMAIL_RE.subn("[REDACTED_EMAIL]", out)
    counts["email"] += n_em

    # 5. Kenyan phone numbers
    out, n_ph = KENYAN_PHONE_RE.subn("[REDACTED_PHONE]", out)
    counts["kenyan_phone"] += n_ph

    # 6. Signature / declaration lines
    out, n_sig = SIGNATURE_LINE_RE.subn("", out)
    counts["signature_block"] += n_sig

    # Collapse only excess blank lines left behind by removed signature lines (preserve paragraph spacing)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out, counts


# ---------------------------------------------------------------------------
# 2. Non-Destructive View A Builder, Extraction Quality & Language Detection
# ---------------------------------------------------------------------------

WORD_RE = re.compile(r"\b[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*\b")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“'(\[])")

# Common high-frequency English academic & function words for fast dictionary sanity check
_ENGLISH_CORE_WORDS = {
    "the", "of", "and", "to", "in", "a", "is", "that", "for", "it", "as", "was", "with", "be", "by",
    "on", "not", "this", "are", "or", "from", "at", "which", "but", "have", "an", "they", "were",
    "their", "one", "all", "can", "has", "there", "been", "more", "when", "will", "would", "who",
    "into", "than", "also", "such", "may", "should", "could", "however", "therefore", "between",
    "through", "during", "within", "study", "research", "data", "results", "findings", "analysis",
    "table", "university", "kenya", "respondents", "sample", "population", "performance", "management",
    "factors", "effect", "impact", "model", "system", "education", "students", "health", "economic",
    "social", "public", "policy", "development", "financial", "significant", "relationship", "used",
    "based", "most", "other", "these", "those", "only", "well", "over", "under", "after", "before",
}


def compute_view_a_extraction_quality(text: str) -> float:
    """Compute extraction quality score in [0.0, 1.0] combining alphabetic ratio,
    printable cleanliness, non-garbled word structure, and English dictionary hit rate.
    Auto-catches zero-word scans and corrupted OCR text."""
    raw = (text or "").strip()
    if len(raw) < 100:
        return 0.0

    non_ws = re.sub(r"\s+", "", raw)
    if not non_ws:
        return 0.0

    alpha_chars = sum(1 for c in non_ws if c.isalpha())
    alpha_ratio = alpha_chars / len(non_ws)

    broken_chars = sum(1 for c in non_ws if c == "\ufffd" or ord(c) < 32)
    broken_ratio = broken_chars / len(non_ws)

    tokens = WORD_RE.findall(raw)
    if len(tokens) < 20:
        return 0.0

    # Valid alphabetic words (at least 1 letter, reasonable length 1..28, not gibberish consonant runs)
    clean_words = sum(
        1
        for t in tokens
        if any(ch.isalpha() for ch in t)
        and len(t) <= 28
        and not re.search(r"[bcdfghjklmnpqrstvwxyz]{7,}", t, re.I)
    )
    clean_word_ratio = clean_words / len(tokens)

    # English core word coverage (healthy English academic prose has >= 28%–45% core words)
    lower_toks = [t.lower() for t in tokens]
    core_hits = sum(1 for t in lower_toks if t in _ENGLISH_CORE_WORDS)
    core_ratio = min(1.0, (core_hits / len(lower_toks)) / 0.25)

    score = (
        0.35 * min(1.0, alpha_ratio / 0.80)
        + 0.35 * clean_word_ratio
        + 0.30 * core_ratio
        - (broken_ratio * 8.0)
    )
    return round(max(0.0, min(1.0, score)), 4)


def detect_english_strict(text: str) -> Tuple[str, float]:
    """Strict language detection using langdetect (seeded) -> langid -> core-word fallback."""
    sample = (text or "").strip()[:5000]
    if len(sample) < 60:
        return "unknown", 0.0
    try:
        from langdetect import DetectorFactory, detect_langs

        DetectorFactory.seed = 0
        langs = detect_langs(sample)
        if langs:
            top = langs[0]
            return str(top.lang).lower(), round(float(top.prob), 4)
    except Exception:
        pass
    try:
        import langid

        lang, score = langid.classify(sample)
        return str(lang).lower(), 0.90
    except Exception:
        pass

    toks = [t.lower() for t in WORD_RE.findall(sample)]
    if not toks:
        return "unknown", 0.0
    en_rate = sum(1 for t in toks if t in _ENGLISH_CORE_WORDS) / len(toks)
    return ("en", round(min(0.99, en_rate * 2.5), 4)) if en_rate >= 0.18 else ("other", 0.5)


# XML 1.0 illegal control characters (NULL bytes, form feeds, vertical tabs, C0 controls except \t \n \r)
_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")


def strip_xml_control_chars(text: str) -> str:
    """Remove non-printable XML-illegal control characters (e.g. NUL, form-feed from PDFs)
    without altering any visible prose, punctuation, capitalization, spelling, or line breaks."""
    return _XML_ILLEGAL_CTRL_RE.sub("", text or "")


def normalize_view_a_text_nondestructive(raw_body: str) -> str:
    """Apply ONLY non-destructive normalization for View A:
    - Unicode NFC normalization
    - Strip invisible PDF/XML-illegal control chars (NUL, form-feed, etc.)
    - Rejoin hyphenated line breaks across PDF lines (e.g. 'methodo-\nlogy' -> 'methodology')
    - Preserve exact vocabulary, spelling, grammar, capitalization, and punctuation!"""
    text = unicodedata.normalize("NFC", raw_body or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = strip_xml_control_chars(text)
    # Rejoin soft hyphenated line breaks where a lowercase letter continues on the next line
    text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
    # Remove soft hyphen control character U+00AD
    text = text.replace("\u00ad", "")
    # Normalize multiple spaces inside lines without touching paragraph breaks
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def compute_normalized_body_sha256(text: str) -> str:
    """Exact deduplication hash over whitespace-collapsed lowercase body text."""
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


@dataclass
class ViewAProcessingResult:
    raw_full_text: str
    first_pages_text: str
    view_a_text: str
    word_count: int
    sentence_count: int
    page_count: int
    ocr_used: bool
    extraction_quality: float
    language: str
    language_confidence: float
    pii_redaction_count: int
    pii_redaction_log: Dict[str, int]
    body_sha256: str
    sections_kept: List[str] = field(default_factory=list)


def process_pdf_to_view_a(
    file_path: Path,
    *,
    detected_format: str = "pdf",
    author_names: Optional[Sequence[str]] = None,
    supervisor_names: Optional[Sequence[str]] = None,
    enable_ocr: bool = False,
) -> ViewAProcessingResult:
    """Parse an academic PDF/DOCX cleanly, extract first 4 pages for provenance check,
    strip front matter / headers / footers / page numbers / references / appendices,
    apply non-destructive View A normalization, and scrub Kenya DPA 2019 PII."""
    parsed = parse_academic_document(file_path, detected_format=detected_format, enable_ocr=enable_ocr)

    # First 4 pages raw text (for internal title/declaration year & degree level verification)
    first_pages_blocks = [b.text for b in parsed.blocks if b.page_num <= 4 and b.text]
    first_pages_text = "\n".join(first_pages_blocks)
    raw_full_text = "\n\n".join(b.text for b in parsed.blocks if b.text)

    # Intelligent academic segmentation & content exclusion (strips cover/declaration/TOC/headers/refs/appendices)
    sections = segment_academic_document(parsed, include_abstract=False)
    excl = apply_content_exclusion(
        sections,
        exclusion_config={
            "exclude_front_matter": True,
            "exclude_abstract": True,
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
            "exclude_block_quotes": False,  # Keep body prose continuous in View A
            "exclude_corrupted_ocr": True,
            "exclude_boilerplate": True,
            "exclude_navigation": True,
            "detect_pii": False,  # We run dedicated DPA 2019 scrubber below
            "exclude_pii_blocks": False,
        },
    )

    body_joined = "\n\n".join(seg.text for seg in excl.segments if seg.text and seg.text.strip())
    sections_kept = sorted({seg.section_name for seg in excl.segments})

    # Non-destructive View A normalization (NFC + hyphen rejoin, preserves casing/spelling/punctuation!)
    view_a = normalize_view_a_text_nondestructive(body_joined)

    # Kenya DPA 2019 PII scrubbing
    view_a_clean, pii_log = scrub_pii_dpa2019(
        view_a,
        author_names=author_names,
        supervisor_names=supervisor_names,
    )
    pii_total = sum(pii_log.values())

    words = WORD_RE.findall(view_a_clean)
    wc = len(words)
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(view_a_clean) if len(s.strip()) >= 8]
    sc = len(sentences) if sentences else (1 if wc > 0 else 0)

    quality = compute_view_a_extraction_quality(view_a_clean)
    lang, lang_conf = detect_english_strict(view_a_clean)
    body_sha = compute_normalized_body_sha256(view_a_clean)

    return ViewAProcessingResult(
        raw_full_text=raw_full_text,
        first_pages_text=first_pages_text,
        view_a_text=view_a_clean,
        word_count=wc,
        sentence_count=sc,
        page_count=parsed.page_count,
        ocr_used=parsed.ocr_used,
        extraction_quality=quality,
        language=lang,
        language_confidence=lang_conf,
        pii_redaction_count=pii_total,
        pii_redaction_log=pii_log,
        body_sha256=body_sha,
        sections_kept=sections_kept,
    )


def save_immutable_view_files(
    corpus_root: Path,
    doc_id_code: str,
    *,
    raw_full_text: str,
    view_a_text: str,
) -> Tuple[Path, Path]:
    """Save immutable raw_text/ and views/view_a_surface/ files without ever modifying raw_pdfs/."""
    raw_dir = corpus_root / "raw_text"
    view_a_dir = corpus_root / "views" / "view_a_surface"
    raw_dir.mkdir(parents=True, exist_ok=True)
    view_a_dir.mkdir(parents=True, exist_ok=True)

    raw_path = raw_dir / f"{doc_id_code}.txt"
    view_a_path = view_a_dir / f"{doc_id_code}.txt"
    raw_path.write_text(raw_full_text or "", encoding="utf-8")
    view_a_path.write_text((view_a_text or "").strip() + "\n", encoding="utf-8")
    return raw_path, view_a_path


# ---------------------------------------------------------------------------
# 3. Two-Tier Deduplication: Exact SHA-256 + MinHash LSH (datasketch, 128 perm, 5-shingles, 0.80)
# ---------------------------------------------------------------------------

def build_five_word_shingles(text: str) -> List[bytes]:
    tokens = [t.lower() for t in WORD_RE.findall(text or "")]
    if len(tokens) < 5:
        return [" ".join(tokens).encode("utf-8")] if tokens else []
    return [" ".join(tokens[i : i + 5]).encode("utf-8") for i in range(len(tokens) - 4)]


class TwoTierDeduplicator:
    """Two-tier deduplication engine:
    - Tier 1: Exact SHA-256 on normalized body text.
    - Tier 2: MinHash LSH via datasketch (128 permutations, 5-word shingles, Jaccard threshold 0.80).
    Always retains the earliest verified version and returns cluster IDs for auditing.
    """

    def __init__(self, *, num_perm: int = 128, threshold: float = 0.80) -> None:
        self.num_perm = num_perm
        self.threshold = threshold
        self._exact_map: Dict[str, str] = {}  # sha256 -> canonical doc_key
        self._cluster_by_doc: Dict[str, str] = {}
        self._shingle_sets: Dict[str, set[bytes]] = {}
        self._use_datasketch = False
        self._lsh = None
        self._minhashes: Dict[str, Any] = {}
        try:
            from datasketch import MinHash, MinHashLSH

            self._MinHash = MinHash
            self._lsh = MinHashLSH(threshold=threshold, num_perm=num_perm)
            self._use_datasketch = True
        except ImportError:
            logger.warning("datasketch not installed; falling back to exact Jaccard over 5-word shingles.")

    def _make_minhash(self, shingles: List[bytes]):
        mh = self._MinHash(num_perm=self.num_perm)
        for sh in shingles:
            mh.update(sh)
        return mh

    def screen_document(
        self,
        doc_key: str,
        body_text: str,
        *,
        body_sha256: Optional[str] = None,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Screen a document against all previously admitted documents.
        Returns (duplicate_type, matched_canonical_key, cluster_id) where:
          - (None, None, None) if unique (admitted and indexed!)
          - ('EXACT_DUPLICATE', canonical_key, cluster_id) if exact SHA-256 match
          - ('NEAR_DUPLICATE', canonical_key, cluster_id) if MinHash LSH Jaccard >= threshold
        """
        sha = body_sha256 or compute_normalized_body_sha256(body_text)

        # Tier 1: Exact SHA-256 match
        if sha in self._exact_map:
            canon = self._exact_map[sha]
            cid = self._cluster_by_doc.setdefault(canon, f"EXDUP_{sha[:10].upper()}")
            self._cluster_by_doc[doc_key] = cid
            return "EXACT_DUPLICATE", canon, cid

        # Tier 2: MinHash LSH (128 perms, 5-word shingles, Jaccard >= 0.80)
        shingles = build_five_word_shingles(body_text)
        sh_set = set(shingles)

        matched_canon: Optional[str] = None
        if self._use_datasketch and self._lsh is not None and shingles:
            mh = self._make_minhash(shingles)
            candidates = self._lsh.query(mh)
            for cand_key in candidates:
                # Verify true Jaccard similarity >= threshold to eliminate LSH false collisions
                cand_set = self._shingle_sets.get(cand_key, set())
                if cand_set and sh_set:
                    jacc = len(sh_set & cand_set) / len(sh_set | cand_set)
                    if jacc >= self.threshold:
                        matched_canon = cand_key
                        break
            if matched_canon is None:
                try:
                    self._lsh.insert(doc_key, mh)
                except ValueError:
                    pass
                self._minhashes[doc_key] = mh
        else:
            # Pure-Python exact Jaccard fallback if datasketch unavailable
            for cand_key, cand_set in self._shingle_sets.items():
                if cand_set and sh_set:
                    jacc = len(sh_set & cand_set) / len(sh_set | cand_set)
                    if jacc >= self.threshold:
                        matched_canon = cand_key
                        break

        if matched_canon is not None:
            cid = self._cluster_by_doc.setdefault(
                matched_canon,
                f"NDUP_{hashlib.sha256(matched_canon.encode('utf-8')).hexdigest()[:10].upper()}",
            )
            self._cluster_by_doc[doc_key] = cid
            return "NEAR_DUPLICATE", matched_canon, cid

        # Unique -> register in both tiers
        self._exact_map[sha] = doc_key
        self._shingle_sets[doc_key] = sh_set
        return None, None, None
