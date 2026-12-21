from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

import docx
import fitz
import pytest

from backend.app.db.base import Base
from backend.app.db.session import SessionLocal
from backend.app.models.models import (
    AcademicSubmission,
    Author,
    AuthorPseudonymKey,
    DocumentFile,
    HarvestCampaign,
    Institution,
    Repository,
    SubmissionAuthor,
)
from backend.app.services.thesis_bundle_exporter import (
    COMMERCIAL_DETECTOR_TEMPLATE_COLUMNS,
    CORPUS_METADATA_CSV_COLUMNS,
    export_msc_thesis_bundle,
    trim_text_at_sentence_boundary,
)
from backend.app.services.thesis_guardrails import (
    classify_academic_scholarly_submission,
    classify_discipline_stratum,
    classify_doc_type,
    evaluate_dual_date_provenance,
    extract_internal_pdf_year,
    get_or_create_author_pseudonym,
    is_blocked_non_academic_url,
    normalize_base_url,
    resolve_canonical_institution,
    verify_academic_pdf_content,
)
from backend.app.services.view_a_processor import (
    TwoTierDeduplicator,
    compute_view_a_extraction_quality,
    normalize_view_a_text_nondestructive,
    process_pdf_to_view_a,
    save_immutable_view_files,
    scrub_pii_dpa2019,
)
from repository_adapters.custom_web import parse_structured_html_submission


# ---------------------------------------------------------------------------
# (a) Blocking /tenders/, administrative URLs & non-academic PDFs
# ---------------------------------------------------------------------------

def test_a_blocks_non_academic_urls_and_administrative_pdfs():
    junk_urls = [
        "https://www.rongovarsity.ac.ke/tenders/tender-no-ru-2020.pdf",
        "https://www.rongovarsity.ac.ke/service-forms/student-clearance-form.pdf",
        "https://www.rongovarsity.ac.ke/kuccps-downloads/2020-admission-letter.pdf",
        "https://www.rongovarsity.ac.ke/student-downloads/fee-structure-2019.pdf",
        "https://www.rongovarsity.ac.ke/staff-downloads/leave-application.pdf",
        "https://www.rongovarsity.ac.ke/rongo-university-academic-programmes/bsc-brochure.pdf",
        "https://example.ac.ke/vacancies/senior-lecturer-advert.pdf",
        "https://example.ac.ke/procurement/annual-plan.pdf",
    ]
    for u in junk_urls:
        blocked, reason = is_blocked_non_academic_url(u)
        assert blocked is True, f"Expected administrative URL to be blocked: {u}"
        assert reason is not None

    # CustomWeb HTML parser must return None on corporate tender pages even if they link a PDF
    tender_html = """
    <html><head><title>Tender Document RU/01/2019</title></head>
    <body><h1>Invitation to Tender</h1><a href="/tenders/supply-of-stationery.pdf">Download PDF</a></body></html>
    """
    assert parse_structured_html_submission("https://www.rongovarsity.ac.ke/tenders/page", tender_html) is None

    # Post-extraction PDF content classifier must reject tender PDFs and accept scholarly theses
    tender_text = "INVITATION TO TENDER\nPRE-QUALIFICATION OF SUPPLIERS 2019/2020\nBidding Document for Stationery."
    is_acad_junk, _, reason_junk = verify_academic_pdf_content(tender_text, tender_text, has_repo_handle=False)
    assert is_acad_junk is False
    assert "NON_ACADEMIC" in (reason_junk or "")

    thesis_front = (
        "UNIVERSITY OF NAIROBI\nA RESEARCH PROJECT SUBMITTED IN PARTIAL FULFILMENT OF THE REQUIREMENTS "
        "FOR THE AWARD OF THE DEGREE OF MASTER OF SCIENCE\nDECLARATION\nSupervisor: Dr. Jane Doe\nNOVEMBER, 2018\nABSTRACT\n"
    )
    thesis_body = thesis_front + "CHAPTER ONE: INTRODUCTION\nRESEARCH METHODOLOGY\nREFERENCES\nSmith (2015)."
    is_acad_ok, markers, reason_ok = verify_academic_pdf_content(thesis_front, thesis_body, has_repo_handle=False)
    assert is_acad_ok is True
    assert reason_ok is None
    assert len(markers) >= 4

    # Official DSpace handle is accepted
    ok_sub, _ = classify_academic_scholarly_submission(
        url="https://erepository.uonbi.ac.ke/items/abc-123",
        title="Determinants of Financial Inclusion in Kenyan Counties",
        platform_type="dspace_7_8",
        handle="11295/104521",
    )
    assert ok_sub is True


