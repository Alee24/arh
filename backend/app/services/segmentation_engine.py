from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from backend.app.services.document_parser import ParsedBlock, ParsedDocument

# Normalized section catalog covering front matter, eligible academic body, and back matter
FRONT_MATTER_SECTIONS = {
    "title_page",
    "copyright",
    "declaration",
    "dedication",
    "acknowledgments",
    "abstract",
    "toc",
    "list_of_figures",
    "list_of_tables",
    "list_of_abbreviations",
    "front_matter",
}

ELIGIBLE_BODY_SECTIONS = {
    "introduction",
    "background",
    "literature_review",
    "theoretical_framework",
    "methodology",
    "results",
    "discussion",
    "conclusions",
    "recommendations",
    "body_chapter",
}

BACK_MATTER_SECTIONS = {
    "references",
    "bibliography",
    "appendix",
}

# Prefix patterns for numbered headings: "CHAPTER 1:", "CHAPTER ONE", "1.0", "2.1.3", "II.", "Section 3"
HEADING_NUM_PREFIX = (
    r"^(?:chapter\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|[ivx]+)\s*[:.\-–—]?\s*"
    r"|section\s+\d+(?:\.\d+)*\s*[:.\-–—]?\s*"
    r"|\d+(?:\.\d+){0,3}\.?\s+"
    r"|[ivx]{1,4}\.\s+)?"
)

# (section_name, category, compiled_pattern, base_priority)
SECTION_PATTERNS: List[Tuple[str, str, re.Pattern[str], float]] = [
    # Front matter
    ("copyright", "front_matter", re.compile(r"^\s*(?:copyright\s+(?:statement|notice|page)?|©\s*\d{4}|all\s+rights\s+reserved)\b", re.I), 0.90),
    ("declaration", "front_matter", re.compile(r"^\s*(?:author'?s?\s+)?(?:declaration|plagiarism\s+declaration|statement\s+of\s+(?:originality|authorship)|certification|approval\s+page|supervisors?'?\s+approval)\b", re.I), 0.92),
    ("dedication", "front_matter", re.compile(r"^\s*dedication\s*$", re.I), 0.92),
    ("acknowledgments", "front_matter", re.compile(r"^\s*acknowledg(?:e)?ments?\s*$", re.I), 0.94),
    ("abstract", "front_matter", re.compile(r"^\s*(?:abstract|executive\s+summary|resum[eé]|ikhtisar|muhtasari)\s*$", re.I), 0.94),
    ("toc", "front_matter", re.compile(r"^\s*(?:table\s+of\s+contents|contents)\s*$", re.I), 0.95),
    ("list_of_figures", "front_matter", re.compile(r"^\s*list\s+of\s+(?:figures|illustrations|plates|maps)\s*$", re.I), 0.94),
    ("list_of_tables", "front_matter", re.compile(r"^\s*list\s+of\s+tables\s*$", re.I), 0.94),
    ("list_of_abbreviations", "front_matter", re.compile(r"^\s*(?:list\s+of\s+(?:abbreviations|acronyms|symbols|nomenclature)|abbreviations\s+and\s+acronyms|acronyms\s+and\s+abbreviations|operational\s+definition\s+of\s+terms)\s*$", re.I), 0.93),

    # Eligible academic body sections (supporting international university conventions)
    ("background", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:background\s+(?:of|to)\s+the\s+study|study\s+background|historical\s+background|problem\s+statement|statement\s+of\s+the\s+problem)\s*$", re.I), 0.88),
    ("introduction", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:general\s+)?introduction(?:\s+and\s+background)?\s*$", re.I), 0.92),
    ("theoretical_framework", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:theoretical\s+(?:and\s+conceptual\s+)?framework|conceptual\s+framework|theoretical\s+underpinnings?|theoretical\s+perspective)\s*$", re.I), 0.93),
    ("literature_review", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:literature\s+review|review\s+of\s+(?:related\s+)?literature|related\s+work|theoretical\s+and\s+empirical\s+review|prior\s+research)\s*$", re.I), 0.94),
    ("methodology", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:research\s+)?(?:methodology|methods|materials\s+and\s+methods|methods\s+and\s+materials|experimental\s+(?:design|methods|setup)|research\s+design(?:\s+and\s+methodology)?|study\s+design|data\s+and\s+methods)\s*$", re.I), 0.94),
    ("results", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:results|findings|research\s+findings|data\s+analysis(?:\s*,?\s*presentation)?(?:\s+and\s+interpretation)?|empirical\s+results|experimental\s+results|results\s+and\s+analysis)\s*$", re.I), 0.92),
    ("discussion", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:discussion|results\s+and\s+discussion|findings\s+and\s+discussion|discussion\s+of\s+(?:results|findings)|analysis\s+and\s+discussion)\s*$", re.I), 0.92),
    ("recommendations", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:recommendations|policy\s+recommendations|implications\s+and\s+recommendations|future\s+work)\s*$", re.I), 0.88),
    ("conclusions", "eligible_body", re.compile(HEADING_NUM_PREFIX + r"(?:conclusions?|summary\s*,?\s*conclusions?(?:\s+and\s+recommendations)?|concluding\s+remarks|conclusion\s+and\s+future\s+work|general\s+conclusions?)\s*$", re.I), 0.93),

    # Back matter
    ("references", "back_matter", re.compile(HEADING_NUM_PREFIX + r"(?:references|reference\s+list|works\s+cited|literature\s+cited)\s*$", re.I), 0.96),
    ("bibliography", "back_matter", re.compile(HEADING_NUM_PREFIX + r"(?:bibliography|selected\s+bibliography)\s*$", re.I), 0.95),
    ("appendix", "back_matter", re.compile(r"^\s*(?:appendices|appendix(?:\s+[a-z0-9]+)?(?:\s*[:.\-–—].*)?|annex(?:es|ure)?(?:\s+[a-z0-9]+)?)\s*$", re.I), 0.93),
]

