from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.app.models.models import (
    AcademicSubmission,
    Author,
    Collection,
    Community,
    DateMetadata,
    DocumentFile,
    Institution,
    Repository,
    SubmissionAuthor,
)
from backend.app.services.date_service import ParsedDate, evaluate_date_filter
from backend.app.services.thesis_guardrails import (
    classify_academic_scholarly_submission,
    classify_discipline_stratum,
    classify_doc_type,
    get_or_create_author_pseudonym,
    is_blocked_non_academic_url,
    resolve_canonical_institution,
)
from repository_adapters.base import (
    DiscoveredSubmission,
    HierarchyDiscoveryResult,
    PlatformDetectionResult,
    SafeHttpClient,
    classify_ml_license,
    is_non_document_asset,
)
from repository_adapters.detector import detect_repository_platform
from repository_adapters.registry import get_adapter

logger = logging.getLogger(__name__)


def _normalize_author_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).lower()


def _detection_from_repo(repo: Repository) -> PlatformDetectionResult:
    return PlatformDetectionResult(
        platform_type=repo.platform_type,
        discovery_strategy=repo.discovery_strategy,
        base_url=repo.base_url,
        entry_url=repo.entry_url,
        scope_type=repo.scope_type,
        repository_name=repo.name,
        institution_name=repo.institution.name if repo.institution else repo.name,
        api_base_url=repo.api_base_url,
        oai_pmh_url=repo.oai_pmh_url,
        robots_allowed=True,
        robots_policy_summary=repo.robots_policy or "",
    )


def probe_and_preview_repository(
    url: str,
    *,
    respect_robots_txt: bool = True,
    rate_limit_rps: float = 5.0,
    allow_private: Optional[bool] = None,
    include_hierarchy: bool = True,
) -> Tuple[PlatformDetectionResult, Optional[HierarchyDiscoveryResult]]:
    with SafeHttpClient(
        rate_limit_rps=rate_limit_rps,
        timeout=15,
        respect_robots_txt=respect_robots_txt,
        allow_private=allow_private,
    ) as client:
        detection = detect_repository_platform(url, client)
        hierarchy: Optional[HierarchyDiscoveryResult] = None
        if include_hierarchy and detection.connection_ok:
            adapter = get_adapter(detection, client)
            try:
                hierarchy = adapter.discover_hierarchy()
            except Exception as exc:
                logger.warning("Hierarchy preview failed for %s: %s", url, exc)
                hierarchy = HierarchyDiscoveryResult(warnings=[str(exc)])
        return detection, hierarchy


def get_or_create_institution(db: Session, name: str, website_url: Optional[str] = None) -> Institution:
    canonical = resolve_canonical_institution(base_url=website_url, fallback_name=name)
    cleaned = canonical or name.strip() or "Unknown Institution"
    inst = (
        db.query(Institution)
        .filter((Institution.canonical_name == cleaned) | (Institution.name == cleaned))
        .first()
    )
    if not inst:
        inst = Institution(name=cleaned, canonical_name=cleaned, website_url=website_url)
        db.add(inst)
        db.flush()
    elif not inst.canonical_name:
        inst.canonical_name = cleaned
    return inst


