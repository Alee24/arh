from __future__ import annotations

import logging
import re
import shutil
import statistics
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

STANDALONE_PAGE_NUM_RE = re.compile(
    r"^\s*(?:[-–—]?\s*(?:\d{1,4}|[ivxlcdm]{1,7})\s*[-–—]?|page\s+\d+(?:\s+of\s+\d+)?|\d+\s*/\s*\d+)\s*$",
    re.IGNORECASE,
)


@dataclass
class ParsedBlock:
    page_num: int
    text: str
    font_size: float = 11.0
    is_bold: bool = False
    is_italic: bool = False
    bbox: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    page_width: float = 612.0
    page_height: float = 792.0
    style_name: str = ""
    indent_left: float = 0.0
    is_table: bool = False
    is_header_footer: bool = False
    is_page_number: bool = False
    is_footnote: bool = False
    is_watermark: bool = False
    is_block_quote: bool = False


@dataclass
class ParsedDocument:
    source_path: str
    detected_format: str
    page_count: int
    median_font_size: float
    blocks: List[ParsedBlock] = field(default_factory=list)
    ocr_used: bool = False
    ocr_confidence: Optional[float] = None
    parser_warnings: List[str] = field(default_factory=list)
    excluded_table_count: int = 0

    @property
    def raw_text(self) -> str:
        return "\n\n".join(b.text for b in self.blocks if b.text.strip())


def _normalize_header_key(text: str) -> str:
    cleaned = re.sub(r"\d+", "#", text.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:120]


def _bbox_overlaps(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float], threshold: float = 0.4) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return False
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max((ax1 - ax0) * (ay1 - ay0), 1.0)
    return (inter / area_a) >= threshold


def _ocr_pdf_page_with_tesseract(page: Any) -> Tuple[str, Optional[float]]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "", None
    try:
        pix = page.get_pixmap(dpi=220)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        words: List[str] = []
        confs: List[float] = []
        for txt, conf in zip(data.get("text", []), data.get("conf", [])):
            t = (txt or "").strip()
            if not t:
                continue
            words.append(t)
            try:
                c = float(conf)
                if c >= 0:
                    confs.append(c / 100.0)
            except (TypeError, ValueError):
                pass
        mean_conf = round(sum(confs) / len(confs), 4) if confs else None
        return " ".join(words), mean_conf
    except Exception as exc:
        logger.warning("Tesseract OCR failed on page: %s", exc)
        return "", None


