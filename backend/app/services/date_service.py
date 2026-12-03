from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple


DATE_ROLES = (
    "publication",
    "submission",
    "accession",
    "availability",
    "modification",
    "download",
)

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


@dataclass(frozen=True)
class ParsedDate:
    raw_value: Optional[str]
    normalized_iso: Optional[str]
    year: Optional[int]
    month: Optional[int]
    day: Optional[int]
    precision: str  # day, month, year, unknown
    source_field: Optional[str] = None
    provenance_note: Optional[str] = None
    is_ambiguous: bool = False

    def bounds(self) -> Optional[Tuple[date, date]]:
        """Return (earliest_possible_date, latest_possible_date) without fabricating values."""
        if self.year is None:
            return None
        if self.precision == "day" and self.month and self.day:
            d = date(self.year, self.month, self.day)
            return (d, d)
        if self.precision == "month" and self.month:
            last_day = calendar.monthrange(self.year, self.month)[1]
            return (date(self.year, self.month, 1), date(self.year, self.month, last_day))
        if self.precision == "year":
            return (date(self.year, 1, 1), date(self.year, 12, 31))
        return None


def _valid_ymd(y: int, m: Optional[int] = None, d: Optional[int] = None) -> bool:
    if not (1400 <= y <= 2100):
        return False
    if m is not None and not (1 <= m <= 12):
        return False
    if m is not None and d is not None:
        max_day = calendar.monthrange(y, m)[1]
        if not (1 <= d <= max_day):
            return False
    return True


