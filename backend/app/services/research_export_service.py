from __future__ import annotations

import csv
import hashlib
import io
import json
import platform
import shutil
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.security import sanitize_path_segment
from backend.app.models.models import (
    AcademicSubmission,
    DetectorResult,
    DocumentFile,
    ExtractedExcerpt,
    Institution,
    Repository,
)
from backend.app.services.content_exclusion import DEFAULT_EXCLUSION_CONFIG
from backend.app.services.discovery_service import get_submission_dates_map
from backend.app.services.excerpt_engine import TOKENIZATION_RULE_DOC
from backend.app.services.quality_dedup_service import DEFAULT_QUALITY_THRESHOLDS

# Exact 38-column CSV schema specified in Section 11
RESEARCH_CSV_COLUMNS: List[str] = [
    "sample_id",
    "document_id",
    "parent_passage_id",
    "document_title",
    "institution",
    "country",
    "academic_discipline",
    "document_type",
    "publication_date",
    "accession_date",
    "availability_date",
    "date_precision",
    "date_source",
    "repository_url",
    "document_url",
    "source_file_url",
    "source_file_sha256",
    "academic_section",
    "start_page",
    "end_page",
    "start_word_offset",
    "end_word_offset",
    "target_word_count",
    "actual_word_count",
    "text",
    "text_file_path",
    "language",
    "extraction_strategy",
    "extraction_seed",
    "extraction_method",
    "quality_score",
    "ocr_used",
    "duplicate_group_id",
    "license",
    "rights_status",
    "authorship_label",
    "verification_status",
    "extraction_date",
]

# Exact 14-column AI detector testing CSV schema specified in Section 12
DETECTOR_TESTING_CSV_COLUMNS: List[str] = [
    "sample_id",
    "document_id",
    "word_count",
    "text",
    "reference_label",
    "verification_status",
    "detector_name",
    "detector_version",
    "ai_score",
    "predicted_label",
    "classification_threshold",
    "detection_date",
    "detection_status",
    "notes",
]

DOCUMENT_METADATA_CSV_COLUMNS: List[str] = [
    "document_id",
    "document_code",
    "document_title",
    "institution",
    "country",
    "academic_discipline",
    "document_type",
    "publication_date",
    "accession_date",
    "availability_date",
    "date_precision",
    "date_source",
    "repository_url",
    "document_url",
    "source_file_url",
    "source_file_sha256",
    "original_filename",
    "detected_format",
    "page_count",
    "eligible_body_words",
    "excerpts_extracted",
    "license",
    "rights_status",
    "authorship_label",
    "original_retained",
]


def format_document_code(document_file_id: int) -> str:
    return f"DOC{int(document_file_id):06d}"


def _resolve_doc_provenance(ex: ExtractedExcerpt) -> Dict[str, Any]:
    sub: Optional[AcademicSubmission] = ex.submission
    df: Optional[DocumentFile] = ex.document_file
    repo: Optional[Repository] = ex.repository or (sub.repository if sub else None)
    inst: Optional[Institution] = repo.institution if repo else None

    dates_map = get_submission_dates_map(sub) if sub else {}
    pub_d = dates_map.get("publication")
    acc_d = dates_map.get("accession") or dates_map.get("submission")
    avail_d = dates_map.get("availability")
    primary_d = pub_d or acc_d or avail_d

    inst_name = inst.name if inst else (repo.name if repo else "Local_Repository")
    pub_iso = pub_d.normalized_iso if (pub_d and pub_d.normalized_iso) else (primary_d.normalized_iso if (primary_d and primary_d.normalized_iso) else "")
    year_str = str(pub_d.year) if (pub_d and pub_d.year) else (str(primary_d.year) if (primary_d and primary_d.year) else "Undated")
    date_prefix = pub_iso if pub_iso else "Undated"

    discipline = ""
    if sub:
        if sub.academic_discipline:
            discipline = sub.academic_discipline
        elif sub.department:
            discipline = sub.department
        elif sub.collection and sub.collection.name:
            discipline = sub.collection.name
        elif sub.community and sub.community.name:
            discipline = sub.community.name

    rights_status = "unknown"
    if sub:
        if sub.rights_compatible_ml is True:
            rights_status = "open_ml_compatible"
        elif sub.rights_compatible_ml is False:
            rights_status = "restricted"

    return {
        "sub": sub,
        "df": df,
        "repo": repo,
        "inst": inst,
        "inst_name": inst_name,
        "country": inst.country if (inst and inst.country) else "",
        "discipline": discipline,
        "pub_iso": pub_d.normalized_iso if (pub_d and pub_d.normalized_iso) else "",
        "acc_iso": acc_d.normalized_iso if (acc_d and acc_d.normalized_iso) else "",
        "avail_iso": avail_d.normalized_iso if (avail_d and avail_d.normalized_iso) else "",
        "date_precision": primary_d.precision if primary_d else "unknown",
        "date_source": primary_d.source_field if (primary_d and primary_d.source_field) else "",
        "year_str": year_str,
        "date_prefix": date_prefix,
        "rights_status": rights_status,
    }


