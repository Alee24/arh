from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import docx
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models.models import (
    AcademicSubmission,
    DocumentFile,
    HarvestCampaign,
    Repository,
)
from backend.app.services.thesis_guardrails import (
    THESIS_DISCIPLINES,
    THESIS_DOC_TYPES,
    compute_author_pseudonym_id,
    resolve_canonical_institution,
)
from backend.app.services.view_a_processor import WORD_RE, SENTENCE_SPLIT_RE

logger = logging.getLogger(__name__)

# Exact 22-column corpus_metadata.csv & validated_corpus_manifest.csv schema (Section 2.D.1 & 2.D.2)
CORPUS_METADATA_CSV_COLUMNS: List[str] = [
    "doc_id",
    "author_id",
    "institution",
    "discipline",
    "doc_type",
    "year_verified",
    "repo_year",
    "internal_pdf_year",
    "date_conflict_flag",
    "provenance_source",
    "license_name",
    "language",
    "word_count",
    "sentence_count",
    "extraction_quality",
    "ocr_used",
    "sha256_checksum",
    "near_dup_cluster_id",
    "eligibility_status",
    "exclusion_reason",
    "local_raw_path",
    "view_a_path",
]

# Exact 20-column commercial_detector_results_template.csv schema (Section 2.D.6)
COMMERCIAL_DETECTOR_TEMPLATE_COLUMNS: List[str] = [
    "doc_id",
    "institution",
    "discipline",
    "doc_type",
    "year_verified",
    "word_count",
    "turnitin_ai_pct",
    "turnitin_flag",
    "turnitin_version_date",
    "drillbit_ai_pct",
    "drillbit_flag",
    "drillbit_version_date",
    "gptzero_ai_prob",
    "gptzero_flag",
    "gptzero_version_date",
    "copyleaks_ai_prob",
    "copyleaks_flag",
    "copyleaks_version_date",
    "status",
    "notes",
]

THESIS_BUNDLE_ZIP_NAME = "_msc_thesis_bundle.zip"


def format_thesis_doc_id(seq_num: int) -> str:
    return f"KE_DOC_{seq_num:04d}"


def trim_text_at_sentence_boundary(text: str, max_words: Optional[int]) -> str:
    """Optionally trim View A prose cleanly at a complete sentence boundary without cutting mid-sentence."""
    raw = (text or "").strip()
    if not max_words or max_words <= 0:
        return raw
    words = WORD_RE.findall(raw)
    if len(words) <= max_words:
        return raw

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", raw) if p.strip()]
    out_paras: List[str] = []
    running_words = 0

    for para in paragraphs:
        p_words = len(WORD_RE.findall(para))
        if running_words + p_words <= max_words:
            out_paras.append(para)
            running_words += p_words
            continue
        # Split paragraph into complete sentences and add until cap
        sents = [s.strip() for s in SENTENCE_SPLIT_RE.split(para) if s.strip()]
        partial: List[str] = []
        for s in sents:
            sw = len(WORD_RE.findall(s))
            if running_words + sw <= max_words or not (out_paras or partial):
                partial.append(s)
                running_words += sw
            else:
                break
        if partial:
            out_paras.append(" ".join(partial))
        break

    return "\n\n".join(out_paras).strip()


_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")