# ---------------------------------------------------------------------------
# (b) Rejecting year >= 2021 and date-conflict (>2 yr / missing) documents
# ---------------------------------------------------------------------------

def test_b_dual_date_provenance_rejects_post_2021_and_date_conflicts():
    # 1. Valid consistent pre-2021 (within 1 year -> VERIFIED_PRE_CUTOFF)
    r_ok = evaluate_dual_date_provenance(repo_year=2018, internal_pdf_year=2018, min_year=2014, max_year=2020)
    assert r_ok.provenance_status == "VERIFIED_PRE_CUTOFF"
    assert r_ok.year_verified == 2018
    assert r_ok.date_conflict_flag is False
    assert r_ok.exclusion_reason is None

    # 2. Valid 2-year gap (2019 repo vs 2017 PDF -> uses min = 2017)
    r_ok2 = evaluate_dual_date_provenance(repo_year=2019, internal_pdf_year=2017, min_year=2014, max_year=2020)
    assert r_ok2.provenance_status == "VERIFIED_PRE_CUTOFF"
    assert r_ok2.year_verified == 2017

    # 3. Post-cutoff in repo metadata (2022) -> EXCLUDED POST_CUTOFF_YEAR
    r_post1 = evaluate_dual_date_provenance(repo_year=2022, internal_pdf_year=2020, min_year=2014, max_year=2020)
    assert r_post1.provenance_status == "POST_CUTOFF_YEAR"
    assert r_post1.exclusion_reason == "POST_CUTOFF_YEAR"

    # 4. Post-cutoff in internal PDF title page (2023) even if repo says 2019 -> EXCLUDED POST_CUTOFF_YEAR
    r_post2 = evaluate_dual_date_provenance(repo_year=2019, internal_pdf_year=2023, min_year=2014, max_year=2020)
    assert r_post2.provenance_status == "POST_CUTOFF_YEAR"
    assert r_post2.exclusion_reason == "POST_CUTOFF_YEAR"

    # 5. Discrepancy > 2 years (2020 vs 2015) -> DATE_CONFLICT_NEEDS_REVIEW
    r_conf = evaluate_dual_date_provenance(repo_year=2020, internal_pdf_year=2015, min_year=2014, max_year=2020)
    assert r_conf.provenance_status == "DATE_CONFLICT_NEEDS_REVIEW"
    assert r_conf.date_conflict_flag is True
    assert r_conf.exclusion_reason == "UNRESOLVED_OR_CONFLICTING_DATE"

    # 6. Missing both dates -> DATE_CONFLICT_NEEDS_REVIEW
    r_miss = evaluate_dual_date_provenance(repo_year=None, internal_pdf_year=None, min_year=2014, max_year=2020)
    assert r_miss.provenance_status == "DATE_CONFLICT_NEEDS_REVIEW"
    assert r_miss.date_conflict_flag is True

    # 7. Legacy pre-2014 (e.g. 1988) -> OUTSIDE_YEAR_COHORT
    r_old = evaluate_dual_date_provenance(repo_year=1988, internal_pdf_year=1988, min_year=2014, max_year=2020)
    assert r_old.provenance_status == "PRE_MIN_YEAR"
    assert r_old.exclusion_reason == "OUTSIDE_YEAR_COHORT"

    # 8. Internal title-page year extractor ignores later references
    front = "UNIVERSITY OF NAIROBI\nMASTER OF SCIENCE THESIS\nNOVEMBER, 2017\nCHAPTER ONE\nREFERENCES\nDoe (2024)."
    yr, snippet = extract_internal_pdf_year(front)
    assert yr == 2017
    assert snippet is not None