def build_excerpt_txt_filename(
    ex: ExtractedExcerpt,
    *,
    filename_style: str = "doc_id",  # doc_id | with_title
    anonymize_filenames: bool = False,
    prov: Optional[Dict[str, Any]] = None,
) -> str:
    """Build Section 9 / Section 12 compliant TXT filename:
    - Default (doc_id): YYYY-MM-DD_DOC000001_100words.txt
    - Alternative (with_title): YYYY-MM-DD_DOC000001_Document_Title_100words.txt
    - Anonymized: ARH-XXXXXXXXXXXX.txt (sample_id only)
    """
    if anonymize_filenames:
        return f"{sanitize_path_segment(ex.sample_id, max_len=64)}.txt"

    p = prov or _resolve_doc_provenance(ex)
    date_part = sanitize_path_segment(p["date_prefix"], max_len=32) or "Undated"
    doc_code = format_document_code(ex.document_file_id)
    wc_tag = f"{int(ex.target_word_count)}words"

    if filename_style == "with_title" and p["sub"] and p["sub"].title:
        title_slug = sanitize_path_segment(p["sub"].title, max_len=60)
        return f"{date_part}_{doc_code}_{title_slug}_{wc_tag}.txt"
    return f"{date_part}_{doc_code}_{wc_tag}.txt"


def build_excerpt_txt_relpath(
    ex: ExtractedExcerpt,
    *,
    filename_style: str = "doc_id",
    anonymize_filenames: bool = False,
    group_by: str = "default",  # default (University/Year/WordCount) | word_count | university | publication_year
    prov: Optional[Dict[str, Any]] = None,
) -> Path:
    """Build relative path inside research_dataset/ according to Section 10 or Section 12 grouping."""
    p = prov or _resolve_doc_provenance(ex)
    inst_dir = sanitize_path_segment(p["inst_name"], max_len=80) or "Unknown_University"
    year_dir = sanitize_path_segment(p["year_str"], max_len=16) or "Undated"
    wc_dir = f"{int(ex.target_word_count)}_words"
    fname = build_excerpt_txt_filename(
        ex,
        filename_style=filename_style,
        anonymize_filenames=anonymize_filenames,
        prov=p,
    )
    if anonymize_filenames and group_by == "default":
        return Path(wc_dir) / fname
    if group_by == "word_count":
        return Path(wc_dir) / fname
    if group_by == "university":
        return Path(inst_dir) / wc_dir / fname
    if group_by in {"publication_year", "year"}:
        return Path(year_dir) / wc_dir / fname
    # Default exact Section 10 structure: <University>/<Year>/<N>_words/<filename>.txt
    return Path(inst_dir) / year_dir / wc_dir / fname


