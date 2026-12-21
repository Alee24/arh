from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path
from typing import List

import docx
import fitz  # PyMuPDF
import pytest
from fastapi.testclient import TestClient

from backend.app.db.base import Base
from backend.app.db.session import SessionLocal, engine
from backend.app.main import app
from backend.app.models.models import (
    AcademicSubmission,
    DateMetadata,
    DocumentFile,
    ExtractedExcerpt,
    Institution,
    Repository,
    User,
)
from backend.app.services.content_exclusion import apply_content_exclusion
from backend.app.services.corpus_pipeline import (
    DOCUMENT_SUMMARY_CSV_COLUMNS,
    EXCERPT_CSV_COLUMNS,
    FULL_DATASET_CSV_COLUMNS,
    assign_leak_free_excerpt_splits,
    cleanup_abandoned_temp_files,
    export_excerpts_dataset_bundle,
    process_local_file_for_excerpts,
)
from backend.app.services.document_parser import parse_academic_document
from backend.app.services.excerpt_engine import count_words, extract_academic_excerpts
from backend.app.services.quality_dedup_service import (
    compute_minhash_signature,
    compute_simhash64,
    compute_text_sha256,
    evaluate_excerpt_quality,
    find_duplicate_match,
)
from backend.app.services.segmentation_engine import segment_academic_document
from backend.app.services.stylometrics_service import extract_linguistic_features


def _generate_academic_prose(topic_seed: str, sentence_count: int) -> str:
    """Generate non-repeating, grammatical academic prose with varied vocabulary per sentence."""
    subjects = [
        "Empirical investigations", "Longitudinal field studies", "Comparative archival surveys",
        "Interdisciplinary research teams", "Methodological evaluations", "Institutional case analyses",
        "Regional policy assessments", "Quantitative econometric models", "Qualitative interview syntheses",
        "Historical curriculum reviews", "Multi-campus observational cohorts", "Systematic literature syntheses",
        "Statistical variance decompositions", "Demographic panel investigations", "Ecological baseline audits",
        "Computational linguistic inquiries", "Applied engineering trials", "Public health surveillance programs",
    ]
    verbs = [
        "consistently demonstrate", "frequently reveal", "systematically document", "carefully corroborate",
        "critically examine", "rigorously establish", "substantively illuminate", "independently validate",
        "clearly articulate", "repeatedly confirm", "broadly highlight", "precisely quantify",
    ]
    clauses = [
        "meaningful institutional variation across provincial faculties and doctoral laboratories",
        "how governance reforms reshape graduate supervision and scholarly publication output",
        "the decisive interplay between fieldwork sampling rigor and interpretive reliability",
        "persistent structural disparities separating metropolitan campuses from rural research stations",
        "why transparent provenance records remain essential for reproducible scientific inference",
        "gradual methodological convergence across multidisciplinary postgraduate departments",
        "measurable productivity gains following sustained library digitization initiatives",
        "complex feedback loops linking community partnerships with applied experimental outcomes",
        "notable shifts in analytical frameworks adopted by emerging scholars over two decades",
        "strong empirical alignment between theoretical predictions and observed cohort trajectories",
        "practical constraints affecting long-term archival preservation across public universities",
        "the importance of rigorous peer verification prior to drawing causal policy conclusions",
        "evolving standards of bibliographic curation within regional doctoral repositories",
        "sustained cross-departmental collaboration supporting empirical verification initiatives",
        "significant differences between urban research institutes and rural field laboratories",
        "the lasting influence of early methodological training on postgraduate thesis quality",
        "consistent evidence linking open archival access with broader interdisciplinary citation",
        "measurable improvements in data stewardship following national repository modernization",
    ]
    modifiers = [
        "particularly during transitional funding periods",
        "especially when cross-validated against independent archival records",
        "under evolving regulatory standards and ethical review guidelines",
        "within diverse socioeconomic and geographic research environments",
        "across multiple academic cycles spanning several institutional cohorts",
        "even after controlling for baseline departmental size and staffing",
        "despite considerable heterogeneity in regional infrastructure availability",
        "throughout successive waves of postgraduate curriculum restructuring",
        "when evaluated alongside historical census and ministry records",
        "across contrasting ecological zones and administrative counties",
        "regardless of variation in local library staffing capacity",
        "under strict protocols for transparent empirical replication",
        "during extended periods of field observation and archival audit",
    ]
    out: List[str] = []
    for i in range(sentence_count):
        s = subjects[i % len(subjects)]
        v = verbs[(i * 5 + 1) % len(verbs)]
        c = clauses[(i * 7 + 3) % len(clauses)]
        m = modifiers[(i * 3 + 2) % len(modifiers)]
        out.append(f"{s} of {topic_seed} {v} {c}, {m} in phase {i + 1}.")
    return " ".join(out)