def write_anonymous_upload_docx(docx_path: Path, body_text: str) -> None:
    """Write a clean, anonymous Word (.docx) file containing ONLY scrubbed View A body prose
    (no author names, metadata properties, titles, or application comments) for Turnitin/DrillBit."""
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    d = docx.Document()
    # Wipe default python-docx core properties so zero identifying metadata leaks into Turnitin/DrillBit
    d.core_properties.author = ""
    d.core_properties.title = ""
    d.core_properties.subject = ""
    d.core_properties.comments = ""
    d.core_properties.keywords = ""

    clean_body = _XML_ILLEGAL_CTRL_RE.sub("", (body_text or "").strip())
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", clean_body) if p.strip()]
    for para in paragraphs:
        d.add_paragraph(para)
    d.save(str(docx_path))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_csv(path: Path, columns: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _categorize_exclusion_stage(exclusion_reason: Optional[str]) -> str:
    reason = (exclusion_reason or "").upper()
    if not reason:
        return "other_excluded"
    if "NON_ACADEMIC" in reason:
        return "excluded_non_academic"
    if "POST_CUTOFF" in reason or "OUTSIDE_YEAR" in reason or "PRE_MIN_YEAR" in reason:
        return "excluded_post_cutoff"
    if "DATE" in reason or "CONFLICT" in reason or "UNRESOLVED" in reason:
        return "excluded_unresolved_or_conflicting_date"
    if "LANG" in reason or "ENGLISH" in reason:
        return "excluded_non_english"
    if "DOWNLOAD" in reason or "MISSING_FILE" in reason or "HTTP" in reason or "CORRUPT" in reason:
        return "excluded_download_failed"
    if "QUALITY" in reason or "OCR" in reason or "SCAN" in reason:
        return "excluded_low_quality_or_ocr"
    if "SHORT" in reason or "WORD" in reason:
        return "excluded_short_body"
    if "EXACT_DUP" in reason:
        return "excluded_exact_duplicate"
    if "NEAR_DUP" in reason or "DUPLICATE" in reason:
        return "excluded_near_duplicate"
    if "QUOTA" in reason or "CAP" in reason:
        return "excluded_quota_or_cap_full"
    return "other_excluded"


def build_screening_funnel_and_crosstabs(
    metadata_rows: Sequence[Dict[str, Any]],
    *,
    min_year: int = 2014,
    max_year: int = 2020,
    min_body_words: int = 500,
    min_extraction_quality: float = 0.75,
) -> Dict[str, Any]:
    """Compute exact Chapter 4 Table 4.1 screening funnel counts and cross-tab breakdowns."""
    total_discovered = len(metadata_rows)
    stage_counts: Counter[str] = Counter()
    included_rows: List[Dict[str, Any]] = []

    for r in metadata_rows:
        if r.get("eligibility_status") == "INCLUDED":
            included_rows.append(r)
        else:
            stage = _categorize_exclusion_stage(r.get("exclusion_reason"))
            stage_counts[stage] += 1

    ordered_stages = [
        ("total_discovered", "Total Discovered Records", total_discovered),
        ("excluded_non_academic", "Excluded: Non-Academic / Administrative Junk", stage_counts["excluded_non_academic"]),
        ("excluded_post_cutoff", f"Excluded: Outside Date Cohort (>{max_year} or <{min_year})", stage_counts["excluded_post_cutoff"]),
        ("excluded_unresolved_or_conflicting_date", "Excluded: Unresolved or Conflicting Date (>2 yr)", stage_counts["excluded_unresolved_or_conflicting_date"]),
        ("excluded_non_english", "Excluded: Non-English Language", stage_counts["excluded_non_english"]),
        ("excluded_download_failed", "Excluded: Download Failed / Unreadable File", stage_counts["excluded_download_failed"]),
        ("excluded_low_quality_or_ocr", f"Excluded: Low Extraction Quality (<{min_extraction_quality:.2f}) / Scanned OCR", stage_counts["excluded_low_quality_or_ocr"]),
        ("excluded_short_body", f"Excluded: Short Body Prose (<{min_body_words} words)", stage_counts["excluded_short_body"]),
        ("excluded_exact_duplicate", "Excluded: Exact Duplicate (SHA-256)", stage_counts["excluded_exact_duplicate"]),
        ("excluded_near_duplicate", "Excluded: Near Duplicate (MinHash LSH >= 0.80)", stage_counts["excluded_near_duplicate"]),
        ("excluded_quota_or_cap_full", "Excluded: Stratified Quota / Institution Cap Full", stage_counts["excluded_quota_or_cap_full"]),
        ("other_excluded", "Excluded: Other / Pending Review", stage_counts["other_excluded"]),
        ("final_admitted_n", "Final Admitted Corpus (INCLUDED N)", len(included_rows)),
    ]

    by_institution = Counter(r.get("institution") or "Unknown" for r in included_rows)
    by_discipline = Counter(r.get("discipline") or "Unassigned" for r in included_rows)
    by_doc_type = Counter(r.get("doc_type") or "Unknown" for r in included_rows)
    by_year = Counter(str(r.get("year_verified") or "Unknown") for r in included_rows)

    # Full 4-way cross-tab (Institution x Discipline x Degree Level x Year) for Table 4.1
    crosstab_counter: Counter[Tuple[str, str, str, str]] = Counter()
    for r in included_rows:
        crosstab_counter[
            (
                str(r.get("institution") or "Unknown"),
                str(r.get("discipline") or "Unassigned"),
                str(r.get("doc_type") or "Unknown"),
                str(r.get("year_verified") or "Unknown"),
            )
        ] += 1

    crosstab_rows = [
        {
            "institution": inst,
            "discipline": disc,
            "doc_type": dt,
            "year_verified": yr,
            "admitted_count": cnt,
        }
        for (inst, disc, dt, yr), cnt in sorted(crosstab_counter.items())
    ]

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "criteria": {
            "min_year": min_year,
            "max_year": max_year,
            "min_body_words": min_body_words,
            "min_extraction_quality": min_extraction_quality,
            "language": "en",
            "minhash_lsh_threshold": 0.80,
            "minhash_permutations": 128,
            "shingle_size": 5,
        },
        "funnel_counts": {k: v for k, _, v in ordered_stages},
        "funnel_stages": [{"stage_key": k, "stage_label": lbl, "count": v} for k, lbl, v in ordered_stages],
        "breakdowns": {
            "by_institution": dict(by_institution.most_common()),
            "by_discipline": {d: by_discipline.get(d, 0) for d in list(THESIS_DISCIPLINES) + (["Unassigned"] if by_discipline.get("Unassigned") else [])},
            "by_doc_type": {dt: by_doc_type.get(dt, 0) for dt in THESIS_DOC_TYPES},
            "by_year": dict(sorted(by_year.items())),
        },
        "crosstab_institution_discipline_doctype_year": crosstab_rows,
    }