CHAPTER_ONLY_RE = re.compile(
    r"^\s*chapter\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|[ivx]+)\b(.*)$",
    re.IGNORECASE,
)

TITLE_PAGE_CUES_RE = re.compile(
    r"(?:a\s+(?:thesis|dissertation|research\s+project|project\s+report)\s+submitted\s+in\s+partial\s+fulfil+ment"
    r"|in\s+partial\s+fulfil+ment\s+of\s+the\s+requirements\s+for\s+the\s+(?:award\s+of\s+the\s+)?degree"
    r"|faculty\s+of\s+|school\s+of\s+|department\s+of\s+|university\s+of\s+)",
    re.IGNORECASE,
)

TOC_LINE_RE = re.compile(r"\.{4,}\s*(?:\d+|[ivxlcdm]+)\s*$", re.IGNORECASE)


@dataclass
class DetectedSection:
    section_name: str
    section_category: str  # front_matter, eligible_body, back_matter
    chapter_name: Optional[str]
    heading_text: Optional[str]
    start_page: int
    end_page: int
    start_block_idx: int
    end_block_idx: int
    blocks: List[ParsedBlock] = field(default_factory=list)
    word_count: int = 0
    confidence_score: float = 0.5
    is_eligible_body: bool = True
    exclusion_reason: Optional[str] = None
    detection_signals: Dict[str, Any] = field(default_factory=dict)