def save_excerpt_txt_file(
    base_dir: Path,
    ex: ExtractedExcerpt,
    *,
    filename_style: str = "doc_id",
) -> Path:
    """Save an individual UTF-8 plain text file containing ONLY the extracted academic prose
    (zero titles, headers, author names, metadata, word counts, or comments — Section 9)."""
    rel = build_excerpt_txt_relpath(ex, filename_style=filename_style, group_by="default")
    dest = base_dir / "research_dataset" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Disambiguate cleanly if multiple excerpts of the same length exist for the same document
    if dest.exists():
        existing_txt = dest.read_text(encoding="utf-8", errors="ignore").strip()
        target_txt = (ex.excerpt_text or "").strip()
        if existing_txt != target_txt:
            dest = dest.with_name(f"{dest.stem}_{sanitize_path_segment(ex.sample_id, max_len=24)}.txt")
    # Pure prose ONLY — UTF-8, no metadata headers!
    pure_prose = (ex.excerpt_text or "").strip()
    dest.write_text(pure_prose + "\n", encoding="utf-8")
    return dest


def serialize_excerpt_research_row(
    ex: ExtractedExcerpt,
    *,
    rel_txt_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Serialize an ExtractedExcerpt into the exact 38-column Section 11 CSV schema."""
    p = _resolve_doc_provenance(ex)
    sub = p["sub"]
    df = p["df"]
    repo = p["repo"]
    txt_path = rel_txt_path or ex.text_file_path or str(Path("research_dataset") / build_excerpt_txt_relpath(ex, prov=p))

    return {
        "sample_id": ex.sample_id,
        "document_id": format_document_code(ex.document_file_id),
        "parent_passage_id": ex.parent_passage_id or ex.overlap_group_id or "",
        "document_title": sub.title if sub else "",
        "institution": p["inst_name"],
        "country": p["country"],
        "academic_discipline": p["discipline"],
        "document_type": sub.document_type if (sub and sub.document_type) else "",
        "publication_date": p["pub_iso"],
        "accession_date": p["acc_iso"],
        "availability_date": p["avail_iso"],
        "date_precision": p["date_precision"],
        "date_source": p["date_source"],
        "repository_url": repo.entry_url if repo else "",
        "document_url": sub.submission_url if sub else "",
        "source_file_url": df.download_url if df else "",
        "source_file_sha256": df.sha256_checksum if (df and df.sha256_checksum) else "",
        "academic_section": ex.section_name,
        "start_page": ex.start_page if ex.start_page is not None else "",
        "end_page": ex.end_page if ex.end_page is not None else "",
        "start_word_offset": ex.start_word_offset,
        "end_word_offset": ex.end_word_offset,
        "target_word_count": ex.target_word_count,
        "actual_word_count": ex.actual_word_count,
        "text": ex.excerpt_text,
        "text_file_path": txt_path,
        "language": ex.language,
        "extraction_strategy": "nested" if ex.is_nested else f"independent:{ex.extraction_strategy}",
        "extraction_seed": ex.extraction_seed,
        "extraction_method": ex.extraction_method,
        "quality_score": ex.quality_score,
        "ocr_used": ex.ocr_used,
        "duplicate_group_id": ex.duplicate_group_id or "",
        "license": sub.license_name if (sub and sub.license_name) else "",
        "rights_status": p["rights_status"],
        "authorship_label": ex.authorship_label,
        "verification_status": ex.verification_status,
        "extraction_date": ex.extraction_date.isoformat() if ex.extraction_date else "",
    }


def serialize_detector_testing_rows(
    excerpts: Sequence[ExtractedExcerpt],
    detector_results_by_sample: Optional[Dict[str, List[DetectorResult]]] = None,
) -> List[Dict[str, Any]]:
    """Build Section 12 detector_testing_dataset.csv rows.
    Leaves ALL detector result fields strictly EMPTY unless actual externally-supplied
    DetectorResult records have been imported for that sample_id. Never fabricates AI scores."""
    res_map = detector_results_by_sample or {}
    out: List[Dict[str, Any]] = []
    for ex in excerpts:
        imported = res_map.get(ex.sample_id) or []
        if not imported:
            out.append(
                {
                    "sample_id": ex.sample_id,
                    "document_id": format_document_code(ex.document_file_id),
                    "word_count": ex.actual_word_count,
                    "text": ex.excerpt_text,
                    "reference_label": ex.authorship_label,
                    "verification_status": ex.verification_status,
                    "detector_name": "",
                    "detector_version": "",
                    "ai_score": "",
                    "predicted_label": "",
                    "classification_threshold": "",
                    "detection_date": "",
                    "detection_status": "",
                    "notes": "",
                }
            )
        else:
            for dr in imported:
                out.append(
                    {
                        "sample_id": ex.sample_id,
                        "document_id": format_document_code(ex.document_file_id),
                        "word_count": ex.actual_word_count,
                        "text": ex.excerpt_text,
                        "reference_label": ex.authorship_label,
                        "verification_status": ex.verification_status,
                        "detector_name": dr.detector_name or "",
                        "detector_version": dr.detector_version or "",
                        "ai_score": dr.ai_score if dr.ai_score is not None else "",
                        "predicted_label": dr.predicted_label or "",
                        "classification_threshold": dr.classification_threshold if dr.classification_threshold is not None else "",
                        "detection_date": dr.detection_date or "",
                        "detection_status": dr.detection_status or "",
                        "notes": dr.notes or "",
                    }
                )
    return out


def _write_csv(path: Path, columns: List[str], rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)


def export_research_dataset_bundle(
    db: Session,
    *,
    export_root: Path,
    dataset_name: str,
    dataset_version: str,
    excerpts: List[ExtractedExcerpt],
    rejected_excerpts: Optional[List[ExtractedExcerpt]] = None,
    extraction_errors: Optional[List[Dict[str, Any]]] = None,
    filename_style: str = "doc_id",
    anonymize_filenames: bool = False,
    retain_original_documents: bool = False,
    historical_cutoff_date: Optional[str] = "2021-01-01",
    processing_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Export the exact Section 10 / 11 / 12 / 18 research_dataset/ folder structure:
      research_dataset/
        <University>/<Year>/<100_words|250_words|500_words|1000_words>/*.txt   (pure prose ONLY)
        exports/
          100_words.csv, 250_words.csv, 500_words.csv, 1000_words.csv
          combined_dataset.csv
          document_metadata.csv
          detector_testing_dataset.csv
          extraction_errors.csv
          rejected_samples.csv
          dataset_manifest.json
        original_documents/   (ONLY when retain_original_documents=True)
    """
    rd_root = export_root / "research_dataset"
    exp_dir = rd_root / "exports"
    exp_dir.mkdir(parents=True, exist_ok=True)

    # Preload any externally imported detector results for these samples
    sample_ids = [e.sample_id for e in excerpts]
    det_map: Dict[str, List[DetectorResult]] = defaultdict(list)
    if sample_ids:
        for dr in (
            db.query(DetectorResult)
            .filter(DetectorResult.sample_id.in_(sample_ids))
            .order_by(DetectorResult.id.asc())
            .all()
        ):
            det_map[dr.sample_id].append(dr)

    combined_rows: List[Dict[str, Any]] = []
    by_length: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    doc_meta_map: Dict[int, Dict[str, Any]] = {}
    doc_ex_counts: Counter[int] = Counter()
    repo_urls_seen: Dict[str, Dict[str, Any]] = {}
    extraction_dates: List[str] = []
    used_txt_paths: set[str] = set()
    txt_files_written = 0

    for ex in excerpts:
        p = _resolve_doc_provenance(ex)
        rel_txt = build_excerpt_txt_relpath(
            ex,
            filename_style=filename_style,
            anonymize_filenames=anonymize_filenames,
            group_by="default",
            prov=p,
        )
        rel_str = rel_txt.as_posix()
        if rel_str in used_txt_paths:
            rel_txt = rel_txt.with_name(f"{rel_txt.stem}_{sanitize_path_segment(ex.sample_id, max_len=24)}.txt")
            rel_str = rel_txt.as_posix()
        used_txt_paths.add(rel_str)

        # Write pure-prose UTF-8 TXT file (Section 9)
        txt_dest = rd_root / rel_txt
        txt_dest.parent.mkdir(parents=True, exist_ok=True)
        txt_dest.write_text((ex.excerpt_text or "").strip() + "\n", encoding="utf-8")
        txt_files_written += 1

        row = serialize_excerpt_research_row(ex, rel_txt_path=f"research_dataset/{rel_str}")
        combined_rows.append(row)
        by_length[int(ex.target_word_count)].append(row)
        doc_ex_counts[ex.document_file_id] += 1
        if ex.extraction_date:
            extraction_dates.append(ex.extraction_date.isoformat())

        repo = p["repo"]
        if repo and repo.entry_url not in repo_urls_seen:
            repo_urls_seen[repo.entry_url] = {
                "repository_id": repo.id,
                "name": repo.name,
                "institution": p["inst_name"],
                "entry_url": repo.entry_url,
                "platform_type": repo.platform_type,
            }

        if ex.document_file_id not in doc_meta_map:
            sub = p["sub"]
            df = p["df"]
            doc_meta_map[ex.document_file_id] = {
                "document_id": ex.document_file_id,
                "document_code": format_document_code(ex.document_file_id),
                "document_title": sub.title if sub else "",
                "institution": p["inst_name"],
                "country": p["country"],
                "academic_discipline": p["discipline"],
                "document_type": sub.document_type if (sub and sub.document_type) else "",
                "publication_date": p["pub_iso"],
                "accession_date": p["acc_iso"],
                "availability_date": p["avail_iso"],
                "date_precision": p["date_precision"],
                "date_source": p["date_source"],
                "repository_url": repo.entry_url if repo else "",
                "document_url": sub.submission_url if sub else "",
                "source_file_url": df.download_url if df else "",
                "source_file_sha256": df.sha256_checksum if (df and df.sha256_checksum) else "",
                "original_filename": df.original_filename if df else "",
                "detected_format": df.detected_format if (df and df.detected_format) else "",
                "page_count": df.page_count if (df and df.page_count is not None) else "",
                "eligible_body_words": df.word_count if (df and df.word_count is not None) else "",
                "excerpts_extracted": 0,
                "license": sub.license_name if (sub and sub.license_name) else "",
                "rights_status": p["rights_status"],
                "authorship_label": ex.authorship_label,
                "original_retained": bool(df and df.local_path and Path(df.local_path).is_file()),
            }

    for did, meta in doc_meta_map.items():
        meta["excerpts_extracted"] = doc_ex_counts[did]

    # Write per-length CSVs & combined CSV (Section 10 & 11)
    standard_lengths = {100, 250, 500, 1000} | set(by_length.keys())
    for L in sorted(standard_lengths):
        _write_csv(exp_dir / f"{L}_words.csv", RESEARCH_CSV_COLUMNS, by_length.get(L, []))
    _write_csv(exp_dir / "combined_dataset.csv", RESEARCH_CSV_COLUMNS, combined_rows)
    _write_csv(exp_dir / "document_metadata.csv", DOCUMENT_METADATA_CSV_COLUMNS, list(doc_meta_map.values()))

    # Write Section 12 AI detector testing CSV (empty detector columns unless externally imported!)
    detector_rows = serialize_detector_testing_rows(excerpts, det_map)
    _write_csv(exp_dir / "detector_testing_dataset.csv", DETECTOR_TESTING_CSV_COLUMNS, detector_rows)

    # Write reports
    rej_rows = [
        {
            **serialize_excerpt_research_row(rx),
            "rejection_reasons": "; ".join(rx.rejection_reasons or []),
        }
        for rx in (rejected_excerpts or [])
    ]
    _write_csv(exp_dir / "rejected_samples.csv", RESEARCH_CSV_COLUMNS + ["rejection_reasons"], rej_rows)
    _write_csv(
        exp_dir / "extraction_errors.csv",
        ["document_file_id", "submission_id", "document_title", "target_word_count", "strategy", "section_name", "reason", "available_words"],
        extraction_errors or [],
    )

    # Only populate original_documents/ when explicitly enabled (Section 10)
    copied_originals = 0
    if retain_original_documents:
        orig_root = rd_root / "original_documents"
        seen_docs: set[int] = set()
        for ex in excerpts:
            if ex.document_file_id in seen_docs:
                continue
            seen_docs.add(ex.document_file_id)
            df = ex.document_file
            if not df or not df.local_path:
                continue
            src = Path(df.local_path)
            if not src.is_file():
                continue
            p = _resolve_doc_provenance(ex)
            inst_dir = sanitize_path_segment(p["inst_name"], max_len=80) or "Unknown_University"
            year_dir = sanitize_path_segment(p["year_str"], max_len=16) or "Undated"
            date_prefix = sanitize_path_segment(p["date_prefix"], max_len=32) or "Undated"
            title_slug = sanitize_path_segment(p["sub"].title if p["sub"] else src.stem, max_len=90)
            dest = orig_root / inst_dir / year_dir / f"{date_prefix}_{title_slug}{src.suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.copy2(src, dest)
                copied_originals += 1

    # Actual collection counts for Section 18 Research Provenance Manifest
    repo_ids = [r["repository_id"] for r in repo_urls_seen.values() if r.get("repository_id")]
    discovered_docs_actual = (
        db.query(AcademicSubmission).filter(AcademicSubmission.repository_id.in_(repo_ids)).count()
        if repo_ids
        else len(doc_meta_map)
    )
    accepted_docs_actual = len(doc_meta_map)
    rejected_docs_actual = len({rx.document_file_id for rx in (rejected_excerpts or []) if rx.document_file_id not in doc_meta_map})

    # File checksums for exports
    file_checksums: Dict[str, str] = {}
    for fp in sorted(exp_dir.glob("*.csv")):
        h = hashlib.sha256()
        h.update(fp.read_bytes())
        file_checksums[f"exports/{fp.name}"] = h.hexdigest()

    strategies_observed = sorted({r["extraction_strategy"] for r in combined_rows})
    manifest = {
        "dataset_name": dataset_name,
        "dataset_version": dataset_version,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_repositories": list(repo_urls_seen.values()),
        "collection_dates": {
            "earliest_extraction_utc": min(extraction_dates) if extraction_dates else None,
            "latest_extraction_utc": max(extraction_dates) if extraction_dates else None,
        },
        "historical_cutoff_date": historical_cutoff_date,
        "inclusion_criteria": {
            "authorship_labels_observed": dict(Counter(r["authorship_label"] for r in combined_rows)),
            "eligible_sections_observed": dict(Counter(r["academic_section"] for r in combined_rows)),
            "languages_observed": dict(Counter(r["language"] for r in combined_rows)),
        },
        "exclusion_criteria": (processing_config or {}).get("exclusion_rules") or DEFAULT_EXCLUSION_CONFIG,
        "extraction_strategy": strategies_observed,
        "word_counting_method": TOKENIZATION_RULE_DOC,
        "quality_validation_rules": DEFAULT_QUALITY_THRESHOLDS,
        "actual_collection_counts": {
            "discovered_documents": discovered_docs_actual,
            "accepted_documents": accepted_docs_actual,
            "rejected_documents": rejected_docs_actual,
            "extracted_excerpts": len(combined_rows),
            "txt_files_exported": txt_files_written,
            "total_words": sum(int(r["actual_word_count"]) for r in combined_rows),
            "rejected_excerpts": len(rej_rows),
            "excerpts_by_length": dict(Counter(str(r["target_word_count"]) for r in combined_rows)),
            "excerpts_by_institution": dict(Counter(r["institution"] for r in combined_rows)),
            "original_documents_retained_in_export": copied_originals,
            "imported_external_detector_results": sum(len(v) for v in det_map.values()),
        },
        "software_versions": {
            "arh_version": get_settings().app_version,
            "python_version": platform.python_version(),
        },
        "export_checksums_sha256": file_checksums,
    }
    (exp_dir / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    return {
        "research_dataset_dir": str(rd_root),
        "txt_files_written": txt_files_written,
        "total_excerpts": len(combined_rows),
        "unique_documents": accepted_docs_actual,
        "copied_originals": copied_originals,
        "manifest": manifest,
    }


def export_txt_zip_archive(
    excerpts: Sequence[ExtractedExcerpt],
    *,
    zip_path: Path,
    group_by: str = "word_count",  # default | word_count | university | publication_year
    filename_style: str = "doc_id",
    anonymize_filenames: bool = False,
) -> Dict[str, Any]:
    """Export pure-prose UTF-8 .txt files into a ZIP archive grouped by word_count, university,
    publication_year, or default Section 10 hierarchy (with optional sample_id-only anonymization)."""
    used_arcnames: set[str] = set()
    written = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for ex in excerpts:
            rel = build_excerpt_txt_relpath(
                ex,
                filename_style=filename_style,
                anonymize_filenames=anonymize_filenames,
                group_by=group_by,
            )
            arc = rel.as_posix()
            if arc in used_arcnames:
                arc = rel.with_name(f"{rel.stem}_{sanitize_path_segment(ex.sample_id, max_len=24)}.txt").as_posix()
            used_arcnames.add(arc)
            pure_prose = (ex.excerpt_text or "").strip() + "\n"
            zf.writestr(arc, pure_prose.encode("utf-8"))
            written += 1
    return {"zip_path": str(zip_path), "txt_files_count": written, "group_by": group_by, "anonymized": anonymize_filenames}


def import_detector_results_file(
    db: Session,
    *,
    raw_bytes: bytes,
    filename: str,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Import completed external AI detector results (CSV or JSONL) and associate them
    with existing extracted excerpts via sample_id (Section 12)."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    rows: List[Dict[str, Any]] = []
    if filename.lower().endswith(".jsonl") or filename.lower().endswith(".ndjson"):
        for line in text.splitlines():
            if line.strip():
                rows.append(json.loads(line))
    elif filename.lower().endswith(".json"):
        parsed = json.loads(text)
        rows = parsed if isinstance(parsed, list) else parsed.get("results", [])
    else:
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)

    sample_ids = [str(r.get("sample_id") or "").strip() for r in rows if str(r.get("sample_id") or "").strip()]
    ex_by_sid: Dict[str, ExtractedExcerpt] = {}
    if sample_ids:
        for ex in db.query(ExtractedExcerpt).filter(ExtractedExcerpt.sample_id.in_(set(sample_ids))).all():
            ex_by_sid[ex.sample_id] = ex

    imported = 0
    skipped_unmatched = 0
    skipped_empty = 0
    unmatched_ids: List[str] = []

    def _opt_float(val: Any) -> Optional[float]:
        if val is None or str(val).strip() == "":
            return None
        try:
            return float(str(val).strip().rstrip("%"))
        except ValueError:
            return None

    for r in rows:
        sid = str(r.get("sample_id") or "").strip()
        if not sid:
            skipped_empty += 1
            continue
        ex = ex_by_sid.get(sid)
        if not ex:
            skipped_unmatched += 1
            if len(unmatched_ids) < 25:
                unmatched_ids.append(sid)
            continue

        det_name = str(r.get("detector_name") or "").strip()
        ai_score = _opt_float(r.get("ai_score"))
        pred_label = str(r.get("predicted_label") or "").strip() or None
        if not det_name and ai_score is None and not pred_label:
            skipped_empty += 1
            continue

        db.add(
            DetectorResult(
                excerpt_id=ex.id,
                sample_id=sid,
                detector_name=det_name or "external_detector",
                detector_version=str(r.get("detector_version") or "").strip() or None,
                ai_score=ai_score,
                predicted_label=pred_label,
                classification_threshold=_opt_float(r.get("classification_threshold")),
                detection_date=str(r.get("detection_date") or "").strip() or datetime.now(timezone.utc).date().isoformat(),
                detection_status=str(r.get("detection_status") or "completed").strip() or "completed",
                notes=str(r.get("notes") or "").strip() or None,
                imported_by_user_id=user_id,
            )
        )
        imported += 1

    db.commit()
    return {
        "rows_read": len(rows),
        "imported_count": imported,
        "skipped_unmatched": skipped_unmatched,
        "skipped_empty": skipped_empty,
        "sample_unmatched_ids": unmatched_ids,
    }
