from __future__ import annotations

import csv
import io
import json
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from backend.app.models.models import AcademicSubmission, DocumentFile


def serialize_submission_metadata(sub: AcademicSubmission, doc_file: DocumentFile | None = None) -> Dict[str, Any]:
    authors = [sa.author.full_name for sa in sorted(sub.submission_authors, key=lambda x: x.position) if sa.role == "author"]
    supervisors = [sa.author.full_name for sa in sorted(sub.submission_authors, key=lambda x: x.position) if sa.role == "supervisor"]
    dates_by_role = {d.date_role: d for d in sub.dates}

    def date_val(role: str) -> str | None:
        dm = dates_by_role.get(role)
        return dm.normalized_iso if dm else None

    date_provenance = {
        d.date_role: {
            "raw_value": d.raw_value,
            "normalized_iso": d.normalized_iso,
            "precision": d.precision,
            "source_field": d.source_field,
            "provenance_note": d.provenance_note,
            "is_ambiguous": d.is_ambiguous,
        }
        for d in sub.dates
    }

    row: Dict[str, Any] = {
        "submission_id": sub.id,
        "document_file_id": doc_file.id if doc_file else None,
        "title": sub.title,
        "authors": authors,
        "supervisors": supervisors,
        "abstract": sub.abstract,
        "keywords": sub.keywords or [],
        "institution": sub.repository.institution.name if sub.repository and sub.repository.institution else None,
        "repository": sub.repository.name if sub.repository else None,
        "department": sub.department,
        "community": sub.community.name if sub.community else None,
        "collection": sub.collection.name if sub.collection else None,
        "document_type": sub.document_type,
        "language": sub.language,
        "publication_date": date_val("publication"),
        "submission_date": date_val("submission"),
        "accession_date": date_val("accession"),
        "availability_date": date_val("availability"),
        "modification_date": date_val("modification"),
        "download_date": date_val("download"),
        "persistent_id": sub.persistent_id,
        "doi": sub.doi,
        "handle": sub.handle,
        "submission_url": sub.submission_url,
        "download_url": doc_file.download_url if doc_file else None,
        "license_name": sub.license_name,
        "license_url": sub.license_url,
        "rights_statement": sub.rights_statement,
        "rights_compatible_ml": sub.rights_compatible_ml,
        "file_format": doc_file.detected_format if doc_file else None,
        "file_size_bytes": doc_file.file_size_bytes if doc_file else None,
        "sha256_checksum": doc_file.sha256_checksum if doc_file else None,
        "download_status": doc_file.download_status if doc_file else None,
        "local_path": doc_file.local_path if doc_file else None,
        "date_metadata_provenance": date_provenance,
        "raw_metadata": sub.raw_metadata,
        "normalized_metadata": sub.normalized_metadata,
    }
    return row


def export_metadata(rows: List[Dict[str, Any]], fmt: str) -> tuple[str, str, str]:
    """Return (content_str, media_type, file_extension)."""
    f = fmt.lower().strip()
    if f == "json":
        return json.dumps(rows, indent=2, ensure_ascii=False, default=str), "application/json", "json"
    if f == "jsonl":
        lines = [json.dumps(r, ensure_ascii=False, default=str) for r in rows]
        return "\n".join(lines) + ("\n" if lines else ""), "application/x-ndjson", "jsonl"
    if f == "csv":
        buf = io.StringIO()
        fieldnames = [
            "submission_id", "document_file_id", "title", "authors", "supervisors",
            "abstract", "keywords", "institution", "repository", "department",
            "community", "collection", "document_type", "language",
            "publication_date", "submission_date", "accession_date", "availability_date",
            "modification_date", "download_date", "persistent_id", "doi", "handle",
            "submission_url", "download_url", "license_name", "license_url",
            "rights_statement", "rights_compatible_ml", "file_format", "file_size_bytes",
            "sha256_checksum", "download_status", "local_path", "date_metadata_provenance",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            flat = dict(r)
            flat["authors"] = "; ".join(r.get("authors") or [])
            flat["supervisors"] = "; ".join(r.get("supervisors") or [])
            flat["keywords"] = "; ".join(r.get("keywords") or [])
            flat["date_metadata_provenance"] = json.dumps(r.get("date_metadata_provenance") or {}, ensure_ascii=False)
            writer.writerow(flat)
        return buf.getvalue(), "text/csv", "csv"
    raise ValueError(f"Unsupported export format: {fmt}")


def collect_document_metadata_rows(db: Session, document_ids: List[int] | None = None, repository_id: int | None = None) -> List[Dict[str, Any]]:
    q = db.query(DocumentFile)
    if document_ids:
        q = q.filter(DocumentFile.id.in_(document_ids))
    if repository_id:
        q = q.filter(DocumentFile.repository_id == repository_id)
    files = q.order_by(DocumentFile.id.desc()).all()
    return [serialize_submission_metadata(f.submission, f) for f in files]