# ---------------------------------------------------------------------------
# (c) Canonical institution normalization & discipline/doc_type classification
# ---------------------------------------------------------------------------

def test_c_canonical_institution_normalization_and_covariate_classifiers():
    assert resolve_canonical_institution(base_url="https://erepository.uonbi.ac.ke", fallback_name="DSpace") == "University of Nairobi"
    assert resolve_canonical_institution(base_url="https://su-plus.strathmore.edu", fallback_name="DSpace") == "Strathmore University"
    assert resolve_canonical_institution(handle="11295/99887", fallback_name="UoN IR :") == "University of Nairobi"
    assert resolve_canonical_institution(handle="11071/12345", fallback_name="DSpace") == "Strathmore University"
    assert resolve_canonical_institution(base_url="http://ir-library.egerton.ac.ke", fallback_name="Ir Library") == "Egerton University"
    assert resolve_canonical_institution(base_url="https://repository.rongovarsity.ac.ke") == "Rongo University"
    assert resolve_canonical_institution(base_url="https://repository.maseno.ac.ke") == "Maseno University"
    assert resolve_canonical_institution(base_url="https://ir.jkuat.ac.ke") == "Jomo Kenyatta University of Agriculture and Technology"
    assert resolve_canonical_institution(base_url="https://ir-library.ku.ac.ke") == "Kenyatta University"
    assert normalize_base_url("https://www.erepository.uonbi.ac.ke:443/") == "https://erepository.uonbi.ac.ke"

    # 4-strata discipline classifier
    disc1, conf1 = classify_discipline_stratum(
        community_name="School of Computing and Informatics",
        title="Deep Learning Intrusion Detection for Kenyan Mobile Networks",
    )
    assert disc1 == "Computing & Engineering" and conf1 >= 0.6

    disc2, _ = classify_discipline_stratum(
        community_name="School of Business",
        title="Effect of Corporate Governance on Financial Performance of Commercial Banks in Kenya",
    )
    assert disc2 == "Business & Economics"

    disc3, _ = classify_discipline_stratum(
        community_name="College of Health Sciences",
        title="Epidemiology and Clinical Predictors of Malaria in Western Kenya",
    )
    assert disc3 == "Natural & Health Sciences"

    disc4, _ = classify_discipline_stratum(
        community_name="School of Education",
        title="Influence of Curriculum Implementation on Secondary Schools Pedagogy in Kiambu County",
    )
    assert disc4 == "Humanities, Education & Social Sciences"

    # 3-level degree classifier
    assert classify_doc_type(title_page_text="A THESIS SUBMITTED FOR THE AWARD OF DOCTOR OF PHILOSOPHY (PhD)") == "Doctoral Dissertation"
    assert classify_doc_type(title_page_text="A RESEARCH PROJECT SUBMITTED FOR THE DEGREE OF MASTER OF BUSINESS ADMINISTRATION (MBA)") == "Master's Thesis"
    assert classify_doc_type(title_page_text="AN UNDERGRADUATE RESEARCH PROJECT FOR BACHELOR OF SCIENCE") == "Undergraduate Project"


# ---------------------------------------------------------------------------
# (d) DPA 2019 PII redaction WITHOUT altering punctuation/casing + pseudonymisation
# ---------------------------------------------------------------------------