def parse_academic_date(
    raw: Any,
    *,
    source_field: Optional[str] = None,
    provenance_note: Optional[str] = None,
) -> ParsedDate:
    """Parse an academic repository date string while preserving exact precision.

    Never fabricates missing month or day components.
    """
    if raw is None:
        return ParsedDate(None, None, None, None, None, "unknown", source_field, provenance_note, False)

    if isinstance(raw, datetime):
        return ParsedDate(
            raw_value=raw.isoformat(),
            normalized_iso=raw.strftime("%Y-%m-%d"),
            year=raw.year,
            month=raw.month,
            day=raw.day,
            precision="day",
            source_field=source_field,
            provenance_note=provenance_note,
            is_ambiguous=False,
        )
    if isinstance(raw, date):
        return ParsedDate(
            raw_value=raw.isoformat(),
            normalized_iso=raw.strftime("%Y-%m-%d"),
            year=raw.year,
            month=raw.month,
            day=raw.day,
            precision="day",
            source_field=source_field,
            provenance_note=provenance_note,
            is_ambiguous=False,
        )

    text = str(raw).strip()
    if not text or text.lower() in {"unknown", "n/a", "none", "null", "undated", "n.d.", "nd"}:
        return ParsedDate(text or None, None, None, None, None, "unknown", source_field, provenance_note, False)

    # Detect approximate/ambiguous markers like circa, ?, ranges (2018-2019), or slash years
    is_ambiguous = bool(re.search(r"(\?|circa|ca\.?|approx|\[|\b\d{4}\s*[-/]\s*\d{4}\b)", text, re.IGNORECASE))

    # Strip ISO timestamp suffix if present: YYYY-MM-DDTHH:MM:SSZ
    m_iso_day = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$", text)
    if m_iso_day:
        y, mo, da = int(m_iso_day.group(1)), int(m_iso_day.group(2)), int(m_iso_day.group(3))
        if _valid_ymd(y, mo, da):
            return ParsedDate(
                raw_value=text,
                normalized_iso=f"{y:04d}-{mo:02d}-{da:02d}",
                year=y,
                month=mo,
                day=da,
                precision="day",
                source_field=source_field,
                provenance_note=provenance_note,
                is_ambiguous=is_ambiguous,
            )

    # ISO Year-Month: YYYY-MM or YYYY/MM
    m_iso_ym = re.match(r"^(\d{4})[-/.](\d{1,2})$", text)
    if m_iso_ym:
        y, mo = int(m_iso_ym.group(1)), int(m_iso_ym.group(2))
        if _valid_ymd(y, mo):
            return ParsedDate(
                raw_value=text,
                normalized_iso=f"{y:04d}-{mo:02d}",
                year=y,
                month=mo,
                day=None,
                precision="month",
                source_field=source_field,
                provenance_note=provenance_note,
                is_ambiguous=is_ambiguous,
            )

    # Year-only: YYYY
    m_year_only = re.match(r"^(\d{4})$", text)
    if m_year_only:
        y = int(m_year_only.group(1))
        if _valid_ymd(y):
            return ParsedDate(
                raw_value=text,
                normalized_iso=f"{y:04d}",
                year=y,
                month=None,
                day=None,
                precision="year",
                source_field=source_field,
                provenance_note=provenance_note,
                is_ambiguous=is_ambiguous,
            )

    # Named month + day + year: "March 15, 2018" or "15 March 2018" or "15-Mar-2018"
    m_mdy = re.match(r"^([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})$", text)
    if m_mdy and m_mdy.group(1).lower() in MONTH_MAP:
        mo, da, y = MONTH_MAP[m_mdy.group(1).lower()], int(m_mdy.group(2)), int(m_mdy.group(3))
        if _valid_ymd(y, mo, da):
            return ParsedDate(text, f"{y:04d}-{mo:02d}-{da:02d}", y, mo, da, "day", source_field, provenance_note, is_ambiguous)

    m_dmy = re.match(r"^(\d{1,2})[\s-]+([A-Za-z]+)\.?,?[\s-]+(\d{4})$", text)
    if m_dmy and m_dmy.group(2).lower() in MONTH_MAP:
        da, mo, y = int(m_dmy.group(1)), MONTH_MAP[m_dmy.group(2).lower()], int(m_dmy.group(3))
        if _valid_ymd(y, mo, da):
            return ParsedDate(text, f"{y:04d}-{mo:02d}-{da:02d}", y, mo, da, "day", source_field, provenance_note, is_ambiguous)

    # Named month + year: "July 2019" or "2019 July"
    m_my = re.match(r"^([A-Za-z]+)\.?,?\s+(\d{4})$", text)
    if m_my and m_my.group(1).lower() in MONTH_MAP:
        mo, y = MONTH_MAP[m_my.group(1).lower()], int(m_my.group(2))
        if _valid_ymd(y, mo):
            return ParsedDate(text, f"{y:04d}-{mo:02d}", y, mo, None, "month", source_field, provenance_note, is_ambiguous)

    m_ym_name = re.match(r"^(\d{4})[\s-]+([A-Za-z]+)\.?$", text)
    if m_ym_name and m_ym_name.group(2).lower() in MONTH_MAP:
        y, mo = int(m_ym_name.group(1)), MONTH_MAP[m_ym_name.group(2).lower()]
        if _valid_ymd(y, mo):
            return ParsedDate(text, f"{y:04d}-{mo:02d}", y, mo, None, "month", source_field, provenance_note, is_ambiguous)

    # Slash numeric DD/MM/YYYY or MM/DD/YYYY (ambiguous when both <= 12)
    m_slash = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", text)
    if m_slash:
        a, b, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if a > 12 and _valid_ymd(y, b, a):
            return ParsedDate(text, f"{y:04d}-{b:02d}-{a:02d}", y, b, a, "day", source_field, provenance_note, False)
        if b > 12 and _valid_ymd(y, a, b):
            return ParsedDate(text, f"{y:04d}-{a:02d}-{b:02d}", y, a, b, "day", source_field, provenance_note, False)
        if _valid_ymd(y, a, b):
            # Ambiguous day/month order: mark ambiguous, preserve year precision only unless equal
            if a == b:
                return ParsedDate(text, f"{y:04d}-{a:02d}-{b:02d}", y, a, b, "day", source_field, provenance_note, False)
            return ParsedDate(
                text,
                f"{y:04d}",
                y,
                None,
                None,
                "year",
                source_field,
                f"{provenance_note or ''} Ambiguous numeric day/month order".strip(),
                True,
            )

    # Fallback: extract single clear 4-digit year if unambiguous
    years = re.findall(r"\b(1[5-9]\d{2}|20\d{2})\b", text)
    unique_years = list(dict.fromkeys(years))
    if len(unique_years) == 1:
        y = int(unique_years[0])
        if _valid_ymd(y):
            return ParsedDate(
                raw_value=text,
                normalized_iso=f"{y:04d}",
                year=y,
                month=None,
                day=None,
                precision="year",
                source_field=source_field,
                provenance_note=provenance_note,
                is_ambiguous=is_ambiguous or len(text) > 10,
            )
    if len(unique_years) > 1:
        y = int(unique_years[0])
        return ParsedDate(
            raw_value=text,
            normalized_iso=f"{y:04d}",
            year=y,
            month=None,
            day=None,
            precision="year",
            source_field=source_field,
            provenance_note="Multiple years detected in raw date field",
            is_ambiguous=True,
        )

    return ParsedDate(text, None, None, None, None, "unknown", source_field, "Unparseable date string", True)


def _parse_bound_date(value: Optional[str], *, as_end: bool = False) -> Optional[date]:
    if not value:
        return None
    parsed = parse_academic_date(value)
    bounds = parsed.bounds()
    if not bounds:
        return None
    return bounds[1] if as_end else bounds[0]