def persist_hierarchy(
    db: Session,
    repo: Repository,
    hierarchy: HierarchyDiscoveryResult,
) -> Tuple[Dict[str, Community], Dict[str, Collection]]:
    """Idempotently upsert communities and collections for a repository."""
    comm_by_ext: Dict[str, Community] = {}
    existing_comms = db.query(Community).filter(Community.repository_id == repo.id).all()
    for c in existing_comms:
        comm_by_ext[c.external_id] = c

    # First pass: create/update communities without parent link
    for dc in hierarchy.communities:
        comm = comm_by_ext.get(dc.external_id)
        if not comm:
            comm = Community(
                repository_id=repo.id,
                external_id=dc.external_id,
                handle=dc.handle,
                name=dc.name,
                description=dc.description,
                url=dc.url,
            )
            db.add(comm)
            db.flush()
            comm_by_ext[dc.external_id] = comm
        else:
            comm.name = dc.name
            comm.handle = dc.handle or comm.handle
            comm.description = dc.description or comm.description
            comm.url = dc.url or comm.url

    # Second pass: link parent communities
    for dc in hierarchy.communities:
        if dc.parent_external_id and dc.parent_external_id in comm_by_ext:
            comm_by_ext[dc.external_id].parent_community_id = comm_by_ext[dc.parent_external_id].id

    # Collections
    coll_by_ext: Dict[str, Collection] = {}
    existing_colls = db.query(Collection).filter(Collection.repository_id == repo.id).all()
    for col in existing_colls:
        coll_by_ext[col.external_id] = col

    for dcol in hierarchy.collections:
        col = coll_by_ext.get(dcol.external_id)
        parent_comm_id = comm_by_ext[dcol.community_external_id].id if dcol.community_external_id in comm_by_ext else None
        if not col:
            col = Collection(
                repository_id=repo.id,
                community_id=parent_comm_id,
                external_id=dcol.external_id,
                handle=dcol.handle,
                name=dcol.name,
                description=dcol.description,
                url=dcol.url,
                item_count=dcol.item_count,
            )
            db.add(col)
            db.flush()
            coll_by_ext[dcol.external_id] = col
        else:
            col.name = dcol.name
            col.community_id = parent_comm_id or col.community_id
            col.handle = dcol.handle or col.handle
            col.description = dcol.description or col.description
            col.url = dcol.url or col.url
            if dcol.item_count:
                col.item_count = dcol.item_count

    repo.last_discovered_at = datetime.now(timezone.utc)
    db.flush()
    return comm_by_ext, coll_by_ext


def _trunc(val: Optional[str], limit: int) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s[:limit] if len(s) > limit else s