def _create_controlled_academic_pdf(path: Path, topic: str = "agricultural hydrology") -> Path:
    """Build a multi-page synthetic academic thesis PDF with known front matter,
    eligible body chapters, tables, equations, code, captions, footnotes, headers/footers,
    questionnaires, references, and appendices."""
    doc = fitz.open()

    def add_page(header_text: str, blocks: List[tuple[str, float, float, float]]):
        page = doc.new_page(width=612, height=792)
        # Repeating running header & footer page number
        page.insert_text((72, 36), header_text, fontsize=9)
        page.insert_text((295, 765), str(doc.page_count), fontsize=9)
        y = 72.0
        for text, fsize, x_indent, gap in blocks:
            rect = fitz.Rect(x_indent, y, 540, 725)
            rc = page.insert_textbox(rect, text, fontsize=fsize, fontname="helv")
            est_lines = max(1, (len(text) // max(int(460 / max(fsize * 0.52, 4)), 25)) + text.count("\n") + 1)
            y += est_lines * (fsize * 1.35) + gap
            if y > 700:
                break

    running_hdr = "UNIVERSITY OF RESEARCH ARCHIVES - THESIS SERIES 2019"

    # Page 1: Title page
    add_page(
        running_hdr,
        [
            ("AN EMPIRICAL INVESTIGATION OF REGIONAL ACADEMIC SYSTEMS", 16, 72, 18),
            ("A Thesis Submitted in Partial Fulfillment of the Requirements for the Award of the Degree of Doctor of Philosophy", 11, 72, 14),
            ("Faculty of Science and Technology, Department of Applied Research", 11, 72, 14),
            ("Copyright 2019 All Rights Reserved", 10, 72, 10),
        ],
    )

    # Page 2: Front matter (Declaration, Acknowledgments, Abstract, TOC)
    add_page(
        running_hdr,
        [
            ("DECLARATION", 15, 72, 8),
            ("I declare that this thesis is my original work and has not been submitted to any other university for academic credit.", 11, 72, 14),
            ("ACKNOWLEDGMENTS", 15, 72, 8),
            ("I sincerely thank my supervisors, family members, and colleagues for their tireless support throughout this study.", 11, 72, 14),
            ("ABSTRACT", 15, 72, 8),
            ("This abstract summarizes the entire dissertation and must be excluded from research excerpts by default.", 11, 72, 14),
            ("TABLE OF CONTENTS", 15, 72, 8),
            ("CHAPTER ONE INTRODUCTION .................... 3\nCHAPTER TWO LITERATURE REVIEW .................... 4", 10, 72, 10),
        ],
    )

    # Page 3: Chapter 1 Introduction + contamination traps (table, equation, code, caption)
    add_page(
        running_hdr,
        [
            ("CHAPTER ONE: INTRODUCTION", 16, 72, 10),
            (_generate_academic_prose(topic, 18), 11, 72, 12),
            ("Figure 1.1: Conceptual overview of regional irrigation channels across study basins.", 10, 72, 8),
            ("y_i = ∑_{j=1}^n β_j x_{ij} + ε_i  (1.1)", 11, 90, 10),
            ("def compute_index(values):\n    return sum(values) / len(values);", 10, 90, 10),
        ],
    )

    # Page 4–5: Chapter 2 Literature Review (~750 words across 2 pages)
    add_page(
        running_hdr,
        [
            ("CHAPTER TWO: LITERATURE REVIEW", 16, 72, 10),
            (_generate_academic_prose(f"{topic} theoretical literature", 14), 10.5, 72, 10),
        ],
    )
    add_page(
        running_hdr,
        [
            (_generate_academic_prose(f"{topic} empirical scholarship", 16), 10.5, 72, 10),
        ],
    )

    # Page 6–7: Chapter 3 Research Methodology (~750 words + questionnaire trap)
    add_page(
        running_hdr,
        [
            ("CHAPTER THREE: RESEARCH METHODOLOGY", 16, 72, 10),
            (_generate_academic_prose(f"{topic} research design", 14), 10.5, 72, 10),
            ("Q1. Please tick where appropriate: [ ] Strongly Agree [ ] Agree [ ] Neutral [ ] Strongly Disagree", 10, 72, 8),
        ],
    )
    add_page(
        running_hdr,
        [
            (_generate_academic_prose(f"{topic} sampling methodology", 16), 10.5, 72, 10),
        ],
    )

    # Page 8–9: Chapter 4 Discussion (~750 words across 2 pages)
    add_page(
        running_hdr,
        [
            ("CHAPTER FOUR: DISCUSSION", 16, 72, 10),
            (_generate_academic_prose(f"{topic} analytical discussion", 15), 10.5, 72, 10),
        ],
    )
    add_page(
        running_hdr,
        [
            (_generate_academic_prose(f"{topic} comparative findings", 16), 10.5, 72, 10),
        ],
    )

    # Page 10: Chapter 5 Conclusions
    add_page(
        running_hdr,
        [
            ("CHAPTER FIVE: CONCLUSIONS", 16, 72, 10),
            (_generate_academic_prose(f"{topic} conclusions", 14), 10.5, 72, 10),
        ],
    )

    # Page 11: References & Appendix
    add_page(
        running_hdr,
        [
            ("REFERENCES", 16, 72, 10),
            ("Smith, J. A. (2018). Regional research archives and open scholarship. Journal of Academic Studies, 14(2), pp. 101-124. doi: 10.1234/jas.2018.01", 10, 72, 8),
            ("Ochieng, P. K. (2017). Institutional repository adoption in East Africa. Higher Education Review, 9(4), pp. 45-62.", 10, 72, 12),
            ("APPENDIX A: SURVEY INSTRUMENT", 15, 72, 8),
            ("This appendix contains raw interview consent checklists and supplementary tables not intended for prose sampling.", 10, 72, 8),
        ],
    )

    doc.save(str(path))
    doc.close()
    return path


def _create_controlled_academic_docx(path: Path, topic: str = "computational stylometry") -> Path:
    d = docx.Document()
    d.add_heading("TITLE PAGE", level=1)
    d.add_paragraph("A Dissertation Submitted in Partial Fulfillment of the Requirements for the Degree of Master of Science.")
    d.add_heading("ABSTRACT", level=1)
    d.add_paragraph("This abstract should be excluded by default unless explicitly enabled by the researcher.")
    d.add_heading("1. Introduction", level=1)
    d.add_paragraph(_generate_academic_prose(f"{topic} intro", 22))
    # Insert a real Word table (must be automatically excluded!)
    tbl = d.add_table(rows=2, cols=3)
    tbl.rows[0].cells[0].text = "Metric"
    tbl.rows[0].cells[1].text = "Baseline"
    tbl.rows[0].cells[2].text = "Proposed"
    tbl.rows[1].cells[0].text = "F1 Score"
    tbl.rows[1].cells[1].text = "0.78"
    tbl.rows[1].cells[2].text = "0.94"
    d.add_heading("2. Literature Review", level=1)
    d.add_paragraph(_generate_academic_prose(f"{topic} review", 28))
    d.add_heading("3. Methodology", level=1)
    d.add_paragraph(_generate_academic_prose(f"{topic} methods", 28))
    d.add_heading("References", level=1)
    d.add_paragraph("Brown, T. (2016). Stylometric analysis of university theses. Linguistic Computing, 12(1), pp. 12-30.")
    d.save(str(path))
    return path


def test_pdf_and_docx_parsing_segmentation_and_content_exclusion(tmp_path: Path):
    pdf_path = _create_controlled_academic_pdf(tmp_path / "controlled_thesis.pdf")
    parsed_pdf = parse_academic_document(pdf_path, detected_format="pdf")
    assert parsed_pdf.page_count == 11
    assert len(parsed_pdf.blocks) > 10

    sections = segment_academic_document(parsed_pdf, include_abstract=False)
    sec_names = [s.section_name for s in sections]
    assert "declaration" in sec_names
    assert "abstract" in sec_names
    assert "introduction" in sec_names
    assert "literature_review" in sec_names
    assert "methodology" in sec_names
    assert "discussion" in sec_names
    assert "references" in sec_names
    assert "appendix" in sec_names

    # Verify confidence scores assigned to every section
    for s in sections:
        assert 0.0 < s.confidence_score <= 1.0
        if s.section_name in {"declaration", "acknowledgments", "abstract", "toc", "references", "appendix"}:
            assert s.is_eligible_body is False

    excl = apply_content_exclusion(sections)
    combined_clean = " ".join(seg.text for seg in excl.segments)
    # Verify front matter, back matter, captions, equations, code, questionnaires, and headers were excluded
    assert "must be excluded from research excerpts" not in combined_clean
    assert "def compute_index" not in combined_clean
    assert "Figure 1.1:" not in combined_clean
    assert "Strongly Disagree" not in combined_clean
    assert "10.1234/jas.2018.01" not in combined_clean
    assert "THESIS SERIES 2019" not in combined_clean
    assert "agricultural hydrology" in combined_clean

    # Verify DOCX parsing & table exclusion
    docx_path = _create_controlled_academic_docx(tmp_path / "controlled_thesis.docx")
    parsed_docx = parse_academic_document(docx_path, detected_format="docx")
    assert parsed_docx.excluded_table_count == 1
    docx_secs = segment_academic_document(parsed_docx, include_abstract=False)
    docx_excl = apply_content_exclusion(docx_secs)
    docx_clean = " ".join(seg.text for seg in docx_excl.segments)
    assert "F1 Score" not in docx_clean
    assert "computational stylometry" in docx_clean


def test_exact_word_count_sentence_preserving_non_overlapping_and_nested_extraction(tmp_path: Path):
    pdf_path = _create_controlled_academic_pdf(tmp_path / "sampling_thesis.pdf", topic="sustainable urban transport")
    parsed = parse_academic_document(pdf_path, detected_format="pdf")
    sections = segment_academic_document(parsed, include_abstract=False)
    excl = apply_content_exclusion(sections)

    # 1. Exact word count mode across 100, 250, 500, 1000 words (non-overlapping default)
    out_exact = extract_academic_excerpts(
        excl.segments,
        word_lengths=[100, 250, 500, 1000],
        excerpts_per_length=1,
        strategy="middle_body",
        extraction_method="exact_word_count",
        seed=42,
        document_key="test_exact",
    )
    assert len(out_exact.excerpts) == 4
    for ex in out_exact.excerpts:
        assert ex.actual_word_count == ex.target_word_count
        assert count_words(ex.excerpt_text) == ex.target_word_count

    # Verify strictly non-overlapping intervals
    intervals = sorted((e.start_word_offset, e.end_word_offset) for e in out_exact.excerpts)
    for i in range(len(intervals) - 1):
        assert intervals[i][1] <= intervals[i + 1][0], f"Overlap detected: {intervals}"

    # 2. Sentence-preserving mode within tolerance
    out_sent = extract_academic_excerpts(
        excl.segments,
        word_lengths=[100, 250],
        extraction_method="sentence_preserving",
        sentence_tolerance_pct=20.0,
        strategy="random",
        seed=99,
        document_key="test_sent",
    )
    assert len(out_sent.excerpts) == 2
    for ex in out_sent.excerpts:
        assert ex.excerpt_text.rstrip()[-1] in ".!?"
        assert abs(ex.actual_word_count - ex.target_word_count) <= max(25, int(ex.target_word_count * 0.25))

    # 3. Controlled nested mode (same underlying passage anchor with shared overlap_group_id)
    out_nested = extract_academic_excerpts(
        excl.segments,
        word_lengths=[100, 250, 500],
        nested_mode=True,
        extraction_method="exact_word_count",
        seed=7,
        document_key="test_nested",
    )
    assert len(out_nested.excerpts) == 3
    gids = {e.overlap_group_id for e in out_nested.excerpts}
    assert len(gids) == 1 and None not in gids
    assert all(e.is_nested for e in out_nested.excerpts)
    assert out_nested.excerpts[1].excerpt_text.startswith(out_nested.excerpts[0].excerpt_text[:80])

    # 4. Honest failure recording when insufficient prose exists (never pads or fabricates!)
    out_too_long = extract_academic_excerpts(
        excl.segments,
        word_lengths=[99999],
        extraction_method="exact_word_count",
        seed=42,
        document_key="test_fail",
    )
    assert len(out_too_long.excerpts) == 0
    assert len(out_too_long.failures) == 1
    assert out_too_long.failures[0].target_word_count == 99999


def test_quality_validation_duplicate_detection_and_stylometric_features():
    good_text = _generate_academic_prose("renewable energy policy", 12)
    q_good = evaluate_excerpt_quality(good_text)
    assert q_good.validation_status == "accepted"
    assert q_good.quality_score >= 0.70
    assert q_good.language == "en"

    # Corrupted OCR / numeric garbage must be rejected with clear reasons
    bad_ocr = "§§§ \ufffd\ufffd\ufffd 12345 998877 443322 110022 554433 \ufffd broken text 987654321"
    q_bad = evaluate_excerpt_quality(bad_ocr)
    assert q_bad.validation_status == "rejected"
    assert len(q_bad.rejection_reasons) >= 1

    # Exact & near duplicate detection (SHA-256 + SimHash + MinHash)
    sha = compute_text_sha256(good_text)
    sim = compute_simhash64(good_text)
    mh = compute_minhash_signature(good_text)

    slightly_edited = good_text.replace("phase 1", "phase one")
    is_dup_near, gid_near, reason_near = find_duplicate_match(
        text_sha256=compute_text_sha256(slightly_edited),
        simhash64=compute_simhash64(slightly_edited),
        minhash_sig=compute_minhash_signature(slightly_edited),
        existing_candidates=[(1, sha, sim, mh, "DUP-CLUSTER-01")],
    )
    assert is_dup_near is True
    assert gid_near == "DUP-CLUSTER-01"
    assert reason_near in {"near_simhash", "near_minhash"}

    # All 20 stylometric features without modifying text
    orig_copy = str(good_text)
    feats = extract_linguistic_features(good_text)
    assert good_text == orig_copy
    for key in (
        "word_count",
        "sentence_count",
        "char_count",
        "avg_sentence_length",
        "sentence_length_variance",
        "avg_word_length",
        "type_token_ratio",
        "mattr",
        "lexical_diversity",
        "punctuation_frequency",
        "punctuation_entropy",
        "vocabulary_richness",
        "hapax_legomena",
        "pos_distribution",
        "dependency_distribution",
        "syntactic_complexity",
        "sentence_length_burstiness",
        "readability_scores",
        "function_word_frequency",
        "ngram_distributions",
        "extractor_metadata",
    ):
        assert key in feats


def test_mode_a_temp_cleanup_46_col_csv_parquet_and_leak_free_university_holdout(tmp_path: Path):
    from backend.app.db import session as session_mod
    Base.metadata.create_all(bind=session_mod.engine)
    db = SessionLocal()
    try:
        inst1 = Institution(name="University Alpha Test", country="KE")
        inst2 = Institution(name="University Holdout Beta", country="UG")
        db.add_all([inst1, inst2])
        db.flush()

        repo1 = Repository(
            institution_id=inst1.id,
            name="Alpha Repo",
            base_url="https://alpha.example.edu",
            entry_url=f"https://alpha.example.edu/{tmp_path.name}",
            platform_type="dspace_7_8",
        )
        repo2 = Repository(
            institution_id=inst2.id,
            name="Beta Holdout Repo",
            base_url="https://beta.example.edu",
            entry_url=f"https://beta.example.edu/{tmp_path.name}",
            platform_type="dspace_7_8",
        )
        db.add_all([repo1, repo2])
        db.flush()

        created_excerpts: List[ExtractedExcerpt] = []
        for idx, (repo, topic, year) in enumerate(
            [
                (repo1, "climate adaptation", 2018),
                (repo1, "public health informatics", 2019),
                (repo1, "financial inclusion modeling", 2020),
                (repo2, "lake basin ecology", 2017),
            ]
        ):
            pdf_file = _create_controlled_academic_pdf(tmp_path / f"temp_doc_{idx}.pdf", topic=topic)
            assert pdf_file.exists()

            sub = AcademicSubmission(
                repository_id=repo.id,
                external_id=f"sub-{tmp_path.name}-{idx}",
                title=f"Study on {topic}",
                academic_discipline=topic.title(),
                submission_url=f"{repo.base_url}/handle/1/{idx}",
                rights_compatible_ml=True,
            )
            db.add(sub)
            db.flush()
            db.add(
                DateMetadata(
                    submission_id=sub.id,
                    date_role="publication",
                    raw_value=f"{year}-05-10",
                    normalized_iso=f"{year}-05-10",
                    year=year,
                    month=5,
                    day=10,
                    precision="day",
                    source_field="dc.date.issued",
                )
            )
            df = DocumentFile(
                submission_id=sub.id,
                repository_id=repo.id,
                original_filename=pdf_file.name,
                download_url=f"{repo.base_url}/bitstream/{idx}.pdf",
                detected_format="pdf",
                download_status="completed",
                local_path=None,  # Mode A excerpt-only!
            )
            db.add(df)
            db.flush()

            # Mode A: extract excerpts and DELETE temporary PDF immediately
            res = process_local_file_for_excerpts(
                db,
                file_path=pdf_file,
                doc_file=df,
                submission=sub,
                repository=repo,
                extraction_config={
                    "word_lengths": [100, 250],
                    "excerpts_per_document": 1,
                    "extraction_strategy": "middle_body",
                    "extraction_method": "exact_word_count",
                    "cutoff_date": "2021-01-01",
                    "random_seed": 42,
                },
                delete_source_after=True,
            )
            # Confirm temporary PDF was automatically deleted!
            assert not pdf_file.exists()
            assert res["excerpts_accepted"] == 2
            ex_rows = db.query(ExtractedExcerpt).filter(ExtractedExcerpt.document_file_id == df.id).all()
            assert all(e.authorship_label == "candidate_human" for e in ex_rows)
            created_excerpts.extend(ex_rows)

        # Leak-free split with external university holdout
        split_map = assign_leak_free_excerpt_splits(
            created_excerpts,
            train_ratio=0.70,
            val_ratio=0.15,
            test_ratio=0.15,
            group_by="document",
            holdout_institutions=["University Holdout Beta"],
            seed=42,
        )
        # All excerpts from same document belong to identical split
        doc_splits = {}
        for ex in created_excerpts:
            sp = split_map[ex.id]
            doc_splits.setdefault(ex.document_file_id, set()).add(sp)
            if ex.repository_id == repo2.id:
                assert sp == "test", "Held-out university must be exclusively in test split!"
        assert all(len(s) == 1 for s in doc_splits.values()), "Same document crossed splits!"

        # Export full Section 13–14 bundle (retain_original_documents=False -> NO original_documents dir)
        exp_dir = tmp_path / "exported_dataset"
        summary = export_excerpts_dataset_bundle(
            db,
            export_dir=exp_dir,
            dataset_name="Pilot Thesis Corpus",
            dataset_version="1.0.0",
            excerpts=created_excerpts,
            split_config={
                "train_ratio": 0.70,
                "val_ratio": 0.15,
                "test_ratio": 0.15,
                "group_by": "document",
                "holdout_institutions": ["University Holdout Beta"],
            },
            anonymize=True,
            include_linguistic_features=True,
            retain_original_documents=False,
            random_seed=42,
        )
        assert summary["total_excerpts"] == len(created_excerpts)
        assert (exp_dir / "human_candidates" / "100_words.csv").is_file()
        assert (exp_dir / "human_candidates" / "250_words.csv").is_file()
        assert (exp_dir / "human_candidates" / "500_words.csv").is_file()
        assert (exp_dir / "human_candidates" / "1000_words.csv").is_file()
        assert (exp_dir / "human_candidates" / "combined_dataset.csv").is_file()
        assert (exp_dir / "human_candidates" / "combined_dataset.jsonl").is_file()
        assert (exp_dir / "human_candidates" / "linguistic_features.csv").is_file()
        assert (exp_dir / "human_candidates" / "document_level_stylometrics_ai.csv").is_file()
        assert (exp_dir / "manifests" / "dataset_manifest.json").is_file()
        assert (exp_dir / "manifests" / "collection_methodology.json").is_file()
        assert (exp_dir / "manifests" / "processing_configuration.json").is_file()
        assert (exp_dir / "reports" / "rejected_samples.csv").is_file()
        assert (exp_dir / "reports" / "duplicate_samples.csv").is_file()
        assert (exp_dir / "reports" / "extraction_errors.csv").is_file()
        assert (exp_dir / "reports" / "quality_report.csv").is_file()
        assert not (exp_dir / "original_documents").exists()

        # Verify exact 186-column master CSV header (46 core + 140 v4.0 stylometric/linguistic/AI/Kenyan-L2) & anonymization
        with (exp_dir / "human_candidates" / "combined_dataset.csv").open("r", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            assert reader.fieldnames == FULL_DATASET_CSV_COLUMNS
            assert len(reader.fieldnames) == len(FULL_DATASET_CSV_COLUMNS)
            assert len(reader.fieldnames) == 186
            rows = list(reader)
            assert len(rows) == len(created_excerpts)
            assert all(r["author"] == "[ANONYMIZED]" for r in rows)
            for r in rows:
                assert float(r["stylo_mattr"]) > 0.0
                assert float(r["ling_flesch_kincaid_grade"]) != 0.0
                ai_s = float(r["ai_predictability_score"])
                assert 0.0 <= ai_s <= 1.0
                assert r["ai_predictability_band"] != ""

        # Verify Per-Document (1-row-per-file) Stylometrics & AI Predictability CSV
        with (exp_dir / "human_candidates" / "document_level_stylometrics_ai.csv").open("r", encoding="utf-8") as fh:
            dreader = csv.DictReader(fh)
            assert dreader.fieldnames == DOCUMENT_SUMMARY_CSV_COLUMNS
            drows = list(dreader)
            assert len(drows) == 4  # 4 unique documents created above
            for dr in drows:
                assert int(dr["excerpts_count"]) == 2
                assert 0.0 <= float(dr["ai_predictability_score"]) <= 1.0
                assert 0.0 <= float(dr["doc_mean_ai_predictability_score"]) <= 1.0

        # Verify abandoned temp file cleanup
        abandoned_dir = tmp_path / ".arh_temp"
        abandoned_dir.mkdir(parents=True, exist_ok=True)
        stale_f = abandoned_dir / "orphaned.pdf"
        stale_f.write_bytes(b"%PDF-1.4 stale")
        clean_res = cleanup_abandoned_temp_files(tmp_path, force_all=True)
        assert clean_res["removed_files"] >= 1
        assert not stale_f.exists()
    finally:
        db.close()


def test_ai_predictability_separates_varied_human_prose_from_metronomic_llm_prose():
    human_varied = (
        "Rain fell hard in Eldoret. Nobody expected the borehole pump to seize before noon, "
        "yet three farmers from Soy ward reported dry troughs by Tuesday morning (see field log 14b; "
        "county technicians arrived two days later with rusted gaskets and a borrowed wrench). "
        "Why did shallow hand-dug wells outlast motorized schemes? Local hydrologists point to siltation. "
        "Over seventeen dry seasons between 1998 and 2015, unlined earthen pans silted up at roughly "
        "nine centimeters per annum, forcing pastoralist households to walk eight kilometers south toward "
        "Nzoia tributaries whenever short rains failed abruptly. Interviews with elders—conducted under "
        "acacia shade near Chepkoilel—contradicted official ministry bulletins claiming ninety percent coverage."
    )
    llm_metronomic = (
        "Furthermore, it is important to note that this comprehensive study delves into the multifaceted "
        "tapestry of regional water management systems. Moreover, it is worth noting that sustainable "
        "infrastructure plays a pivotal role in fostering resilient agricultural communities across diverse "
        "landscapes. Additionally, these nuanced findings underscore the paramount importance of holistic "
        "governance frameworks in streamlining resource allocation. Consequently, leveraging robust policy "
        "interventions serves as a testament to transformative institutional synergy within modern water "
        "management. Furthermore, it is important to note that meticulous planning plays a crucial role in "
        "addressing intricate operational challenges. Ultimately, in conclusion, this comprehensive framework "
        "sheds light on pivotal opportunities to foster unprecedented progress across regional communities."
    )
    f_human = extract_linguistic_features(human_varied)
    f_llm = extract_linguistic_features(llm_metronomic)
    ai_h = f_human["ai_predictability"]["ai_predictability_score"]
    ai_l = f_llm["ai_predictability"]["ai_predictability_score"]
    assert ai_l > ai_h + 0.15, f"Expected LLM-style text ({ai_l}) to score clearly higher than varied human text ({ai_h})"
    assert f_llm["ai_predictability"]["discourse_marker_per_1k"] > f_human["ai_predictability"]["discourse_marker_per_1k"]


def test_section_9_10_11_12_txt_storage_research_tree_detector_export_import_and_idempotency(tmp_path: Path):
    from backend.app.db import session as session_mod
    from backend.app.services.corpus_pipeline import has_existing_valid_extraction
    from backend.app.services.research_export_service import (
        DETECTOR_TESTING_CSV_COLUMNS,
        RESEARCH_CSV_COLUMNS,
        export_research_dataset_bundle,
        export_txt_zip_archive,
        import_detector_results_file,
    )

    Base.metadata.create_all(bind=session_mod.engine)
    db = SessionLocal()
    try:
        inst = db.query(Institution).filter(Institution.name == "University of Nairobi").first()
        if not inst:
            inst = Institution(name="University of Nairobi", country="KE")
            db.add(inst)
            db.flush()
        repo = Repository(
            institution_id=inst.id,
            name="UoN Test Repo",
            base_url="https://uon.example.edu",
            entry_url=f"https://uon.example.edu/{tmp_path.name}",
            platform_type="dspace_7_8",
        )
        db.add(repo)
        db.flush()
        sub = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"uon-{tmp_path.name}-1",
            title="Hydrological Modeling of Rift Valley Basins",
            academic_discipline="Environmental Engineering",
            document_type="Thesis",
            submission_url="https://uon.example.edu/handle/11295/9999",
            rights_compatible_ml=True,
        )
        db.add(sub)
        db.flush()
        db.add(
            DateMetadata(
                submission_id=sub.id,
                date_role="publication",
                raw_value="2018-06-12",
                normalized_iso="2018-06-12",
                year=2018,
                month=6,
                day=12,
                precision="day",
                source_field="dc.date.issued",
            )
        )
        pdf_path = _create_controlled_academic_pdf(tmp_path / "uon_2018_thesis.pdf", topic="hydrology")
        df = DocumentFile(
            submission_id=sub.id,
            repository_id=repo.id,
            original_filename=pdf_path.name,
            download_url="https://uon.example.edu/bitstreams/1/content",
            detected_format="pdf",
            download_status="completed",
            local_path=None,
        )
        db.add(df)
        db.flush()

        cfg = {
            "word_lengths": [100, 250, 500],
            "excerpts_per_document": 1,
            "extraction_strategy": "middle_body",
            "extraction_method": "exact_word_count",
            "nested_mode": True,
            "random_seed": 42,
            "cutoff_date": "2021-01-01",
            "filename_style": "doc_id",
        }
        assert has_existing_valid_extraction(db, df.id, cfg) is False

        out_root = tmp_path / "out_data"
        res = process_local_file_for_excerpts(
            db,
            file_path=pdf_path,
            doc_file=df,
            submission=sub,
            repository=repo,
            extraction_config=cfg,
            output_base_dir=out_root,
            delete_source_after=True,
        )
        assert not pdf_path.exists()
        assert res["excerpts_accepted"] == 3
        # Section 17 idempotency verified
        assert has_existing_valid_extraction(db, df.id, cfg) is True

        ex_rows = db.query(ExtractedExcerpt).filter(ExtractedExcerpt.document_file_id == df.id).order_by(ExtractedExcerpt.target_word_count.asc()).all()
        assert len(ex_rows) == 3
        # Section 8: Nested excerpts share a single parent_passage_id
        parent_ids = {e.parent_passage_id for e in ex_rows}
        assert len(parent_ids) == 1 and next(iter(parent_ids)).startswith("PAS-")

        # Section 9 & 10: Pure-prose UTF-8 .txt files saved on disk in research_dataset/University_of_Nairobi/2018/<N>_words/
        for ex in ex_rows:
            assert ex.text_file_path and ex.text_file_path.endswith(f"_{ex.target_word_count}words.txt")
            fp = out_root / ex.text_file_path
            assert fp.is_file()
            txt_content = fp.read_text(encoding="utf-8")
            assert txt_content.strip() == ex.excerpt_text.strip()
            # Must NOT contain document title or metadata headers
            assert "Hydrological Modeling of Rift Valley Basins" not in txt_content
            assert "sample_id" not in txt_content

        # Export exact Section 10 research_dataset/ tree
        bundle_dir = tmp_path / "bundle_out"
        bundle = export_research_dataset_bundle(
            db,
            export_root=bundle_dir,
            dataset_name="UoN Pilot",
            dataset_version="1.0.0",
            excerpts=ex_rows,
            retain_original_documents=False,
        )
        rd = bundle_dir / "research_dataset"
        assert (rd / "exports" / "100_words.csv").is_file()
        assert (rd / "exports" / "250_words.csv").is_file()
        assert (rd / "exports" / "500_words.csv").is_file()
        assert (rd / "exports" / "1000_words.csv").is_file()
        assert (rd / "exports" / "combined_dataset.csv").is_file()
        assert (rd / "exports" / "document_metadata.csv").is_file()
        assert (rd / "exports" / "detector_testing_dataset.csv").is_file()
        assert (rd / "exports" / "extraction_errors.csv").is_file()
        assert (rd / "exports" / "rejected_samples.csv").is_file()
        assert (rd / "exports" / "dataset_manifest.json").is_file()
        assert not (rd / "original_documents").exists()

        # Verify exact 38-column Section 11 CSV
        with (rd / "exports" / "combined_dataset.csv").open("r", encoding="utf-8") as fh:
            r11 = csv.DictReader(fh)
            assert r11.fieldnames == RESEARCH_CSV_COLUMNS
            rows11 = list(r11)
            assert len(rows11) == 3
            assert all(r["authorship_label"] == "candidate_human" for r in rows11)
            assert all(r["parent_passage_id"].startswith("PAS-") for r in rows11)

        # Verify exact 14-column Section 12 detector_testing_dataset.csv (ALL detector fields EMPTY initially!)
        with (rd / "exports" / "detector_testing_dataset.csv").open("r", encoding="utf-8") as fh:
            r12 = csv.DictReader(fh)
            assert r12.fieldnames == DETECTOR_TESTING_CSV_COLUMNS
            rows12 = list(r12)
            assert len(rows12) == 3
            for r in rows12:
                assert r["detector_name"] == ""
                assert r["ai_score"] == ""
                assert r["predicted_label"] == ""

        # Verify Section 12 external detector result import & linkage via sample_id
        imp_csv = (
            "sample_id,detector_name,detector_version,ai_score,predicted_label,classification_threshold,detection_date,detection_status,notes\n"
            f"{ex_rows[0].sample_id},GPTZero,2026-01,0.04,human,0.50,2026-12-08,completed,verified pilot run\n"
        ).encode("utf-8")
        imp_res = import_detector_results_file(db, raw_bytes=imp_csv, filename="gptzero_out.csv")
        assert imp_res["imported_count"] == 1
        assert imp_res["skipped_unmatched"] == 0

        # Re-export detector_testing_dataset.csv and confirm imported score is linked!
        bundle_dir2 = tmp_path / "bundle_out2"
        export_research_dataset_bundle(
            db,
            export_root=bundle_dir2,
            dataset_name="UoN Pilot",
            dataset_version="1.0.0",
            excerpts=ex_rows,
        )
        with (bundle_dir2 / "research_dataset" / "exports" / "detector_testing_dataset.csv").open("r", encoding="utf-8") as fh:
            rows12_after = list(csv.DictReader(fh))
            matched = [r for r in rows12_after if r["sample_id"] == ex_rows[0].sample_id]
            assert len(matched) == 1
            assert matched[0]["detector_name"] == "GPTZero"
            assert matched[0]["ai_score"] == "0.04"
            assert matched[0]["predicted_label"] == "human"

        # Verify anonymized TXT ZIP archive (Section 12)
        anon_zip = tmp_path / "anon_txt.zip"
        export_txt_zip_archive(ex_rows, zip_path=anon_zip, group_by="word_count", anonymize_filenames=True)
        with zipfile.ZipFile(anon_zip) as zf:
            names = zf.namelist()
            assert len(names) == 3
            assert all(n.endswith(".txt") and "Hydrological" not in n for n in names)
    finally:
        db.close()


def test_v3_124_stylometric_features_false_positive_cohens_d_and_cached_dataset_zip(tmp_path: Path):
    from backend.app.services.dataset_service import BUNDLE_ZIP_NAME, ensure_dataset_bundle_zip
    from backend.app.services.stylometrics_service import (
        FEATURE_DIMENSIONS,
        FEATURE_SCHEMA_VERSION,
        STYLOMETRIC_AI_CSV_COLUMNS,
        compute_false_positive_feature_comparison,
        flatten_stylometric_and_ai_columns,
    )

    assert FEATURE_SCHEMA_VERSION == "4.0"
    assert len(STYLOMETRIC_AI_CSV_COLUMNS) == 140
    assert len(FEATURE_DIMENSIONS) == 10

    formal_text = (
        "Furthermore, the implementation of institutional governance frameworks was examined across provincial universities. "
        "Consequently, the administration of financial resources was determined to be significantly associated with sustainability outcomes. "
        "Moreover, the evaluation of methodological consistency indicates that formalization and standardization were established across cohorts. "
        "Therefore, these findings demonstrate that structured institutional intervention plays a crucial role in long-term archival preservation."
    )
    varied_text = (
        "Wait—why did our field interviews diverge so sharply? In 2016, we visited twelve small rural stations across Kisumu and Eldoret! "
        "Most librarians didn't follow the central manual; instead, they improvised handwritten ledgers, patched leaking roofs, and shared USB drives with students. "
        "I observed this firsthand during rainy-season audits. Short notes, quirky abbreviations, and candid margin comments appeared everywhere."
    )

    f_formal = flatten_stylometric_and_ai_columns(extract_linguistic_features(formal_text))
    f_varied = flatten_stylometric_and_ai_columns(extract_linguistic_features(varied_text))

    for col in STYLOMETRIC_AI_CSV_COLUMNS:
        assert col in f_formal and f_formal[col] != ""
        assert col in f_varied and f_varied[col] != ""

    assert f_formal["stylo_heylighen_formality_f"] > f_varied["stylo_heylighen_formality_f"]
    assert f_formal["stylo_nominalization_ratio"] > f_varied["stylo_nominalization_ratio"]
    assert f_formal["stylo_first_person_pronoun_per_1k"] < f_varied["stylo_first_person_pronoun_per_1k"]
    assert f_formal["ling_additive_transition_per_1k"] > f_varied["ling_additive_transition_per_1k"]

    # Verify Cohen's d false-positive feature comparison ranks separating features cleanly
    rows = [
        {"is_false_positive": True, **f_formal},
        {"is_false_positive": True, **{**f_formal, "stylo_heylighen_formality_f": f_formal["stylo_heylighen_formality_f"] + 0.5}},
        {"is_false_positive": False, **f_varied},
        {"is_false_positive": False, **{**f_varied, "stylo_heylighen_formality_f": f_varied["stylo_heylighen_formality_f"] - 0.5}},
    ]
    comp = compute_false_positive_feature_comparison(rows, group_key="is_false_positive")
    assert len(comp) > 20
    assert comp[0]["abs_cohens_d"] >= comp[-1]["abs_cohens_d"]
    assert any(r["feature"] == "stylo_heylighen_formality_f" and r["cohens_d"] > 0 for r in comp)

    # Verify cached dataset ZIP archive builder
    exp_dir = tmp_path / "ds_export"
    (exp_dir / "human_candidates").mkdir(parents=True)
    (exp_dir / "human_candidates" / "combined_dataset.csv").write_text("sample_id,text\nARH-1,Hello world\n", encoding="utf-8")
    (exp_dir / "manifest.json").write_text('{"dataset_name": "test"}', encoding="utf-8")

    z1 = ensure_dataset_bundle_zip(exp_dir)
    assert z1.name == BUNDLE_ZIP_NAME and z1.is_file()
    mtime1 = z1.stat().st_mtime
    z2 = ensure_dataset_bundle_zip(exp_dir)
    assert z2.stat().st_mtime == mtime1  # Cached reuse without re-zipping!
    with zipfile.ZipFile(z1) as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "human_candidates/combined_dataset.csv" in names
        assert BUNDLE_ZIP_NAME not in names