def _run_ocrmypdf(source_pdf: Path) -> Optional[Path]:
    """Run ocrmypdf CLI if available to create a searchable temporary PDF."""
    if not shutil.which("ocrmypdf"):
        return None
    tmp = tempfile.NamedTemporaryFile(prefix="arh_ocr_", suffix=".pdf", delete=False)
    tmp.close()
    out_path = Path(tmp.name)
    try:
        proc = subprocess.run(
            ["ocrmypdf", "--skip-text", "--fast-web-view", "0", str(source_pdf), str(out_path)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0:
            return out_path
    except Exception as exc:
        logger.debug("ocrmypdf invocation failed: %s", exc)
    out_path.unlink(missing_ok=True)
    return None


def parse_pdf_document(path: Path, *, enable_ocr: bool = False) -> ParsedDocument:
    """Parse a PDF using PyMuPDF preserving typography, bounding boxes, tables, headers/footers,
    page numbers, watermarks, and footnotes."""
    import pymupdf
    from backend.app.services.file_validator import PYMUPDF_LOCK

    warnings: List[str] = []
    ocr_used = False
    ocr_confidences: List[float] = []
    blocks: List[ParsedBlock] = []
    all_font_sizes: List[float] = []
    excluded_tables = 0
    ocr_temp_pdf: Optional[Path] = None

    working_path = path
    lock_held = False
    try:
        needs_ocr = False
        with PYMUPDF_LOCK:
            with pymupdf.open(str(working_path)) as doc:
                page_count = doc.page_count
                if enable_ocr and page_count > 0:
                    sample_text_len = sum(len(doc[i].get_text("text").strip()) for i in range(min(page_count, 5)))
                    needs_ocr = sample_text_len < 120
        if needs_ocr:
            ocr_temp_pdf = _run_ocrmypdf(path)
            if ocr_temp_pdf:
                working_path = ocr_temp_pdf
                ocr_used = True

        PYMUPDF_LOCK.acquire()
        lock_held = True
        with pymupdf.open(str(working_path)) as doc:
            page_count = doc.page_count
            for page_idx in range(page_count):
                page = doc[page_idx]
                page_num = page_idx + 1
                rect = page.rect
                pw, ph = float(rect.width or 612.0), float(rect.height or 792.0)

                # Detect tables via PyMuPDF native find_tables when available
                table_bboxes: List[Tuple[float, float, float, float]] = []
                try:
                    if hasattr(page, "find_tables"):
                        tabs = page.find_tables()
                        for tab in getattr(tabs, "tables", []) or []:
                            tb = getattr(tab, "bbox", None)
                            if tb and len(tb) == 4:
                                table_bboxes.append(tuple(float(v) for v in tb))  # type: ignore[arg-type]
                                excluded_tables += 1
                except Exception:
                    pass

                raw_dict = page.get_text("dict")
                page_blocks_added = 0
                for blk in raw_dict.get("blocks", []):
                    if blk.get("type", 0) != 0:
                        continue
                    bbox = tuple(float(v) for v in blk.get("bbox", (0, 0, 0, 0)))
                    lines_text: List[str] = []
                    span_sizes: List[float] = []
                    bold_chars = 0
                    italic_chars = 0
                    total_chars = 0
                    is_rotated = False

                    for line in blk.get("lines", []):
                        direction = line.get("dir", (1.0, 0.0))
                        if isinstance(direction, (list, tuple)) and len(direction) == 2:
                            if abs(float(direction[1])) > 0.25:
                                is_rotated = True
                        line_parts: List[str] = []
                        for span in line.get("spans", []):
                            stxt = span.get("text", "")
                            if not stxt:
                                continue
                            line_parts.append(stxt)
                            sz = float(span.get("size", 11.0) or 11.0)
                            flags = int(span.get("flags", 0) or 0)
                            font_name = str(span.get("font", "") or "").lower()
                            nch = len(stxt.strip())
                            if nch > 0:
                                span_sizes.append(sz)
                                total_chars += nch
                                if (flags & 16) or "bold" in font_name or "black" in font_name:
                                    bold_chars += nch
                                if (flags & 2) or "italic" in font_name or "oblique" in font_name:
                                    italic_chars += nch
                        joined_line = "".join(line_parts).rstrip()
                        if joined_line.strip():
                            lines_text.append(joined_line)

                    text = "\n".join(lines_text).strip()
                    if not text:
                        continue

                    avg_size = statistics.median(span_sizes) if span_sizes else 11.0
                    if total_chars >= 20:
                        all_font_sizes.append(avg_size)

                    in_table = any(_bbox_overlaps(bbox, tb, 0.35) for tb in table_bboxes)
                    is_watermark = bool(
                        is_rotated
                        or (avg_size >= 36.0 and len(text.split()) <= 6 and page_num > 1)
                    )
                    is_page_num = bool(
                        STANDALONE_PAGE_NUM_RE.match(text)
                        and (bbox[1] < ph * 0.12 or bbox[3] > ph * 0.88)
                    )

                    blocks.append(
                        ParsedBlock(
                            page_num=page_num,
                            text=text,
                            font_size=round(avg_size, 2),
                            is_bold=(bold_chars / max(total_chars, 1)) >= 0.6,
                            is_italic=(italic_chars / max(total_chars, 1)) >= 0.6,
                            bbox=bbox,  # type: ignore[arg-type]
                            page_width=pw,
                            page_height=ph,
                            indent_left=round(bbox[0], 2),
                            is_table=in_table,
                            is_page_number=is_page_num,
                            is_watermark=is_watermark,
                        )
                    )
                    page_blocks_added += 1

                # Per-page OCR fallback if page had no extractable text
                if enable_ocr and page_blocks_added == 0:
                    ocr_txt, ocr_conf = _ocr_pdf_page_with_tesseract(page)
                    if ocr_txt.strip():
                        ocr_used = True
                        if ocr_conf is not None:
                            ocr_confidences.append(ocr_conf)
                        blocks.append(
                            ParsedBlock(
                                page_num=page_num,
                                text=ocr_txt.strip(),
                                font_size=11.0,
                                page_width=pw,
                                page_height=ph,
                            )
                        )
    finally:
        if lock_held:
            PYMUPDF_LOCK.release()
        if ocr_temp_pdf:
            ocr_temp_pdf.unlink(missing_ok=True)

    median_size = round(statistics.median(all_font_sizes), 2) if all_font_sizes else 11.0
    _tag_pdf_layout_artifacts(blocks, page_count=page_count, median_font_size=median_size)

    mean_ocr_conf = round(sum(ocr_confidences) / len(ocr_confidences), 4) if ocr_confidences else (0.85 if ocr_used else None)
    return ParsedDocument(
        source_path=str(path),
        detected_format="pdf",
        page_count=page_count,
        median_font_size=median_size,
        blocks=blocks,
        ocr_used=ocr_used,
        ocr_confidence=mean_ocr_conf,
        parser_warnings=warnings,
        excluded_table_count=excluded_tables,
    )


def _tag_pdf_layout_artifacts(blocks: List[ParsedBlock], *, page_count: int, median_font_size: float) -> None:
    """Identify repeating headers/footers, footnotes, watermarks, and indented block quotes."""
    if not blocks:
        return

    # 1. Repeating headers & footers across pages
    edge_counter: Counter[str] = Counter()
    edge_pages: Dict[str, set[int]] = {}
    for b in blocks:
        if b.page_height <= 0:
            continue
        in_top = b.bbox[1] <= b.page_height * 0.11
        in_bottom = b.bbox[3] >= b.page_height * 0.89
        if (in_top or in_bottom) and len(b.text) <= 180:
            key = _normalize_header_key(b.text)
            if key:
                edge_counter[key] += 1
                edge_pages.setdefault(key, set()).add(b.page_num)

    min_repeat = max(3, int(page_count * 0.25)) if page_count >= 4 else 3
    repeating_edges = {k for k, pages in edge_pages.items() if len(pages) >= min_repeat}

    # 2. Estimate typical body left margin
    body_lefts = [
        b.indent_left
        for b in blocks
        if not b.is_table and not b.is_page_number and len(b.text.split()) >= 20 and b.indent_left > 0
    ]
    typical_left = statistics.median(body_lefts) if body_lefts else 72.0

    for b in blocks:
        key = _normalize_header_key(b.text)
        in_top = b.page_height > 0 and b.bbox[1] <= b.page_height * 0.11
        in_bottom = b.page_height > 0 and b.bbox[3] >= b.page_height * 0.89
        if (in_top or in_bottom) and key in repeating_edges:
            b.is_header_footer = True
        if b.is_page_number:
            b.is_header_footer = True

        # Footnote heuristic: lower 20% of page, noticeably smaller font, starts with superscript/number
        if (
            b.page_height > 0
            and b.bbox[1] >= b.page_height * 0.78
            and b.font_size <= median_font_size * 0.86
            and re.match(r"^\s*(?:\d{1,3}|[*†‡])[\.\)\s]+", b.text)
        ):
            b.is_footnote = True

        # Indented block quotation heuristic
        if (
            not b.is_table
            and not b.is_header_footer
            and b.indent_left >= typical_left + 28.0
            and len(b.text.split()) >= 25
            and (b.is_italic or b.text.lstrip().startswith(('"', "“", "'", "‘")))
        ):
            b.is_block_quote = True


def parse_docx_document(path: Path) -> ParsedDocument:
    """Parse a Word (.docx) document via python-docx preserving heading styles,
    excluding tables, and approximating page boundaries (~350 words per page)."""
    import docx

    doc = docx.Document(str(path))
    blocks: List[ParsedBlock] = []
    excluded_tables = len(doc.tables)

    word_accum = 0
    for para in doc.paragraphs:
        txt = (para.text or "").strip()
        if not txt:
            continue
        style_name = (para.style.name if para.style else "") or ""
        style_low = style_name.lower()

        is_heading = "heading" in style_low or style_low in {"title", "subtitle"}
        is_bold = is_heading or (
            bool(para.runs) and all((r.bold or not r.text.strip()) for r in para.runs)
        )
        is_italic = bool(para.runs) and all((r.italic or not r.text.strip()) for r in para.runs)
        font_size = 11.0
        if "heading 1" in style_low or style_low == "title":
            font_size = 16.0
        elif "heading 2" in style_low:
            font_size = 14.0
        elif "heading 3" in style_low:
            font_size = 12.5
        else:
            run_sizes = [float(r.font.size.pt) for r in para.runs if r.font and r.font.size]
            if run_sizes:
                font_size = round(statistics.median(run_sizes), 2)

        indent_left = 0.0
        if para.paragraph_format and para.paragraph_format.left_indent:
            try:
                indent_left = float(para.paragraph_format.left_indent.pt)
            except Exception:
                indent_left = 0.0

        est_page = (word_accum // 350) + 1
        word_accum += len(txt.split())

        blocks.append(
            ParsedBlock(
                page_num=est_page,
                text=txt,
                font_size=font_size,
                is_bold=is_bold,
                is_italic=is_italic,
                style_name=style_name,
                indent_left=indent_left,
                is_footnote=("footnote" in style_low or "endnote" in style_low),
                is_header_footer=("header" in style_low or "footer" in style_low),
                is_block_quote=("quote" in style_low or indent_left >= 28.0 and len(txt.split()) >= 25),
            )
        )

    page_count = max((b.page_num for b in blocks), default=1)
    return ParsedDocument(
        source_path=str(path),
        detected_format="docx",
        page_count=page_count,
        median_font_size=11.0,
        blocks=blocks,
        ocr_used=False,
        ocr_confidence=None,
        excluded_table_count=excluded_tables,
    )


def parse_text_document(path: Path, fmt: str = "txt") -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if fmt == "rtf":
        # Lightweight RTF control-word stripping
        raw = re.sub(r"\\[a-z]+\d*\s?", " ", raw)
        raw = re.sub(r"[{}]", "", raw)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", raw) if p.strip()]
    blocks: List[ParsedBlock] = []
    word_accum = 0
    for para in paragraphs:
        est_page = (word_accum // 350) + 1
        word_accum += len(para.split())
        is_short_upper = len(para) <= 90 and para.isupper() and len(para.split()) <= 10
        blocks.append(
            ParsedBlock(
                page_num=est_page,
                text=para,
                font_size=14.0 if is_short_upper else 11.0,
                is_bold=is_short_upper,
            )
        )
    page_count = max((b.page_num for b in blocks), default=1)
    return ParsedDocument(
        source_path=str(path),
        detected_format=fmt,
        page_count=page_count,
        median_font_size=11.0,
        blocks=blocks,
    )


def parse_academic_document(
    path: Path,
    detected_format: Optional[str] = None,
    *,
    enable_ocr: bool = False,
) -> ParsedDocument:
    """Unified layout-aware parser supporting PDF, DOCX, TXT, RTF, and ODT."""
    fmt = (detected_format or path.suffix.lstrip(".")).lower()
    if fmt == "pdf":
        return parse_pdf_document(path, enable_ocr=enable_ocr)
    if fmt == "docx":
        return parse_docx_document(path)
    if fmt == "odt":
        import zipfile
        from xml.etree import ElementTree as ET

        try:
            with zipfile.ZipFile(path, "r") as zf:
                xml_bytes = zf.read("content.xml")
            root = ET.fromstring(xml_bytes)
            texts = ["".join(el.itertext()).strip() for el in root.iter() if el.tag.endswith("}p") or el.tag.endswith("}h")]
            blocks = [
                ParsedBlock(page_num=(i // 12) + 1, text=t, font_size=11.0)
                for i, t in enumerate(texts)
                if t
            ]
            return ParsedDocument(
                source_path=str(path),
                detected_format="odt",
                page_count=max((b.page_num for b in blocks), default=1),
                median_font_size=11.0,
                blocks=blocks,
            )
        except Exception as exc:
            logger.warning("ODT parse fallback failed for %s: %s", path, exc)
    return parse_text_document(path, fmt=fmt or "txt")