def upsert_submission(
    db: Session,
    repo: Repository,
    dsub: DiscoveredSubmission,
    comm_by_ext: Dict[str, Community],
    coll_by_ext: Dict[str, Collection],
) -> Tuple[AcademicSubmission, bool]:
    """Idempotently upsert an AcademicSubmission, its Authors, DateMetadata, and DocumentFiles.
    Returns (submission, metadata_changed).
    """
    now = datetime.now(timezone.utc)
    checksum = dsub.compute_metadata_checksum()
    comm = comm_by_ext.get(dsub.community_external_id) if dsub.community_external_id else None
    coll = coll_by_ext.get(dsub.collection_external_id) if dsub.collection_external_id else None
    if coll and not comm and coll.community_id:
        comm_id = coll.community_id
    else:
        comm_id = comm.id if comm else None
    coll_id = coll.id if coll else None

    ext_id = _trunc(dsub.external_id, 255) or "unknown"
    existing = (
        db.query(AcademicSubmission)
        .filter(
            AcademicSubmission.repository_id == repo.id,
            AcademicSubmission.external_id == ext_id,
        )
        .first()
    )

    normalized_meta = {
        "title": dsub.title,
        "authors": dsub.authors,
        "supervisors": dsub.supervisors,
        "abstract": dsub.abstract,
        "keywords": dsub.keywords,
        "department": dsub.department,
        "document_type": dsub.document_type,
        "language": dsub.language,
        "doi": dsub.doi,
        "handle": dsub.handle,
        "persistent_id": dsub.persistent_id,
        "license_name": dsub.license_name,
        "license_url": dsub.license_url,
        "dates": {
            role: {
                "raw_value": pd.raw_value,
                "normalized_iso": pd.normalized_iso,
                "precision": pd.precision,
                "source_field": pd.source_field,
                "is_ambiguous": pd.is_ambiguous,
            }
            for role, pd in dsub.dates.items()
        },
    }

    ml_compat = classify_ml_license(dsub.license_name, dsub.license_url, dsub.rights_statement)
    is_scholarly, non_acad_reason = classify_academic_scholarly_submission(
        url=dsub.submission_url,
        title=dsub.title,
        dc_meta=dsub.raw_metadata if isinstance(dsub.raw_metadata, dict) else None,
        platform_type=repo.platform_type,
        handle=dsub.handle,
    )
    disc_stratum, disc_conf = classify_discipline_stratum(
        community_name=comm.name if comm else None,
        collection_name=coll.name if coll else None,
        department=dsub.department,
        subjects=dsub.keywords,
        title=dsub.title,
        abstract=dsub.abstract,
    )
    doc_type_norm = classify_doc_type(
        dc_type=dsub.document_type,
        collection_name=coll.name if coll else None,
        community_name=comm.name if comm else None,
        title=dsub.title,
    )
    # Earliest valid repository year (preferring publication/issued date)
    repo_yr: Optional[int] = None
    for role_key in ("publication", "submission", "accession", "availability"):
        pd = dsub.dates.get(role_key)
        if pd and pd.year is not None:
            repo_yr = pd.year
            break
    primary_author_raw = dsub.authors[0] if dsub.authors else None
    changed = True

    if not existing:
        sub = AcademicSubmission(
            repository_id=repo.id,
            community_id=comm_id,
            collection_id=coll_id,
            external_id=ext_id,
            persistent_id=_trunc(dsub.persistent_id, 512),
            doi=_trunc(dsub.doi, 255),
            handle=_trunc(dsub.handle, 255),
            title=dsub.title or "Untitled Submission",
            abstract=dsub.abstract,
            keywords=dsub.keywords,
            department=_trunc(dsub.department, 512),
            academic_discipline=_trunc(disc_stratum if disc_stratum != "Unassigned" else None, 255),
            discipline_stratum=_trunc(disc_stratum, 128),
            discipline_confidence=disc_conf,
            document_type=_trunc(dsub.document_type, 128),
            doc_type_normalized=_trunc(doc_type_norm, 64),
            repo_year=repo_yr,
            is_academic_scholarly=is_scholarly,
            non_academic_reason=_trunc(non_acad_reason, 255),
            harvest_timestamp_utc=now,
            language=_trunc(dsub.language, 64),
            submission_url=_trunc(dsub.submission_url, 1024) or "",
            license_name=_trunc(dsub.license_name, 255),
            license_url=_trunc(dsub.license_url, 1024),
            rights_statement=dsub.rights_statement,
            rights_compatible_ml=ml_compat,
            raw_metadata=dsub.raw_metadata,
            normalized_metadata=normalized_meta,
            metadata_checksum=checksum,
            first_discovered_at=now,
            last_seen_at=now,
            last_modified_remote=_trunc(dsub.last_modified_remote, 64),
        )
        db.add(sub)
        db.flush()
        sub.author_pseudonym_id = get_or_create_author_pseudonym(db, primary_author_raw, doc_id_fallback=f"SUB{sub.id}")
    else:
        sub = existing
        changed = sub.metadata_checksum != checksum
        sub.last_seen_at = now
        if comm_id:
            sub.community_id = comm_id
        if coll_id:
            sub.collection_id = coll_id
        if changed:
            sub.title = dsub.title or sub.title
            sub.abstract = dsub.abstract or sub.abstract
            sub.keywords = dsub.keywords or sub.keywords
            sub.department = _trunc(dsub.department, 512) or sub.department
            sub.document_type = _trunc(dsub.document_type, 128) or sub.document_type
            sub.language = _trunc(dsub.language, 64) or sub.language
            sub.doi = _trunc(dsub.doi, 255) or sub.doi
            sub.handle = _trunc(dsub.handle, 255) or sub.handle
            sub.persistent_id = _trunc(dsub.persistent_id, 512) or sub.persistent_id
            sub.license_name = _trunc(dsub.license_name, 255) or sub.license_name
            sub.license_url = _trunc(dsub.license_url, 1024) or sub.license_url
            sub.rights_statement = dsub.rights_statement or sub.rights_statement
            sub.rights_compatible_ml = ml_compat
            sub.raw_metadata = dsub.raw_metadata
            sub.normalized_metadata = normalized_meta
            sub.metadata_checksum = checksum
            sub.last_modified_remote = _trunc(dsub.last_modified_remote, 64) or sub.last_modified_remote

        # Always backfill thesis covariates on pre-existing submissions if missing or Unassigned
        if not sub.discipline_stratum or sub.discipline_stratum == "Unassigned":
            sub.discipline_stratum = _trunc(disc_stratum, 128)
            sub.discipline_confidence = disc_conf
            if disc_stratum != "Unassigned" and not sub.academic_discipline:
                sub.academic_discipline = _trunc(disc_stratum, 255)
        if not sub.doc_type_normalized:
            sub.doc_type_normalized = _trunc(doc_type_norm, 64)
        if sub.repo_year is None and repo_yr is not None:
            sub.repo_year = repo_yr
        if sub.is_academic_scholarly is None:
            sub.is_academic_scholarly = is_scholarly
            sub.non_academic_reason = _trunc(non_acad_reason, 255)
        if not sub.harvest_timestamp_utc:
            sub.harvest_timestamp_utc = now
        if not sub.author_pseudonym_id:
            sub.author_pseudonym_id = get_or_create_author_pseudonym(db, primary_author_raw, doc_id_fallback=f"SUB{sub.id}")

    # Upsert Authors & Supervisors
    for role, names in (("author", dsub.authors), ("supervisor", dsub.supervisors)):
        for idx, raw_name in enumerate(names):
            if not raw_name or not raw_name.strip():
                continue
            clean_name = _trunc(raw_name, 512) or ""
            norm = _trunc(_normalize_author_name(clean_name), 512) or ""
            if not norm:
                continue
            author = db.query(Author).filter(Author.normalized_name == norm).first()
            if not author:
                author = Author(full_name=clean_name, normalized_name=norm)
                db.add(author)
                db.flush()
            link = (
                db.query(SubmissionAuthor)
                .filter(
                    SubmissionAuthor.submission_id == sub.id,
                    SubmissionAuthor.author_id == author.id,
                    SubmissionAuthor.role == role,
                )
                .first()
            )
            if not link:
                db.add(SubmissionAuthor(submission_id=sub.id, author_id=author.id, role=role, position=idx))

    # Upsert independent DateMetadata records (never overwrite download date!)
    for role, pd in dsub.dates.items():
        if role == "download":
            continue
        dm = (
            db.query(DateMetadata)
            .filter(DateMetadata.submission_id == sub.id, DateMetadata.date_role == role)
            .first()
        )
        if not dm:
            db.add(
                DateMetadata(
                    submission_id=sub.id,
                    date_role=role,
                    raw_value=pd.raw_value,
                    normalized_iso=pd.normalized_iso,
                    year=pd.year,
                    month=pd.month,
                    day=pd.day,
                    precision=pd.precision,
                    source_field=pd.source_field,
                    provenance_note=pd.provenance_note,
                    is_ambiguous=pd.is_ambiguous,
                )
            )
        elif changed:
            dm.raw_value = pd.raw_value
            dm.normalized_iso = pd.normalized_iso
            dm.year = pd.year
            dm.month = pd.month
            dm.day = pd.day
            dm.precision = pd.precision
            dm.source_field = pd.source_field
            dm.provenance_note = pd.provenance_note
            dm.is_ambiguous = pd.is_ambiguous

    # Upsert DocumentFiles idempotently (skip images, thumbnails, license/text artifacts)
    for df in dsub.files:
        if is_non_document_asset(df.original_filename or "", None, df.mime_type):
            continue
        dl_url = _trunc(df.download_url, 1024) or ""
        if not dl_url:
            continue
        existing_file = (
            db.query(DocumentFile)
            .filter(
                DocumentFile.submission_id == sub.id,
                DocumentFile.download_url == dl_url,
            )
            .first()
        )
        if not existing_file:
            db.add(
                DocumentFile(
                    submission_id=sub.id,
                    repository_id=repo.id,
                    external_id=_trunc(df.external_id, 255),
                    original_filename=_trunc(df.original_filename, 512) or "document.pdf",
                    download_url=dl_url,
                    mime_type=_trunc(df.mime_type, 128),
                    detected_format=_trunc(df.detected_format, 32),
                    file_size_bytes=df.file_size_bytes,
                    sha256_checksum=_trunc(df.sha256_checksum, 64),
                    is_supplementary=df.is_supplementary,
                    download_status="pending",
                )
            )
        else:
            existing_file.original_filename = _trunc(df.original_filename, 512) or existing_file.original_filename
            existing_file.mime_type = _trunc(df.mime_type, 128) or existing_file.mime_type
            existing_file.is_supplementary = df.is_supplementary

    db.flush()
    return sub, changed


