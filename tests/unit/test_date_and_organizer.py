from __future__ import annotations

from pathlib import Path

from backend.app.services.date_service import (
    check_historical_cutoff,
    evaluate_date_filter,
    parse_academic_date,
)
from backend.app.services.file_organizer import build_organized_filepath


def test_parse_preserves_precision_without_fabrication():
    full = parse_academic_date("2018-03-15", source_field="dc.date.issued")
    assert full.precision == "day"
    assert full.normalized_iso == "2018-03-15"
    assert (full.year, full.month, full.day) == (2018, 3, 15)

    ym = parse_academic_date("2019-07", source_field="dc.date.issued")
    assert ym.precision == "month"
    assert ym.normalized_iso == "2019-07"
    assert ym.day is None

    y_only = parse_academic_date("2020", source_field="dc.date.issued")
    assert y_only.precision == "year"
    assert y_only.normalized_iso == "2020"
    assert y_only.month is None and y_only.day is None

    missing = parse_academic_date("n.d.")
    assert missing.precision == "unknown"
    assert missing.normalized_iso is None

    ambig = parse_academic_date("03/04/2019")
    assert ambig.is_ambiguous is True
    assert ambig.precision == "year"


def test_date_filtering_modes_and_missing_exclusion():
    dates_2019 = {
        "publication": parse_academic_date("2019-07"),
        "submission": parse_academic_date("2019-08-10"),
    }
    dates_missing = {"download": parse_academic_date("2026-12-01")}

    ok, _ = evaluate_date_filter(dates_2019, {"date_field": "publication", "start_date": "2018-01-01", "end_date": "2020-12-31"})
    assert ok is True

    # Download date must NEVER satisfy publication date filter!
    ok_missing, reason = evaluate_date_filter(
        dates_missing,
        {"date_field": "publication", "published_before": "2021-01-01"},
    )
    assert ok_missing is False
    assert "missing" in reason

    # Exclude missing or ambiguous
    ok_exc, _ = evaluate_date_filter(
        {"publication": parse_academic_date("ca. 2019?")},
        {"date_field": "publication", "exclude_missing_or_ambiguous": True},
    )
    assert ok_exc is False

    # Uploaded before cutoff
    ok_up, _ = evaluate_date_filter(dates_2019, {"uploaded_before": "2020-01-01"})
    assert ok_up is True


def test_historical_cutoff_provisional_evidence():
    before_dates = {"publication": parse_academic_date("2020", source_field="dc.date.issued")}
    matched, ev = check_historical_cutoff(before_dates, "2021-01-01")
    assert matched is True
    assert "publication" in ev["qualifying_roles"]

    after_dates = {"publication": parse_academic_date("2021-06-01", source_field="dc.date.issued")}
    matched2, _ = check_historical_cutoff(after_dates, "2021-01-01")
    assert matched2 is False


def test_file_organization_conventions_and_collision(tmp_path: Path):
    p_day = build_organized_filepath(
        base_dir=tmp_path,
        institution_name="University of Nairobi",
        community_name="School of Computing",
        collection_name="Masters Theses",
        selected_date=parse_academic_date("2018-03-15"),
        document_title="Research: Title / With? Illegal*Chars",
        extension="pdf",
        stable_id="sub-1",
    )
    rel_day = p_day.relative_to(tmp_path).as_posix()
    assert rel_day == "University_of_Nairobi/School_of_Computing/Masters_Theses/2018/03/2018-03-15_Research_Title_With_Illegal_Chars.pdf"

    # Collision resolution
    p_day.parent.mkdir(parents=True, exist_ok=True)
    p_day.write_bytes(b"%PDF-1.4")
    p_coll = build_organized_filepath(
        base_dir=tmp_path,
        institution_name="University of Nairobi",
        community_name="School of Computing",
        collection_name="Masters Theses",
        selected_date=parse_academic_date("2018-03-15"),
        document_title="Research: Title / With? Illegal*Chars",
        extension="pdf",
        stable_id="sub-2",
    )
    assert p_coll != p_day
    assert p_coll.name.startswith("2018-03-15_Research_Title_With_Illegal_Chars_")

    # Year-only and Unknown_Date
    p_year = build_organized_filepath(
        base_dir=tmp_path,
        institution_name="University of Nairobi",
        community_name="School of Computing",
        collection_name="Masters Theses",
        selected_date=parse_academic_date("2020"),
        document_title="Annual Study",
        extension="pdf",
        stable_id="sub-3",
    )
    assert p_year.relative_to(tmp_path).as_posix().endswith("2020/2020_Annual_Study.pdf")

    p_unk = build_organized_filepath(
        base_dir=tmp_path,
        institution_name="University of Nairobi",
        community_name="School of Computing",
        collection_name="Masters Theses",
        selected_date=None,
        document_title="Undated Manuscript",
        extension="pdf",
        stable_id="sub-4",
    )
    assert p_unk.relative_to(tmp_path).as_posix().endswith("Unknown_Date/Undated_Manuscript.pdf")