def export_msc_thesis_bundle(
    db: Session,
    *,
    export_dir: Path,
    campaign: Optional[HarvestCampaign] = None,
    repository_ids: Optional[List[int]] = None,
    document_file_ids: Optional[List[int]] = None,
    min_year: int = 2014,
    max_year: int = 2020,
    min_body_words: int = 500,
    min_extraction_quality: float = 0.75,
    upload_word_cap: Optional[int] = 6000,
    upload_batch_size: int = 25,
) -> Dict[str, Any]:
    """One-Click 'MSc Thesis Bundle (Turnitin/DrillBit + Pipeline Ready)' exporter (Section 2.D):
    Produces:
      1. corpus_metadata.csv (ALL discovered records, 22 exact columns)
      2. validated_corpus_manifest.csv (INCLUDED records only, 22 exact columns)
      3. screening_funnel.json & table4_1_screening_summary.csv
      4. views/view_a_surface/{doc_id}.txt
      5. upload_batches/turnitin_drillbit_docx/{doc_id}.docx & upload_batches/plain_txt/{doc_id}.txt
         + grouped zip archives of upload_batch_size (25-50) files
      6. commercial_detector_results_template.csv (20 exact columns)
      7. manifest_checksums.sha256
      8. _msc_thesis_bundle.zip (cached streaming ZIP of the entire bundle)
    """
    export_dir = export_dir.resolve()
    export_dir.mkdir(parents=True, exist_ok=True)
    view_a_out_dir = export_dir / "views" / "view_a_surface"
    docx_out_dir = export_dir / "upload_batches" / "turnitin_drillbit_docx"
    txt_out_dir = export_dir / "upload_batches" / "plain_txt"
    view_a_out_dir.mkdir(parents=True, exist_ok=True)
    docx_out_dir.mkdir(parents=True, exist_ok=True)
    txt_out_dir.mkdir(parents=True, exist_ok=True)

    repo_filter = list(repository_ids or (campaign.repository_ids if campaign else []) or [])

    q = db.query(DocumentFile).join(AcademicSubmission, AcademicSubmission.id == DocumentFile.submission_id)
    if document_file_ids:
        q = q.filter(DocumentFile.id.in_(document_file_ids))
    elif repo_filter:
        q = q.filter(DocumentFile.repository_id.in_(repo_filter))
    q = q.filter(DocumentFile.is_supplementary == False)  # noqa: E712

    doc_files = q.order_by(DocumentFile.id.asc()).all()

    metadata_rows: List[Dict[str, Any]] = []
    included_rows: List[Dict[str, Any]] = []
    detector_template_rows: List[Dict[str, Any]] = []
    exported_docx_files: List[Path] = []
    exported_txt_files: List[Path] = []
    checksum_targets: List[Path] = []

    included_seq = 0
    excluded_seq = 0

    for df in doc_files:
        sub: AcademicSubmission = df.submission
        repo: Optional[Repository] = sub.repository if sub else None
        inst_canon = (
            (repo.institution_canonical if repo and repo.institution_canonical else None)
            or resolve_canonical_institution(
                base_url=repo.base_url if repo else None,
                handle=sub.handle if sub else None,
                fallback_name=repo.institution.name if (repo and repo.institution) else None,
            )
        )
        elig = (df.eligibility_status or "").upper()
        excl_reason = df.exclusion_reason or ""

        # If a legacy DocumentFile hasn't been screened yet, classify conservatively without crashing
        if elig not in {"INCLUDED", "EXCLUDED"}:
            if sub and sub.is_academic_scholarly is False:
                elig = "EXCLUDED"
                excl_reason = excl_reason or (sub.non_academic_reason or "NON_ACADEMIC_SUBMISSION")
            elif not df.local_path or not Path(df.local_path).is_file():
                elig = "EXCLUDED"
                excl_reason = excl_reason or "DOWNLOAD_FAILED_MISSING_LOCAL_PATH"
            elif sub and sub.provenance_status == "POST_CUTOFF_YEAR":
                elig = "EXCLUDED"
                excl_reason = excl_reason or "POST_CUTOFF_YEAR"
            elif sub and sub.provenance_status == "DATE_CONFLICT_NEEDS_REVIEW":
                elig = "EXCLUDED"
                excl_reason = excl_reason or "UNRESOLVED_OR_CONFLICTING_DATE"
            elif df.view_a_path and Path(df.view_a_path).is_file() and (df.view_a_word_count or 0) >= min_body_words and (df.extraction_quality_score or 0.0) >= min_extraction_quality:
                elig = "INCLUDED"
                excl_reason = ""
            else:
                elig = "EXCLUDED"
                excl_reason = excl_reason or "NOT_YET_SCREENED_FOR_THESIS_CORPUS"

        if elig == "INCLUDED":
            included_seq += 1
            doc_id_str = format_thesis_doc_id(included_seq)
        else:
            excluded_seq += 1
            doc_id_str = f"KE_EXCL_{excluded_seq:04d}"

        author_id = (sub.author_pseudonym_id if sub and sub.author_pseudonym_id else None) or compute_author_pseudonym_id(None, doc_id_fallback=doc_id_str)
        discipline = (sub.discipline_stratum if sub and sub.discipline_stratum else None) or (sub.academic_discipline if sub and sub.academic_discipline else "Unassigned")
        doc_type = (sub.doc_type_normalized if sub and sub.doc_type_normalized else None) or (sub.document_type if sub and sub.document_type else "Master's Thesis")
        prov_src = (
            (f"hdl:{sub.handle}" if sub and sub.handle else None)
            or (sub.persistent_id if sub and sub.persistent_id else None)
            or (sub.submission_url if sub else "")
        )

        rel_view_a = ""
        if elig == "INCLUDED" and df.view_a_path and Path(df.view_a_path).is_file():
            view_a_text = Path(df.view_a_path).read_text(encoding="utf-8", errors="replace").strip()
            out_va = view_a_out_dir / f"{doc_id_str}.txt"
            out_va.write_text(view_a_text + "\n", encoding="utf-8")
            rel_view_a = out_va.relative_to(export_dir).as_posix()
            checksum_targets.append(out_va)

            # Ready-to-upload trimmed or full-text anonymous .docx and .txt
            upload_text = trim_text_at_sentence_boundary(view_a_text, upload_word_cap)
            out_docx = docx_out_dir / f"{doc_id_str}.docx"
            out_txt = txt_out_dir / f"{doc_id_str}.txt"
            write_anonymous_upload_docx(out_docx, upload_text)
            out_txt.write_text(upload_text + "\n", encoding="utf-8")
            exported_docx_files.append(out_docx)
            exported_txt_files.append(out_txt)
        elif df.view_a_path:
            rel_view_a = str(df.view_a_path)

        row = {
            "doc_id": doc_id_str,
            "author_id": author_id,
            "institution": inst_canon,
            "discipline": discipline,
            "doc_type": doc_type,
            "year_verified": sub.year_verified if (sub and sub.year_verified is not None) else "",
            "repo_year": sub.repo_year if (sub and sub.repo_year is not None) else "",
            "internal_pdf_year": sub.internal_pdf_year if (sub and sub.internal_pdf_year is not None) else "",
            "date_conflict_flag": bool(sub.date_conflict_flag) if sub else False,
            "provenance_source": prov_src,
            "license_name": (sub.license_name or "Open Access / Institutional Repository") if sub else "",
            "language": (df.detected_language or (sub.language if sub else "") or ""),
            "word_count": df.view_a_word_count if df.view_a_word_count is not None else (df.word_count or 0),
            "sentence_count": df.view_a_sentence_count if df.view_a_sentence_count is not None else 0,
            "extraction_quality": round(float(df.extraction_quality_score), 4) if df.extraction_quality_score is not None else "",
            "ocr_used": bool(df.used_ocr),
            "sha256_checksum": df.body_sha256 or df.sha256_checksum or "",
            "near_dup_cluster_id": df.near_dup_cluster_id or "",
            "eligibility_status": elig,
            "exclusion_reason": excl_reason,
            "local_raw_path": df.local_path or "",
            "view_a_path": rel_view_a,
        }
        metadata_rows.append(row)
        if elig == "INCLUDED":
            included_rows.append(row)
            detector_template_rows.append(
                {
                    "doc_id": doc_id_str,
                    "institution": inst_canon,
                    "discipline": discipline,
                    "doc_type": doc_type,
                    "year_verified": row["year_verified"],
                    "word_count": row["word_count"],
                    "turnitin_ai_pct": "",
                    "turnitin_flag": "",
                    "turnitin_version_date": "",
                    "drillbit_ai_pct": "",
                    "drillbit_flag": "",
                    "drillbit_version_date": "",
                    "gptzero_ai_prob": "",
                    "gptzero_flag": "",
                    "gptzero_version_date": "",
                    "copyleaks_ai_prob": "",
                    "copyleaks_flag": "",
                    "copyleaks_version_date": "pending",
                    "status": "pending",
                    "notes": "",
                }
            )

    # Fix: keep copyleaks_version_date strictly empty!
    for tr in detector_template_rows:
        tr["copyleaks_version_date"] = ""

    # 1. corpus_metadata.csv (ALL discovered records)
    p_corpus_meta = export_dir / "corpus_metadata.csv"
    _write_csv(p_corpus_meta, CORPUS_METADATA_CSV_COLUMNS, metadata_rows)
    checksum_targets.append(p_corpus_meta)

    # 2. validated_corpus_manifest.csv (INCLUDED records only)
    p_validated = export_dir / "validated_corpus_manifest.csv"
    _write_csv(p_validated, CORPUS_METADATA_CSV_COLUMNS, included_rows)
    checksum_targets.append(p_validated)

    # 3. screening_funnel.json & table4_1_screening_summary.csv
    funnel = build_screening_funnel_and_crosstabs(
        metadata_rows,
        min_year=min_year,
        max_year=max_year,
        min_body_words=min_body_words,
        min_extraction_quality=min_extraction_quality,
    )
    p_funnel = export_dir / "screening_funnel.json"
    p_funnel.write_text(json.dumps(funnel, indent=2, ensure_ascii=False), encoding="utf-8")
    checksum_targets.append(p_funnel)

    p_table41 = export_dir / "table4_1_screening_summary.csv"
    table41_rows: List[Dict[str, Any]] = []
    for st in funnel["funnel_stages"]:
        table41_rows.append(
            {
                "section": "screening_funnel",
                "category": st["stage_key"],
                "label": st["stage_label"],
                "institution": "",
                "discipline": "",
                "doc_type": "",
                "year_verified": "",
                "count": st["count"],
            }
        )
    for ct in funnel["crosstab_institution_discipline_doctype_year"]:
        table41_rows.append(
            {
                "section": "admitted_crosstab",
                "category": "institution_x_discipline_x_doctype_x_year",
                "label": f"{ct['institution']} | {ct['discipline']} | {ct['doc_type']} | {ct['year_verified']}",
                "institution": ct["institution"],
                "discipline": ct["discipline"],
                "doc_type": ct["doc_type"],
                "year_verified": ct["year_verified"],
                "count": ct["admitted_count"],
            }
        )
    _write_csv(
        p_table41,
        ["section", "category", "label", "institution", "discipline", "doc_type", "year_verified", "count"],
        table41_rows,
    )
    checksum_targets.append(p_table41)

    # 4. commercial_detector_results_template.csv
    p_template = export_dir / "commercial_detector_results_template.csv"
    _write_csv(p_template, COMMERCIAL_DETECTOR_TEMPLATE_COLUMNS, detector_template_rows)
    checksum_targets.append(p_template)

    # 5. Grouped ZIP upload batches (25–50 files per batch) for Turnitin/DrillBit/GPTZero/Copyleaks
    batch_sz = max(5, min(int(upload_batch_size or 25), 50))
    batch_zips: List[str] = []
    batches_root = export_dir / "upload_batches"
    for b_idx in range(0, len(exported_docx_files), batch_sz):
        batch_num = (b_idx // batch_sz) + 1
        chunk_docx = exported_docx_files[b_idx : b_idx + batch_sz]
        chunk_txt = exported_txt_files[b_idx : b_idx + batch_sz]
        bz_docx = batches_root / f"turnitin_drillbit_docx_batch_{batch_num:02d}.zip"
        with zipfile.ZipFile(bz_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in chunk_docx:
                zf.write(fp, arcname=fp.name)
        batch_zips.append(bz_docx.relative_to(export_dir).as_posix())

        bz_txt = batches_root / f"plain_txt_batch_{batch_num:02d}.zip"
        with zipfile.ZipFile(bz_txt, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in chunk_txt:
                zf.write(fp, arcname=fp.name)
        batch_zips.append(bz_txt.relative_to(export_dir).as_posix())

    # 6. manifest_checksums.sha256 (Appendix XIV reproducibility)
    p_sha = export_dir / "manifest_checksums.sha256"
    sha_lines: List[str] = []
    for fp in sorted(set(checksum_targets), key=lambda x: x.relative_to(export_dir).as_posix()):
        if fp.is_file():
            sha_lines.append(f"{_sha256_file(fp)}  {fp.relative_to(export_dir).as_posix()}")
    p_sha.write_text("\n".join(sha_lines) + ("\n" if sha_lines else ""), encoding="utf-8")

    # 7. Pre-build cached streaming ZIP of the entire MSc Thesis Bundle on disk
    bundle_zip = export_dir / THESIS_BUNDLE_ZIP_NAME
    tmp_zip = export_dir / f".tmp_thesis_{uuid.uuid4().hex[:8]}.zip"
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as zf:
            for fp in sorted(export_dir.rglob("*")):
                if not fp.is_file():
                    continue
                if fp.name == THESIS_BUNDLE_ZIP_NAME or fp.name.startswith(".tmp_thesis_"):
                    continue
                arc = fp.relative_to(export_dir).as_posix()
                comp = zipfile.ZIP_STORED if fp.suffix.lower() in {".zip", ".docx"} else zipfile.ZIP_DEFLATED
                zf.write(fp, arcname=arc, compress_type=comp)
        os.replace(tmp_zip, bundle_zip)
    finally:
        if tmp_zip.exists():
            tmp_zip.unlink(missing_ok=True)

    return {
        "export_dir": str(export_dir),
        "bundle_zip_path": str(bundle_zip),
        "bundle_zip_size_bytes": int(bundle_zip.stat().st_size),
        "total_discovered": len(metadata_rows),
        "total_included": len(included_rows),
        "total_excluded": len(metadata_rows) - len(included_rows),
        "upload_batch_zips": batch_zips,
        "screening_funnel": funnel,
    }