def discover_repository_full(
    db: Session,
    repo: Repository,
    *,
    selected_community_ids: Optional[List[int]] = None,
    selected_collection_ids: Optional[List[int]] = None,
    incremental: bool = False,
    max_items: Optional[int] = None,
    force_refresh_hierarchy: bool = False,
    allow_private: Optional[bool] = None,
    rate_limit_rps: Optional[float] = None,
    min_year: Optional[int] = None,
    max_year: Optional[int] = None,
    on_progress: Optional[Callable[[str, int], None]] = None,
    on_submission_persisted: Optional[Callable[[AcademicSubmission], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Run hierarchy + submission discovery for a registered repository and persist to DB."""
    detection = _detection_from_repo(repo)
    effective_rps = float(rate_limit_rps or repo.rate_limit_rps or 6.0)
    with SafeHttpClient(
        rate_limit_rps=effective_rps,
        respect_robots_txt=repo.respect_robots_txt,
        allow_private=allow_private,
    ) as client:
        adapter = get_adapter(detection, client)

        existing_comms = db.query(Community).filter(Community.repository_id == repo.id).all()
        existing_colls = db.query(Collection).filter(Collection.repository_id == repo.id).all()
        direct_subs = []
        warnings: List[str] = []

        if not force_refresh_hierarchy and (existing_comms or existing_colls):
            comm_by_ext = {c.external_id: c for c in existing_comms}
            coll_by_ext = {c.external_id: c for c in existing_colls}
        else:
            hierarchy = adapter.discover_hierarchy()
            comm_by_ext, coll_by_ext = persist_hierarchy(db, repo, hierarchy)
            direct_subs = hierarchy.direct_submissions
            warnings = hierarchy.warnings

        # Resolve selected DB IDs to external IDs
        comm_ext_ids: Optional[List[str]] = None
        coll_ext_ids: Optional[List[str]] = None
        if selected_community_ids:
            comms = db.query(Community).filter(Community.id.in_(selected_community_ids)).all()
            comm_ext_ids = [c.external_id for c in comms]
        if selected_collection_ids:
            colls = db.query(Collection).filter(Collection.id.in_(selected_collection_ids)).all()
            coll_ext_ids = [c.external_id for c in colls]

        since_iso = None
        if incremental and repo.sync_checkpoint:
            since_iso = repo.sync_checkpoint.get("last_sync_iso")

        discovered_count = 0
        updated_count = 0
        for dsub in direct_subs:
            sub_obj, changed = upsert_submission(db, repo, dsub, comm_by_ext, coll_by_ext)
            discovered_count += 1
            if changed:
                updated_count += 1
            if on_submission_persisted:
                db.commit()
                on_submission_persisted(sub_obj)

        if not direct_subs:
            iter_kwargs: Dict[str, Any] = {
                "community_external_ids": comm_ext_ids,
                "collection_external_ids": coll_ext_ids,
                "since_iso": since_iso,
                "max_items": max_items,
            }
            if min_year is not None:
                iter_kwargs["min_year"] = min_year
            if max_year is not None:
                iter_kwargs["max_year"] = max_year
            try:
                sub_iter = adapter.iter_submissions(**iter_kwargs)
            except TypeError:
                iter_kwargs.pop("min_year", None)
                iter_kwargs.pop("max_year", None)
                sub_iter = adapter.iter_submissions(**iter_kwargs)
            for dsub in sub_iter:
                if should_stop and should_stop():
                    break
                try:
                    sub_obj, changed = upsert_submission(db, repo, dsub, comm_by_ext, coll_by_ext)
                    discovered_count += 1
                    if changed:
                        updated_count += 1
                    if on_submission_persisted:
                        db.commit()
                        on_submission_persisted(sub_obj)
                    if on_progress:
                        on_progress(dsub.title, discovered_count)
                    if not on_submission_persisted and (discovered_count == 1 or discovered_count % 10 == 0):
                        db.commit()
                except Exception as exc:
                    logger.warning("Skipping malformed submission %s during discovery: %s", dsub.external_id, exc)
                    db.rollback()
                    continue

        now_iso = datetime.now(timezone.utc).isoformat()
        repo.last_synced_at = datetime.now(timezone.utc)
        history = list((repo.sync_checkpoint or {}).get("history") or [])
        history.append(
            {
                "timestamp": now_iso,
                "incremental": incremental,
                "discovered": discovered_count,
                "updated": updated_count,
            }
        )
        repo.sync_checkpoint = {
            "last_sync_iso": now_iso,
            "last_discovered_count": discovered_count,
            "history": history[-25:],
        }
        db.commit()

        return {
            "communities_count": len(comm_by_ext),
            "collections_count": len(coll_by_ext),
            "submissions_discovered": discovered_count,
            "submissions_updated": updated_count,
            "warnings": warnings,
        }


def get_submission_dates_map(sub: AcademicSubmission) -> Dict[str, ParsedDate]:
    result: Dict[str, ParsedDate] = {}
    for d in sub.dates:
        result[d.date_role] = ParsedDate(
            raw_value=d.raw_value,
            normalized_iso=d.normalized_iso,
            year=d.year,
            month=d.month,
            day=d.day,
            precision=d.precision,
            source_field=d.source_field,
            provenance_note=d.provenance_note,
            is_ambiguous=d.is_ambiguous,
        )
    return result


def filter_eligible_files(
    db: Session,
    repository_id: int,
    *,
    selected_community_ids: Optional[List[int]] = None,
    selected_collection_ids: Optional[List[int]] = None,
    selected_submission_ids: Optional[List[int]] = None,
    date_filter_config: Optional[Dict[str, Any]] = None,
    allowed_formats: Optional[List[str]] = None,
    include_supplementary: bool = False,
    exclude_incompatible_licenses: bool = False,
    only_unfetched: bool = False,
) -> Tuple[List[AcademicSubmission], List[DocumentFile], Dict[str, int]]:
    """Select eligible submissions and files according to scope, date criteria, format, and license rules."""
    q = db.query(AcademicSubmission).filter(AcademicSubmission.repository_id == repository_id)
    if selected_submission_ids:
        q = q.filter(AcademicSubmission.id.in_(selected_submission_ids))
    else:
        if selected_collection_ids:
            q = q.filter(AcademicSubmission.collection_id.in_(selected_collection_ids))
        elif selected_community_ids:
            # Include descendant communities
            all_comm_ids = set(selected_community_ids)
            frontier = list(selected_community_ids)
            while frontier:
                children = db.query(Community.id).filter(Community.parent_community_id.in_(frontier)).all()
                next_ids = [r[0] for r in children if r[0] not in all_comm_ids]
                all_comm_ids.update(next_ids)
                frontier = next_ids
            q = q.filter(AcademicSubmission.community_id.in_(all_comm_ids))

    submissions = q.all()
    formats = {f.lower().lstrip(".") for f in (allowed_formats or ["pdf"])}
    eligible_subs: List[AcademicSubmission] = []
    eligible_files: List[DocumentFile] = []
    stats = {
        "total_scoped_submissions": len(submissions),
        "excluded_by_date": 0,
        "excluded_by_license": 0,
        "eligible_submissions": 0,
        "eligible_files": 0,
    }

    for sub in submissions:
        if exclude_incompatible_licenses and sub.rights_compatible_ml is not True:
            stats["excluded_by_license"] += 1
            continue
        dates_map = get_submission_dates_map(sub)
        matched, _reason = evaluate_date_filter(dates_map, date_filter_config or {})
        if not matched:
            stats["excluded_by_date"] += 1
            continue

        sub_files: List[DocumentFile] = []
        for f in sub.files:
            if f.is_supplementary and not include_supplementary:
                continue
            fmt = (f.detected_format or "").lower()
            if formats and fmt and fmt != "unknown" and fmt not in formats:
                continue
            if only_unfetched and f.download_status == "completed" and f.local_path:
                continue
            sub_files.append(f)

        if sub_files:
            eligible_subs.append(sub)
            eligible_files.extend(sub_files)

    stats["eligible_submissions"] = len(eligible_subs)
    stats["eligible_files"] = len(eligible_files)
    return eligible_subs, eligible_files, stats