def test_d_pii_redaction_preserves_stylometric_punctuation_and_casing():
    raw_prose = (
        "This study was conducted by Wanjiku Kamau (Reg. No. P58/45123/2018) under the guidance of Dr. Peter Ochieng.\n"
        "Contact details: wanjiku.kamau@students.uonbi.ac.ke or +254 712 345 678 / 0722-111-222.\n"
        "Candidate's Signature: ______________ Date: 12/11/2018\n\n"
        "However, empirical findings—particularly across rural counties!—demonstrate a nuanced, multi-layered effect; "
        "MOREOVER, original British spelling (e.g., 'organisation', 'analyse', 'programme') MUST remain untouched."
    )
    scrubbed, log = scrub_pii_dpa2019(
        raw_prose,
        author_names=["Kamau, Wanjiku"],
        supervisor_names=["Dr. Peter Ochieng"],
    )
    assert "Wanjiku Kamau" not in scrubbed
    assert "Peter Ochieng" not in scrubbed
    assert "P58/45123/2018" not in scrubbed
    assert "wanjiku.kamau@students.uonbi.ac.ke" not in scrubbed
    assert "+254 712 345 678" not in scrubbed
    assert "0722-111-222" not in scrubbed
    assert "Candidate's Signature" not in scrubbed
    assert log["author_name"] >= 1
    assert log["supervisor_name"] >= 1
    assert log["registration_number"] >= 1
    assert log["email"] == 1
    assert log["kenyan_phone"] >= 2
    assert log["signature_block"] == 1

    # CRITICAL: Surrounding prose punctuation, capitalization, British spelling MUST remain 100% intact!
    assert "However, empirical findings—particularly across rural counties!—demonstrate a nuanced, multi-layered effect;" in scrubbed
    assert "MOREOVER, original British spelling (e.g., 'organisation', 'analyse', 'programme') MUST remain untouched." in scrubbed

    # Non-destructive hyphenation rejoin + NFC
    assert normalize_view_a_text_nondestructive("The methodo-\nlogy was rigorous.") == "The methodology was rigorous."


# ---------------------------------------------------------------------------
# (e) Two-tier SHA-256 + MinHash LSH (datasketch, 128 perm, 5-shingles, 0.80)
# ---------------------------------------------------------------------------

def test_e_two_tier_sha256_and_minhash_lsh_deduplication():
    dedup = TwoTierDeduplicator(num_perm=128, threshold=0.80)
    base_text = " ".join(
        f"Empirical analysis in Kenyan county {i} demonstrates significant institutional variation across public universities and research stations."
        for i in range(1, 35)
    )
    # 1. Original admitted
    dt1, match1, cid1 = dedup.screen_document("doc_1", base_text)
    assert dt1 is None and match1 is None

    # 2. Exact duplicate (whitespace difference only)
    dt2, match2, cid2 = dedup.screen_document("doc_2", "   " + base_text.replace(" ", "  "))
    assert dt2 == "EXACT_DUPLICATE"
    assert match2 == "doc_1"
    assert cid2 and cid2.startswith("EXDUP_")

    # 3. Near duplicate (>90% identical 5-word shingles, minor edits in 1 sentence)
    near_text = base_text.replace("Kenyan county 1 ", "Kenyan county 99 ")
    dt3, match3, cid3 = dedup.screen_document("doc_3", near_text)
    assert dt3 == "NEAR_DUPLICATE"
    assert match3 == "doc_1"
    assert cid3 is not None

    # 4. Distinct text admitted cleanly
    distinct_text = " ".join(
        f"Hydrological groundwater recharge modelling around Lake Naivasha basin observation well {i} revealed seasonal evaporation anomalies."
        for i in range(1, 35)
    )
    dt4, match4, cid4 = dedup.screen_document("doc_4", distinct_text)
    assert dt4 is None and match4 is None


# ---------------------------------------------------------------------------
# (f) End-to-End MSc Thesis Bundle Export Schema & Anonymous DOCX Verification
# ---------------------------------------------------------------------------