def evaluate_date_filter(
    dates_by_role: Dict[str, ParsedDate],
    filter_config: Dict[str, Any],
) -> Tuple[bool, str]:
    """Evaluate whether a submission matches the researcher's date criteria.

    Supports:
    - date_field: publication | submission | accession | availability | modification | download
    - start_date: YYYY / YYYY-MM / YYYY-MM-DD
    - end_date: YYYY / YYYY-MM / YYYY-MM-DD
    - years: [2018, 2019, ...]
    - published_before: YYYY-MM-DD (checks publication date strictly before)
    - uploaded_before: YYYY-MM-DD (checks submission/accession/availability date strictly before)
    - exclude_missing_or_ambiguous: bool
    """
    if not filter_config:
        return True, "no_date_filter"

    active_role = filter_config.get("date_field") or "publication"
    exclude_missing = bool(filter_config.get("exclude_missing_or_ambiguous", False))
    start_date_raw = filter_config.get("start_date")
    end_date_raw = filter_config.get("end_date")
    years_filter = filter_config.get("years") or []
    published_before_raw = filter_config.get("published_before")
    uploaded_before_raw = filter_config.get("uploaded_before")

    has_any_constraint = any(
        [start_date_raw, end_date_raw, years_filter, published_before_raw, uploaded_before_raw, exclude_missing]
    )
    if not has_any_constraint:
        return True, "no_date_constraints"

    primary = dates_by_role.get(active_role)
    primary_bounds = primary.bounds() if primary else None

    if exclude_missing:
        if primary is None or primary_bounds is None or primary.precision == "unknown":
            return False, f"missing_{active_role}_date"
        if primary.is_ambiguous:
            return False, f"ambiguous_{active_role}_date"

    # Years filter
    if years_filter:
        allowed_years = {int(y) for y in years_filter}
        if primary is None or primary.year is None:
            return False, f"missing_{active_role}_year"
        if primary.year not in allowed_years:
            return False, f"year_{primary.year}_outside_selection"

    # Start / end range on selected date_field
    if start_date_raw or end_date_raw:
        if primary_bounds is None:
            return False, f"missing_{active_role}_date_for_range"
        p_start, p_end = primary_bounds
        if start_date_raw:
            bound_start = _parse_bound_date(start_date_raw, as_end=False)
            if bound_start and p_end < bound_start:
                return False, f"{active_role}_date_before_start"
            if exclude_missing and bound_start and p_start < bound_start:
                return False, f"{active_role}_partial_date_overlaps_start"
        if end_date_raw:
            bound_end = _parse_bound_date(end_date_raw, as_end=True)
            if bound_end and p_start > bound_end:
                return False, f"{active_role}_date_after_end"
            if exclude_missing and bound_end and p_end > bound_end:
                return False, f"{active_role}_partial_date_overlaps_end"

    # Published before cutoff (strictly before)
    if published_before_raw:
        cutoff = _parse_bound_date(published_before_raw, as_end=False)
        pub = dates_by_role.get("publication")
        pub_bounds = pub.bounds() if pub else None
        if not pub_bounds or (exclude_missing and pub and pub.is_ambiguous):
            return False, "missing_or_ambiguous_publication_date"
        if cutoff and pub_bounds[1] >= cutoff:
            return False, "publication_date_not_before_cutoff"

    # Uploaded before cutoff (checks submission, accession, or availability)
    if uploaded_before_raw:
        cutoff = _parse_bound_date(uploaded_before_raw, as_end=False)
        deposit_candidates = [
            dates_by_role.get(r)
            for r in ("submission", "accession", "availability")
            if dates_by_role.get(r) and dates_by_role[r].bounds() is not None
        ]
        if not deposit_candidates:
            return False, "missing_repository_deposit_date"
        matched_deposit = False
        for cand in deposit_candidates:
            if exclude_missing and cand.is_ambiguous:
                continue
            c_bounds = cand.bounds()
            if c_bounds and cutoff and c_bounds[1] < cutoff:
                matched_deposit = True
                break
        if not matched_deposit:
            return False, "repository_deposit_date_not_before_cutoff"

    return True, "matched"


def check_historical_cutoff(
    dates_by_role: Dict[str, ParsedDate],
    cutoff_iso: str,
) -> Tuple[bool, Dict[str, Any]]:
    """Determine if a document is demonstrably published or deposited before cutoff_iso.

    Returns (is_before_cutoff, evidence_dict) for provisional `candidate_human` labeling.
    """
    cutoff = _parse_bound_date(cutoff_iso, as_end=False)
    if not cutoff:
        return False, {"reason": "invalid_cutoff_date", "cutoff_date": cutoff_iso}

    evidence_records: List[Dict[str, Any]] = []
    qualifying_roles: List[str] = []

    for role in ("publication", "submission", "accession", "availability"):
        entry = dates_by_role.get(role)
        if not entry or entry.precision == "unknown":
            continue
        bounds = entry.bounds()
        if not bounds:
            continue
        strictly_before = bounds[1] < cutoff and not entry.is_ambiguous
        evidence_records.append(
            {
                "role": role,
                "raw_value": entry.raw_value,
                "normalized_iso": entry.normalized_iso,
                "precision": entry.precision,
                "source_field": entry.source_field,
                "is_ambiguous": entry.is_ambiguous,
                "strictly_before_cutoff": strictly_before,
            }
        )
        if strictly_before:
            qualifying_roles.append(role)

    return (
        len(qualifying_roles) > 0,
        {
            "cutoff_date": cutoff_iso,
            "qualifying_roles": qualifying_roles,
            "date_records": evidence_records,
            "note": (
                "Provisional candidate_human label assigned from historical metadata predating cutoff; "
                "requires human verification before claiming ground-truth authorship."
                if qualifying_roles
                else "No unambiguous publication or repository deposit date strictly predates cutoff."
            ),
        },
    )