def _classify_heading_candidate(
    block: ParsedBlock,
    *,
    median_font_size: float,
    rel_pos: float,
    next_block: Optional[ParsedBlock] = None,
) -> Optional[Tuple[str, str, str, Optional[str], float, Dict[str, Any]]]:
    """Check if a block represents a section or chapter heading.
    Returns (section_name, category, heading_text, chapter_name, confidence, signals) or None.
    """
    raw = block.text.strip()
    if not raw or block.is_table or block.is_header_footer or block.is_footnote or block.is_watermark:
        return None

    # Ignore TOC entries (lines with dot leaders ending in a page number)
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return None
    if any(TOC_LINE_RE.search(ln) for ln in lines):
        return None

    # Combine 1–2 short lines if chapter heading spans two lines (e.g. "CHAPTER TWO\nLITERATURE REVIEW")
    first_line = lines[0]
    candidate_line = first_line
    chapter_label: Optional[str] = None

    if len(lines) == 2 and CHAPTER_ONLY_RE.match(lines[0]) and len(lines[1]) <= 90:
        chapter_label = f"{lines[0]}: {lines[1]}"
        candidate_line = lines[1]
    elif len(lines) > 3:
        # Multi-line paragraph: only treat first line as heading if it is clearly short and prominent
        if len(first_line) > 85 or len(raw.split()) > 35:
            return None

    if len(candidate_line) > 130 or len(candidate_line.split()) > 16:
        return None
    # Headings rarely end with sentence-ending period (except numbered abbreviations)
    if candidate_line.endswith(".") and not re.match(r"^\s*\d+\.\s*$", candidate_line) and len(candidate_line.split()) > 5:
        return None

    font_ratio = (block.font_size / median_font_size) if median_font_size > 0 else 1.0
    style_low = (block.style_name or "").lower()
    is_style_heading = "heading" in style_low or style_low == "title"
    is_upper = candidate_line.isupper() and any(c.isalpha() for c in candidate_line)
    is_top_of_page = block.page_height > 0 and block.bbox[1] <= block.page_height * 0.28 and block.bbox[1] > 0

    topo_bonus = 0.0
    if is_style_heading:
        topo_bonus += 0.12
    if font_ratio >= 1.15:
        topo_bonus += 0.10
    elif font_ratio >= 1.05:
        topo_bonus += 0.05
    if block.is_bold:
        topo_bonus += 0.06
    if is_upper:
        topo_bonus += 0.04
    if is_top_of_page:
        topo_bonus += 0.04

    signals = {
        "font_ratio": round(font_ratio, 3),
        "is_bold": block.is_bold,
        "is_upper": is_upper,
        "style_heading": is_style_heading,
        "top_of_page": is_top_of_page,
        "relative_position": round(rel_pos, 3),
    }

    # Check explicit academic section patterns
    for sec_name, category, pat, base_conf in SECTION_PATTERNS:
        if pat.match(candidate_line):
            # Position plausibility check (soft prior — never hard-coded page numbers)
            pos_adj = 0.0
            if category == "front_matter":
                if rel_pos <= 0.35:
                    pos_adj += 0.05
                elif rel_pos > 0.65 and sec_name != "abstract":
                    pos_adj -= 0.25
            elif category == "back_matter":
                if rel_pos >= 0.45:
                    pos_adj += 0.05
                elif rel_pos < 0.20:
                    # Could be TOC listing "References" — require typographic prominence
                    if topo_bonus < 0.06:
                        continue
                    pos_adj -= 0.20
            elif category == "eligible_body":
                if 0.05 <= rel_pos <= 0.95:
                    pos_adj += 0.04

            # Avoid false positives on normal body sentences mentioning a single word like "Discussion"
            if len(lines) > 1 and topo_bonus < 0.04 and not chapter_label:
                continue

            conf = max(0.35, min(0.99, round(base_conf * 0.85 + topo_bonus + pos_adj, 3)))
            heading_display = chapter_label or candidate_line
            return sec_name, category, heading_display, chapter_label or heading_display, conf, signals

    # Standalone "CHAPTER ONE" / "CHAPTER 2" followed by title in next block
    m_chap = CHAPTER_ONLY_RE.match(candidate_line)
    if m_chap:
        rest = (m_chap.group(1) or "").strip(" :-–—")
        combined_title = rest
        if not combined_title and next_block and len(next_block.text.strip()) <= 90:
            combined_title = next_block.text.strip()
        for sec_name, category, pat, base_conf in SECTION_PATTERNS:
            if combined_title and pat.match(combined_title):
                conf = max(0.45, min(0.99, round(base_conf * 0.85 + topo_bonus + 0.06, 3)))
                full_chap = f"{candidate_line}: {combined_title}" if combined_title else candidate_line
                return sec_name, category, full_chap, full_chap, conf, signals
        conf = max(0.55, min(0.95, round(0.75 + topo_bonus, 3)))
        full_chap = f"{candidate_line}: {combined_title}" if combined_title else candidate_line
        return "body_chapter", "eligible_body", full_chap, full_chap, conf, signals

    # Generic prominent numbered heading (e.g., "3.2 Data Collection Procedures") inside body
    if re.match(r"^\s*\d+(?:\.\d+){0,2}\s+[A-Z][A-Za-z0-9\s,&\-/:]{3,80}$", candidate_line):
        if topo_bonus >= 0.06 and rel_pos > 0.05:
            conf = max(0.45, min(0.90, round(0.65 + topo_bonus, 3)))
            return "body_chapter", "eligible_body", candidate_line, candidate_line, conf, signals

    return None