def _make_sample_thesis_pdf(path: Path, *, year: int = 2018, title: str = "Financial Inclusion in Kenyan Counties") -> Path:
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_textbox(
        fitz.Rect(72, 72, 540, 720),
        f"UNIVERSITY OF NAIROBI\n\n{title.upper()}\n\nBY JANE WANJIKU MWANGI\nREG. NO. D61/77812/2016\n\n"
        f"A RESEARCH PROJECT SUBMITTED IN PARTIAL FULFILMENT OF THE REQUIREMENTS FOR THE AWARD OF THE DEGREE OF "
        f"MASTER OF BUSINESS ADMINISTRATION (MBA), SCHOOL OF BUSINESS.\n\nNOVEMBER, {year}\n\n"
        f"DECLARATION\nI declare this is my original work. Contact: jane.mwangi@uonbi.ac.ke +254 711 222 333\n"
        f"Supervisor: Dr. Samuel Kiprotich\n",
        fontsize=11,
    )
    # Body pages with >550 genuine academic words
    body_sentences = [
        f"Empirical investigations of Kenyan commercial banks in phase {i} consistently reveal how microfinance adoption, "
        f"regulatory oversight, and mobile money liquidity shape household financial inclusion across devolved counties."
        for i in range(1, 36)
    ]
    p2 = doc.new_page()
    p2.insert_textbox(fitz.Rect(72, 72, 540, 720), "CHAPTER ONE: INTRODUCTION\n\n" + " ".join(body_sentences[:18]), fontsize=10.5)
    p3 = doc.new_page()
    p3.insert_textbox(fitz.Rect(72, 72, 540, 720), "CHAPTER THREE: RESEARCH METHODOLOGY\n\n" + " ".join(body_sentences[18:]), fontsize=10.5)
    p4 = doc.new_page()
    p4.insert_textbox(fitz.Rect(72, 72, 540, 720), "REFERENCES\n\nCentral Bank of Kenya (2017). Annual Supervision Report.", fontsize=10)
    doc.save(str(path))
    doc.close()
    return path


