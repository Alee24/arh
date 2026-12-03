from __future__ import annotations

from pathlib import Path
from typing import Optional

from backend.app.core.security import safe_resolve_within, sanitize_path_segment, stable_short_hash
from backend.app.services.date_service import ParsedDate


def build_organized_filepath(
    *,
    base_dir: Path,
    institution_name: str,
    community_name: Optional[str],
    collection_name: Optional[str],
    selected_date: Optional[ParsedDate],
    document_title: str,
    extension: str,
    stable_id: str,
    existing_path_check: bool = True,
) -> Path:
    """Organize files into:
    datasets/<Institution>/<Community>/<Collection>/<YYYY>/<MM>/<YYYY-MM-DD>_<Title>.<ext>
    or <YYYY>/<YYYY>_<Title>.<ext> or Unknown_Date/<Title>.<ext>
    """
    inst_seg = sanitize_path_segment(institution_name, fallback="Unknown_Institution", max_len=64)
    comm_seg = sanitize_path_segment(community_name or "General_Community", fallback="General_Community", max_len=64)
    coll_seg = sanitize_path_segment(collection_name or "General_Collection", fallback="General_Collection", max_len=64)

    ext = extension.lower().lstrip(".")
    if not ext or len(ext) > 12 or not ext.isalnum():
        ext = "bin"

    title_seg = sanitize_path_segment(document_title, fallback="Untitled_Document", max_len=90)

    rel_parts = [inst_seg, comm_seg, coll_seg]
    date_prefix = ""

    if selected_date and selected_date.year is not None and selected_date.precision != "unknown":
        year_seg = f"{selected_date.year:04d}"
        if selected_date.precision == "day" and selected_date.month and selected_date.day:
            month_seg = f"{selected_date.month:02d}"
            rel_parts.extend([year_seg, month_seg])
            date_prefix = f"{selected_date.year:04d}-{selected_date.month:02d}-{selected_date.day:02d}_"
        elif selected_date.precision == "month" and selected_date.month:
            month_seg = f"{selected_date.month:02d}"
            rel_parts.extend([year_seg, month_seg])
            date_prefix = f"{selected_date.year:04d}-{selected_date.month:02d}_"
        else:
            rel_parts.append(year_seg)
            date_prefix = f"{selected_date.year:04d}_"
    else:
        rel_parts.append("Unknown_Date")

    filename = f"{date_prefix}{title_seg}.{ext}"
    target = safe_resolve_within(base_dir, *rel_parts, filename)

    if existing_path_check and target.exists():
        short_id = stable_short_hash(stable_id, length=8)
        filename = f"{date_prefix}{title_seg}_{short_id}.{ext}"
        target = safe_resolve_within(base_dir, *rel_parts, filename)

    return target