def segment_academic_document(
    parsed: ParsedDocument,
    *,
    include_abstract: bool = False,
    eligible_sections: Optional[List[str]] = None,
    excluded_sections: Optional[List[str]] = None,
) -> List[DetectedSection]:
    """Segment a parsed academic document into structural sections with confidence scores."""
    blocks = parsed.blocks
    if not blocks:
        return []

    total_blocks = len(blocks)
    allowed_set = {s.lower().strip() for s in eligible_sections} if eligible_sections else None
    excluded_set = {s.lower().strip() for s in excluded_sections} if excluded_sections else set()

    boundaries: List[Tuple[int, str, str, Optional[str], Optional[str], float, Dict[str, Any]]] = []
    for idx, blk in enumerate(blocks):
        rel_pos = idx / max(total_blocks - 1, 1)
        nxt = blocks[idx + 1] if idx + 1 < total_blocks else None
        hit = _classify_heading_candidate(
            blk,
            median_font_size=parsed.median_font_size,
            rel_pos=rel_pos,
            next_block=nxt,
        )
        if hit:
            sec_name, category, heading_txt, chapter_name, conf, signals = hit
            boundaries.append((idx, sec_name, category, heading_txt, chapter_name, conf, signals))

    # Build sections from detected boundaries
    sections: List[DetectedSection] = []
    current_chapter: Optional[str] = None

    if not boundaries:
        # No explicit headings detected — classify front title block if present, else clean body
        first_chunk = " ".join(b.text for b in blocks[: min(4, total_blocks)])
        start_body_idx = 0
        if TITLE_PAGE_CUES_RE.search(first_chunk) and parsed.page_count > 1:
            first_page_blocks = [i for i, b in enumerate(blocks) if b.page_num == 1]
            if first_page_blocks and first_page_blocks[-1] + 1 < total_blocks:
                end_tp = first_page_blocks[-1]
                tp_blocks = blocks[: end_tp + 1]
                sections.append(
                    DetectedSection(
                        section_name="title_page",
                        section_category="front_matter",
                        chapter_name=None,
                        heading_text="Title Page (inferred)",
                        start_page=tp_blocks[0].page_num,
                        end_page=tp_blocks[-1].page_num,
                        start_block_idx=0,
                        end_block_idx=end_tp,
                        blocks=tp_blocks,
                        word_count=sum(len(b.text.split()) for b in tp_blocks),
                        confidence_score=0.72,
                        is_eligible_body=False,
                        exclusion_reason="front_matter:title_page",
                        detection_signals={"inferred_from": "title_page_cues"},
                    )
                )
                start_body_idx = end_tp + 1

        body_blocks = blocks[start_body_idx:]
        sections.append(
            DetectedSection(
                section_name="body_chapter",
                section_category="eligible_body",
                chapter_name="Main Text",
                heading_text="Main Academic Body (unheaded)",
                start_page=body_blocks[0].page_num,
                end_page=body_blocks[-1].page_num,
                start_block_idx=start_body_idx,
                end_block_idx=total_blocks - 1,
                blocks=body_blocks,
                word_count=sum(len(b.text.split()) for b in body_blocks),
                confidence_score=0.60,
                is_eligible_body=True,
                detection_signals={"fallback": "no_explicit_headings"},
            )
        )
    else:
        # Handle preamble blocks before first detected heading
        first_idx = boundaries[0][0]
        if first_idx > 0:
            pre_blocks = blocks[:first_idx]
            pre_text = " ".join(b.text for b in pre_blocks[:8])
            is_title = bool(TITLE_PAGE_CUES_RE.search(pre_text)) or len(pre_text.split()) < 220
            pre_name = "title_page" if is_title else "front_matter"
            sections.append(
                DetectedSection(
                    section_name=pre_name,
                    section_category="front_matter",
                    chapter_name=None,
                    heading_text="Title Page / Front Matter",
                    start_page=pre_blocks[0].page_num,
                    end_page=pre_blocks[-1].page_num,
                    start_block_idx=0,
                    end_block_idx=first_idx - 1,
                    blocks=pre_blocks,
                    word_count=sum(len(b.text.split()) for b in pre_blocks),
                    confidence_score=0.80 if is_title else 0.65,
                    is_eligible_body=False,
                    exclusion_reason=f"front_matter:{pre_name}",
                    detection_signals={"position": "before_first_heading"},
                )
            )

        for b_i, (start_idx, sec_name, category, heading_txt, chapter_name, conf, signals) in enumerate(boundaries):
            end_idx = (boundaries[b_i + 1][0] - 1) if b_i + 1 < len(boundaries) else (total_blocks - 1)
            # Exclude heading block itself from prose body blocks if there are content blocks after it
            sec_blocks = blocks[start_idx + 1 : end_idx + 1] if start_idx < end_idx else []
            all_sec_blocks = blocks[start_idx : end_idx + 1]

            if chapter_name and (CHAPTER_ONLY_RE.match(chapter_name) or category == "eligible_body"):
                current_chapter = chapter_name

            # Once we enter References / Bibliography / Appendix near the end, prevent minor subheadings from re-entering body
            if sections and sections[-1].section_category == "back_matter" and category == "eligible_body":
                rel_pos = start_idx / max(total_blocks - 1, 1)
                if rel_pos >= 0.70 and sec_name == "body_chapter":
                    category = "back_matter"
                    sec_name = sections[-1].section_name

            is_elig = category == "eligible_body"
            excl_reason: Optional[str] = None
            if sec_name == "abstract" and include_abstract:
                is_elig = True
            elif not is_elig:
                excl_reason = f"{category}:{sec_name}"

            if sec_name in excluded_set:
                is_elig = False
                excl_reason = f"excluded_by_config:{sec_name}"
            elif allowed_set and is_elig and sec_name not in allowed_set:
                is_elig = False
                excl_reason = f"not_in_selected_sections:{sec_name}"

            sections.append(
                DetectedSection(
                    section_name=sec_name,
                    section_category=category,
                    chapter_name=current_chapter if category == "eligible_body" else None,
                    heading_text=heading_txt,
                    start_page=all_sec_blocks[0].page_num,
                    end_page=all_sec_blocks[-1].page_num,
                    start_block_idx=start_idx,
                    end_block_idx=end_idx,
                    blocks=sec_blocks,
                    word_count=sum(len(b.text.split()) for b in sec_blocks),
                    confidence_score=conf,
                    is_eligible_body=is_elig,
                    exclusion_reason=excl_reason,
                    detection_signals=signals,
                )
            )

    return sections