def test_f_msc_thesis_bundle_export_schema_docx_funnel_and_checksums(tmp_path: Path):
    from backend.app.db import session as session_mod

    Base.metadata.create_all(bind=session_mod.engine)
    db = SessionLocal()
    try:
        inst = db.query(Institution).filter(Institution.name == "University of Nairobi").first()
        if not inst:
            inst = Institution(name="University of Nairobi", canonical_name="University of Nairobi", country="KE")
            db.add(inst)
            db.flush()
        repo = Repository(
            institution_id=inst.id,
            institution_canonical="University of Nairobi",
            name="UoN Thesis Test Repo",
            base_url="https://erepository.uonbi.ac.ke",
            normalized_base_url="https://erepository.uonbi.ac.ke",
            entry_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            platform_type="dspace_7_8",
        )
        db.add(repo)
        db.flush()

        # 1. Valid pre-2021 INCLUDED thesis
        pdf_ok = _make_sample_thesis_pdf(tmp_path / "uon_2018_mba.pdf", year=2018)
        va = process_pdf_to_view_a(
            pdf_ok,
            detected_format="pdf",
            author_names=["Jane Wanjiku Mwangi"],
            supervisor_names=["Dr. Samuel Kiprotich"],
        )
        assert va.word_count >= 500
        assert va.extraction_quality >= 0.75
        assert va.language == "en"
        raw_p, va_p = save_immutable_view_files(tmp_path / "corpus", "DOC_OK", raw_full_text=va.raw_full_text, view_a_text=va.view_a_text)

        pseudo = get_or_create_author_pseudonym(db, "Jane Wanjiku Mwangi", doc_id_fallback="1")
        assert pseudo.startswith("AUTH_")
        assert db.query(AuthorPseudonymKey).filter(AuthorPseudonymKey.author_id == pseudo).count() == 1

        sub_ok = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"uon-{tmp_path.name}-ok",
            handle="11295/991001",
            title="Financial Inclusion in Kenyan Counties",
            discipline_stratum="Business & Economics",
            discipline_confidence=0.92,
            doc_type_normalized="Master's Thesis",
            author_pseudonym_id=pseudo,
            repo_year=2018,
            internal_pdf_year=2018,
            year_verified=2018,
            date_conflict_flag=False,
            provenance_status="VERIFIED_PRE_CUTOFF",
            is_academic_scholarly=True,
            language="en",
            submission_url="https://erepository.uonbi.ac.ke/handle/11295/991001",
            license_name="CC-BY-4.0",
        )
        db.add(sub_ok)
        db.flush()
        df_ok = DocumentFile(
            submission_id=sub_ok.id,
            repository_id=repo.id,
            original_filename=pdf_ok.name,
            download_url="https://erepository.uonbi.ac.ke/bitstreams/1/content",
            detected_format="pdf",
            download_status="completed",
            local_path=str(pdf_ok),
            extracted_text_path=str(raw_p),
            view_a_path=str(va_p),
            view_a_word_count=va.word_count,
            view_a_sentence_count=va.sentence_count,
            extraction_quality_score=va.extraction_quality,
            detected_language="en",
            body_sha256=va.body_sha256,
            eligibility_status="INCLUDED",
        )
        db.add(df_ok)

        # 2. Excluded post-cutoff 2023 thesis (must appear in corpus_metadata.csv, NOT validated_corpus_manifest.csv)
        sub_post = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"uon-{tmp_path.name}-post",
            handle="11295/991002",
            title="Post-AI Thesis 2023",
            discipline_stratum="Computing & Engineering",
            doc_type_normalized="Master's Thesis",
            author_pseudonym_id="AUTH_POST20230001",
            repo_year=2023,
            year_verified=2023,
            provenance_status="POST_CUTOFF_YEAR",
            is_academic_scholarly=True,
            submission_url="https://erepository.uonbi.ac.ke/handle/11295/991002",
        )
        db.add(sub_post)
        db.flush()
        df_post = DocumentFile(
            submission_id=sub_post.id,
            repository_id=repo.id,
            original_filename="post_2023.pdf",
            download_url="https://erepository.uonbi.ac.ke/bitstreams/2/content",
            detected_format="pdf",
            download_status="skipped_ineligible",
            eligibility_status="EXCLUDED",
            exclusion_reason="POST_CUTOFF_YEAR",
        )
        db.add(df_post)
        db.commit()

        exp_dir = tmp_path / "msc_bundle"
        res = export_msc_thesis_bundle(
            db,
            export_dir=exp_dir,
            repository_ids=[repo.id],
            upload_word_cap=300,
            upload_batch_size=25,
        )
        assert res["total_discovered"] == 2
        assert res["total_included"] == 1
        assert res["total_excluded"] == 1

        # 1. corpus_metadata.csv (22 exact cols, 2 rows, zero raw author names!)
        with (exp_dir / "corpus_metadata.csv").open("r", encoding="utf-8") as fh:
            r_all = csv.DictReader(fh)
            assert r_all.fieldnames == CORPUS_METADATA_CSV_COLUMNS
            rows_all = list(r_all)
            assert len(rows_all) == 2
            assert all("Jane Wanjiku" not in json.dumps(r) for r in rows_all)
            assert rows_all[0]["institution"] == "University of Nairobi"
            assert rows_all[0]["author_id"].startswith("AUTH_")

        # 2. validated_corpus_manifest.csv (INCLUDED only = 1 row)
        with (exp_dir / "validated_corpus_manifest.csv").open("r", encoding="utf-8") as fh:
            r_inc = csv.DictReader(fh)
            assert r_inc.fieldnames == CORPUS_METADATA_CSV_COLUMNS
            rows_inc = list(r_inc)
            assert len(rows_inc) == 1
            assert rows_inc[0]["doc_id"] == "KE_DOC_0001"
            assert rows_inc[0]["eligibility_status"] == "INCLUDED"

        # 3. screening_funnel.json & table4_1_screening_summary.csv
        funnel = json.loads((exp_dir / "screening_funnel.json").read_text(encoding="utf-8"))
        assert funnel["funnel_counts"]["total_discovered"] == 2
        assert funnel["funnel_counts"]["excluded_post_cutoff"] == 1
        assert funnel["funnel_counts"]["final_admitted_n"] == 1
        assert (exp_dir / "table4_1_screening_summary.csv").is_file()

        # 4. View A surface text + anonymous DOCX + batch ZIP
        assert (exp_dir / "views" / "view_a_surface" / "KE_DOC_0001.txt").is_file()
        docx_file = exp_dir / "upload_batches" / "turnitin_drillbit_docx" / "KE_DOC_0001.docx"
        assert docx_file.is_file()
        d_obj = docx.Document(str(docx_file))
        assert d_obj.core_properties.author == ""
        docx_text = "\n".join(p.text for p in d_obj.paragraphs)
        assert "Jane Wanjiku" not in docx_text
        assert len(docx_text.split()) <= 360  # cleanly trimmed at sentence boundary near 300 words

        # 5. commercial_detector_results_template.csv (exact 20 columns, empty detector fields!)
        with (exp_dir / "commercial_detector_results_template.csv").open("r", encoding="utf-8") as fh:
            r_tpl = csv.DictReader(fh)
            assert r_tpl.fieldnames == COMMERCIAL_DETECTOR_TEMPLATE_COLUMNS
            tpl_rows = list(r_tpl)
            assert len(tpl_rows) == 1
            assert tpl_rows[0]["doc_id"] == "KE_DOC_0001"
            assert tpl_rows[0]["turnitin_ai_pct"] == ""
            assert tpl_rows[0]["drillbit_ai_pct"] == ""
            assert tpl_rows[0]["gptzero_ai_prob"] == ""
            assert tpl_rows[0]["copyleaks_ai_prob"] == ""

        # 6. manifest_checksums.sha256 & cached streaming ZIP bundle
        sha_txt = (exp_dir / "manifest_checksums.sha256").read_text(encoding="utf-8")
        assert "corpus_metadata.csv" in sha_txt
        assert "validated_corpus_manifest.csv" in sha_txt
        assert "views/view_a_surface/KE_DOC_0001.txt" in sha_txt
        with zipfile.ZipFile(res["bundle_zip_path"]) as zf:
            znames = set(zf.namelist())
            assert "corpus_metadata.csv" in znames
            assert "validated_corpus_manifest.csv" in znames
            assert "screening_funnel.json" in znames
            assert "commercial_detector_results_template.csv" in znames
            assert "upload_batches/turnitin_drillbit_docx/KE_DOC_0001.docx" in znames
    finally:
        db.close()


def test_g_docx_xml_control_char_sanitization_preserves_surface_prose(tmp_path: Path):
    """Real university PDFs often contain form-feeds (\\x0c) or NUL (\\x00) bytes;
    DOCX export must strip XML-illegal control chars without altering punctuation or casing."""
    from backend.app.services.thesis_bundle_exporter import write_anonymous_upload_docx

    noisy = "Chapter Two:\x00 Empirical Findings.\x0c\n\nKenya's SMEs (2014–2020) achieved 87.5% growth;\x0b however, gaps remain!"
    out_docx = tmp_path / "clean_upload.docx"
    write_anonymous_upload_docx(out_docx, noisy)

    d = docx.Document(str(out_docx))
    joined = "\n\n".join(p.text for p in d.paragraphs)
    assert "Chapter Two: Empirical Findings." in joined
    assert "Kenya's SMEs (2014–2020) achieved 87.5% growth; however, gaps remain!" in joined
    assert "\x00" not in joined and "\x0c" not in joined and "\x0b" not in joined
