from __future__ import annotations

import logging
import math
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models.models import (
    AcademicSubmission,
    DocumentFile,
    HarvestCampaign,
    HarvestQuota,
    Institution,
    ProvenanceAudit,
    Repository,
)
from backend.app.services.discovery_service import (
    _detection_from_repo,
    get_or_create_institution,
    persist_hierarchy,
    upsert_submission,
)
from backend.app.services.file_validator import validate_downloaded_file
from backend.app.services.thesis_bundle_exporter import (
    build_screening_funnel_and_crosstabs,
    export_msc_thesis_bundle,
)
from backend.app.services.thesis_guardrails import (
    KENYAN_THESIS_REPOSITORIES,
    THESIS_DISCIPLINES,
    THESIS_DOC_TYPES,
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
    process_pdf_to_view_a,
    save_immutable_view_files,
)
from repository_adapters.base import PlatformDetectionResult, SafeHttpClient
from repository_adapters.detector import detect_repository_platform
from repository_adapters.oai_pmh import OaiPmhAdapter
from repository_adapters.registry import get_adapter

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1. Non-Destructive Canonicalization & Kenyan Repository Registry / Health Check
# ---------------------------------------------------------------------------

def repair_canonical_institutions_and_repos(db: Session) -> Dict[str, Any]:
    """Non-destructively repair canonical institution names & normalized_base_url on all existing
    repositories and institutions WITHOUT deleting any stored records or files."""
    repos_updated = 0
    insts_updated = 0
    subs_updated = 0

    for inst in db.query(Institution).all():
        canon = resolve_canonical_institution(base_url=inst.website_url, fallback_name=inst.name)
        if inst.canonical_name != canon:
            inst.canonical_name = canon
            insts_updated += 1

    for repo in db.query(Repository).all():
        norm_base = normalize_base_url(repo.base_url)
        canon = resolve_canonical_institution(
            base_url=repo.base_url,
            fallback_name=repo.institution.name if repo.institution else repo.name,
        )
        changed = False
        if repo.institution_canonical != canon:
            repo.institution_canonical = canon
            changed = True
        if repo.normalized_base_url != norm_base:
            repo.normalized_base_url = norm_base
            changed = True
        if changed:
            repos_updated += 1

        # Re-link repository to canonical Institution row if currently pointing at generic 'DSpace' or 'UoN IR :'
        if repo.institution and repo.institution.name.strip().lower() in {
            "dspace", "ir library", "uon ir :", "uon ir", "openuct :"
        }:
            good_inst = get_or_create_institution(db, canon, website_url=repo.base_url)
            if good_inst.id != repo.institution_id:
                repo.institution_id = good_inst.id
                repos_updated += 1

    # Flag obvious non-academic administrative URLs on existing submissions (non-destructive flag only)
    for sub in db.query(AcademicSubmission).filter(AcademicSubmission.is_academic_scholarly.is_(None)).limit(5000).all():
        blocked, reason = is_blocked_non_academic_url(sub.submission_url or "", title=sub.title)
        if blocked:
            sub.is_academic_scholarly = False
            sub.non_academic_reason = (reason or "NON_ACADEMIC_URL")[:255]
            subs_updated += 1

    db.commit()
    return {
        "institutions_updated": insts_updated,
        "repositories_updated": repos_updated,
        "submissions_flagged_non_academic": subs_updated,
    }


def check_kenyan_repository_health(
    url: str,
    *,
    oai_pmh_url: Optional[str] = None,
    timeout: int = 12,
) -> Dict[str, Any]:
    """Live connection health-check probing DSpace 7/8 REST -> DSpace 5/6 REST/XMLUI -> OAI-PMH."""
    t0 = time.monotonic()
    canon_inst = resolve_canonical_institution(base_url=url)
    try:
        with SafeHttpClient(rate_limit_rps=4.0, timeout=timeout, respect_robots_txt=False) as client:
            det = detect_repository_platform(url, client)
            oai_ok = False
            probe_oai = det.oai_pmh_url or oai_pmh_url
            if probe_oai:
                try:
                    ro = client.get(probe_oai, params={"verb": "Identify"}, check_robots=False, timeout=8)
                    oai_ok = ro.status_code == 200 and "<OAI-PMH" in ro.text
                except Exception:
                    oai_ok = False
            return {
                "url": url,
                "institution_canonical": canon_inst,
                "reachable": bool(det.connection_ok),
                "http_status": det.http_status,
                "platform_type": det.platform_type,
                "discovery_strategy": det.discovery_strategy,
                "api_base_url": det.api_base_url,
                "oai_pmh_url": probe_oai if oai_ok else det.oai_pmh_url,
                "oai_pmh_ok": oai_ok,
                "robots_allowed": det.robots_allowed,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "notes": det.notes,
            }
    except Exception as exc:
        return {
            "url": url,
            "institution_canonical": canon_inst,
            "reachable": False,
            "http_status": None,
            "platform_type": "unreachable",
            "discovery_strategy": "none",
            "api_base_url": None,
            "oai_pmh_url": oai_pmh_url,
            "oai_pmh_ok": False,
            "robots_allowed": True,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "notes": [str(exc)],
        }


def ensure_kenyan_repositories_registered(
    db: Session,
    *,
    selected_keys: Optional[List[str]] = None,
    custom_overrides: Optional[Dict[str, str]] = None,
) -> List[Repository]:
    """Idempotently register (or reuse existing by normalized_base_url) the pre-configured Kenyan
    open-access university repositories, never duplicating existing registrations."""
    repos_out: List[Repository] = []
    overrides = custom_overrides or {}

    for spec in KENYAN_THESIS_REPOSITORIES:
        if selected_keys and spec["key"] not in selected_keys:
            continue
        url = (overrides.get(spec["key"]) or spec["url"]).strip().rstrip("/")
        norm_base = normalize_base_url(url)
        canon_inst = spec["institution_canonical"]

        existing = (
            db.query(Repository)
            .filter(
                (Repository.normalized_base_url == norm_base)
                | (Repository.base_url == url)
                | (Repository.entry_url == url)
                | (Repository.entry_url == url + "/")
            )
            .order_by(Repository.id.asc())
            .first()
        )
        if existing:
            existing.institution_canonical = canon_inst
            existing.normalized_base_url = norm_base
            if not existing.oai_pmh_url and spec.get("oai_pmh_url"):
                existing.oai_pmh_url = spec["oai_pmh_url"]
            repos_out.append(existing)
            continue

        inst = get_or_create_institution(db, canon_inst, website_url=url)
        inst.short_name = inst.short_name or spec.get("short_name")
        inst.country = inst.country or spec.get("country", "KE")

        # Quick platform detection (non-fatal if repo is temporarily offline)
        platform_type = spec.get("platform_hint", "dspace_5_6")
        discovery_strategy = "rest_api" if platform_type == "dspace_7_8" else "oai_pmh"
        api_base_url = f"{url}/server/api" if platform_type == "dspace_7_8" else None
        oai_url = spec.get("oai_pmh_url")
        try:
            with SafeHttpClient(rate_limit_rps=4.0, timeout=10, respect_robots_txt=False) as client:
                det = detect_repository_platform(url, client)
                if det.connection_ok and det.platform_type != "custom_web":
                    platform_type = det.platform_type
                    discovery_strategy = det.discovery_strategy
                    api_base_url = det.api_base_url
                    oai_url = det.oai_pmh_url or oai_url
        except Exception as exc:
            logger.debug("Preset repo probe skipped for %s: %s", url, exc)

        repo = Repository(
            institution_id=inst.id,
            institution_canonical=canon_inst,
            name=spec["name"],
            base_url=url,
            normalized_base_url=norm_base,
            entry_url=url,
            scope_type="repository",
            platform_type=platform_type,
            discovery_strategy=discovery_strategy,
            api_base_url=api_base_url,
            oai_pmh_url=oai_url,
            concurrency_limit=2,
            rate_limit_rps=0.5,  # Polite 2s delay by default for thesis campaigns
            allowed_formats=["pdf"],
            include_supplementary=False,
            respect_robots_txt=True,
            extra_config={"kenyan_preset_key": spec["key"], "handle_prefixes": spec.get("handle_prefixes", [])},
        )
        db.add(repo)
        db.flush()
        repos_out.append(repo)

    db.commit()
    return repos_out


# ---------------------------------------------------------------------------
# 2. Campaign Quota Initialization & Resilient Bitstream Download Helper
# ---------------------------------------------------------------------------

def build_default_quotas(
    target_total_docs: int,
    *,
    discipline_quotas: Optional[Dict[str, int]] = None,
    doc_type_quotas: Optional[Dict[str, int]] = None,
) -> Tuple[Dict[str, int], Dict[str, int]]:
    if discipline_quotas:
        d_quotas = {d: int(discipline_quotas.get(d, 0)) for d in THESIS_DISCIPLINES}
    else:
        base_d = target_total_docs // len(THESIS_DISCIPLINES)
        rem_d = target_total_docs - base_d * len(THESIS_DISCIPLINES)
        d_quotas = {
            d: base_d + (1 if idx < rem_d else 0)
            for idx, d in enumerate(THESIS_DISCIPLINES)
        }

    if doc_type_quotas:
        t_quotas = {dt: int(doc_type_quotas.get(dt, 0)) for dt in THESIS_DOC_TYPES}
    else:
        # Realistic Kenyan IR distribution: 55% Master's, 25% Doctoral, 20% Undergraduate
        m_q = int(round(target_total_docs * 0.55))
        p_q = int(round(target_total_docs * 0.25))
        u_q = max(0, target_total_docs - m_q - p_q)
        t_quotas = {
            "Undergraduate Project": u_q,
            "Master's Thesis": m_q,
            "Doctoral Dissertation": p_q,
        }
    return d_quotas, t_quotas


def sync_campaign_quota_rows(
    db: Session,
    campaign: HarvestCampaign,
    *,
    admitted_by_disc: Counter,
    admitted_by_type: Counter,
    admitted_by_inst: Counter,
    admitted_by_cell: Counter,
) -> None:
    existing = {
        (q.dimension, q.bucket_key): q
        for q in db.query(HarvestQuota).filter(HarvestQuota.campaign_id == campaign.id).all()
    }
    inst_cap = max(1, int(math.ceil(campaign.target_total_docs * campaign.max_institution_share)))

    def _upsert(dim: str, key: str, target: int, current: int) -> None:
        row = existing.get((dim, key))
        if row:
            row.target_count = target
            row.current_count = current
        else:
            db.add(
                HarvestQuota(
                    campaign_id=campaign.id,
                    dimension=dim,
                    bucket_key=key,
                    target_count=target,
                    current_count=current,
                )
            )

    for disc, tgt in (campaign.discipline_quotas or {}).items():
        _upsert("discipline", disc, int(tgt), int(admitted_by_disc.get(disc, 0)))
    for dt, tgt in (campaign.doc_type_quotas or {}).items():
        _upsert("doc_type", dt, int(tgt), int(admitted_by_type.get(dt, 0)))
    for inst, cur in admitted_by_inst.items():
        cap = int((campaign.institution_caps or {}).get(inst, inst_cap))
        _upsert("institution", inst, cap, int(cur))
    for (disc, dt), cur in admitted_by_cell.items():
        _upsert("cell", f"{disc}::{dt}", 0, int(cur))


def _download_pdf_resilient(
    client: SafeHttpClient,
    url: str,
    dest_path: Path,
    *,
    max_retries: int = 3,
    timeout: int = 90,
) -> Tuple[bool, Optional[str], Optional[Any]]:
    """Resilient streaming download with exponential backoff, HTTP Content-Type + %PDF- magic-byte check,
    and PyMuPDF structural + text-layer verification."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(".part")
    last_err = "Unknown download error"

    for attempt in range(1, max_retries + 1):
        try:
            ctx, resp = client.stream_get(url, timeout=timeout)
            try:
                if resp.status_code in {401, 403, 404, 410, 451}:
                    return False, f"DOWNLOAD_FAILED_HTTP_{resp.status_code}", None
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}")

                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    return False, "DOWNLOAD_FAILED_HTML_ERROR_PAGE", None

                with tmp_path.open("wb") as out:
                    for chunk in resp.iter_bytes(chunk_size=131072):
                        if chunk:
                            out.write(chunk)
            finally:
                ctx.__exit__(None, None, None)

            val = validate_downloaded_file(tmp_path, expected_format="pdf", allowed_formats=["pdf"])
            if not val.is_valid:
                tmp_path.unlink(missing_ok=True)
                return False, f"DOWNLOAD_FAILED_{val.validation_status.upper()}", val

            tmp_path.replace(dest_path)
            return True, None, val
        except Exception as exc:
            last_err = f"DOWNLOAD_FAILED_{type(exc).__name__}:{str(exc)[:100]}"
            tmp_path.unlink(missing_ok=True)
            if attempt < max_retries:
                time.sleep(min(2.0 ** attempt, 8.0))

    return False, last_err, None


def _screen_and_process_downloaded_doc(
    db: Session,
    *,
    campaign: HarvestCampaign,
    repo: Repository,
    sub: AcademicSubmission,
    df: DocumentFile,
    raw_pdf_path: Path,
    corpus_root: Path,
    dedup: TwoTierDeduplicator,
) -> Tuple[str, Optional[str]]:
    """Run full Chapter 3 screening on a downloaded PDF:
    1. Parse PDF -> View A (non-destructive) + DPA 2019 PII scrubbing
    2. Academic structural content verification
    3. Dual-Date Provenance Cross-Check (repo_year vs internal_pdf_year)
    4. Strict English check
    5. Extraction quality >= min_extraction_quality (auto-excludes zero-word scans & OCR junk)
    6. Min body word count >= min_body_words
    7. Two-Tier SHA-256 + MinHash LSH (128 perm, 5-shingles, 0.80) deduplication
    Returns (eligibility_status, exclusion_reason).
    """
    author_names = [sa.author.full_name for sa in (sub.submission_authors or []) if sa.role == "author" and sa.author]
    supervisor_names = [sa.author.full_name for sa in (sub.submission_authors or []) if sa.role == "supervisor" and sa.author]

    try:
        va_res = process_pdf_to_view_a(
            raw_pdf_path,
            detected_format=df.detected_format or "pdf",
            author_names=author_names,
            supervisor_names=supervisor_names,
            enable_ocr=False,
        )
    except Exception as exc:
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = f"DOWNLOAD_FAILED_PARSE_ERROR:{type(exc).__name__}"[:128]
        return "EXCLUDED", df.exclusion_reason

    # Refine doc_type from authoritative PDF title page (pages 1–4)
    refined_doc_type = classify_doc_type(
        dc_type=sub.document_type,
        collection_name=sub.collection.name if sub.collection else None,
        community_name=sub.community.name if sub.community else None,
        title=sub.title,
        title_page_text=va_res.first_pages_text,
    )
    sub.doc_type_normalized = refined_doc_type

    # Refine discipline stratum using PDF title/school/department pages + abstract/body lead when Unassigned or low confidence
    if not sub.discipline_stratum or sub.discipline_stratum == "Unassigned" or (sub.discipline_confidence or 0.0) < 0.60:
        refined_disc, refined_conf = classify_discipline_stratum(
            community_name=sub.community.name if sub.community else None,
            collection_name=sub.collection.name if sub.collection else None,
            department=" ".join(filter(None, [sub.department, va_res.first_pages_text[:2500]])),
            subjects=sub.keywords if isinstance(sub.keywords, list) else None,
            title=sub.title,
            abstract=" ".join(filter(None, [sub.abstract, va_res.view_a_text[:2500]])),
        )
        if refined_disc != "Unassigned" and refined_conf >= (sub.discipline_confidence or 0.0):
            sub.discipline_stratum = refined_disc
            sub.discipline_confidence = refined_conf
            sub.academic_discipline = refined_disc
        elif not sub.discipline_stratum:
            sub.discipline_stratum = "Unassigned"
            sub.discipline_confidence = refined_conf

    # Ensure pseudonymized author_id is set
    if not sub.author_pseudonym_id:
        sub.author_pseudonym_id = get_or_create_author_pseudonym(
            db, author_names[0] if author_names else None, doc_id_fallback=f"DOC{df.id}"
        )

    # Persist View A metrics on DocumentFile
    df.page_count = va_res.page_count
    df.word_count = va_res.word_count
    df.view_a_word_count = va_res.word_count
    df.view_a_sentence_count = va_res.sentence_count
    df.extraction_quality_score = va_res.extraction_quality
    df.detected_language = va_res.language
    df.used_ocr = va_res.ocr_used
    df.pii_redaction_count = va_res.pii_redaction_count
    df.pii_redaction_log = va_res.pii_redaction_log
    df.body_sha256 = va_res.body_sha256

    # Save immutable raw_text/ and views/view_a_surface/ files
    doc_code = f"DOC_{df.id:06d}"
    raw_txt_path, view_a_file_path = save_immutable_view_files(
        corpus_root,
        doc_code,
        raw_full_text=va_res.raw_full_text,
        view_a_text=va_res.view_a_text,
    )
    df.extracted_text_path = str(raw_txt_path)
    df.view_a_path = str(view_a_file_path)

    # 1. Academic content structural verification
    is_acad, _markers, non_acad_reason = verify_academic_pdf_content(
        va_res.first_pages_text,
        va_res.raw_full_text,
        has_repo_handle=bool(sub.handle or repo.platform_type in {"dspace_7_8", "dspace_5_6", "oai_pmh"}),
    )
    if not is_acad:
        sub.is_academic_scholarly = False
        sub.non_academic_reason = (non_acad_reason or "NON_ACADEMIC_CONTENT")[:255]
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = "NON_ACADEMIC_CONTENT"
        return "EXCLUDED", df.exclusion_reason
    sub.is_academic_scholarly = True

    # 2. Dual-Date Provenance Cross-Check (Chapter 3 Section 3.7)
    internal_yr, title_evidence = extract_internal_pdf_year(va_res.first_pages_text)
    prov = evaluate_dual_date_provenance(
        repo_year=sub.repo_year,
        internal_pdf_year=internal_yr,
        min_year=campaign.min_year,
        max_year=campaign.max_year,
    )
    sub.internal_pdf_year = prov.internal_pdf_year
    sub.year_verified = prov.year_verified
    sub.date_conflict_flag = prov.date_conflict_flag
    sub.provenance_status = prov.provenance_status

    db.add(
        ProvenanceAudit(
            campaign_id=campaign.id,
            submission_id=sub.id,
            document_file_id=df.id,
            repo_year=prov.repo_year,
            internal_pdf_year=prov.internal_pdf_year,
            year_verified=prov.year_verified,
            date_conflict_flag=prov.date_conflict_flag,
            provenance_status=prov.provenance_status,
            title_page_evidence=title_evidence,
        )
    )

    if prov.exclusion_reason:
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = prov.exclusion_reason
        return "EXCLUDED", df.exclusion_reason

    # 3. Strict English language check
    req_lang = (campaign.language or "en").lower()
    if req_lang and req_lang != "any" and (va_res.language or "").lower() != req_lang:
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = f"NON_ENGLISH_LANGUAGE:{va_res.language}"
        return "EXCLUDED", df.exclusion_reason

    # 4. Extraction quality & zero-word scan check
    if va_res.word_count == 0 or va_res.extraction_quality < campaign.min_extraction_quality:
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = "LOW_QUALITY_OR_SCANNED_OCR" if va_res.word_count == 0 else f"LOW_EXTRACTION_QUALITY:{va_res.extraction_quality:.2f}"
        return "EXCLUDED", df.exclusion_reason

    # 5. Minimum body word count check
    if va_res.word_count < campaign.min_body_words:
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = f"SHORT_BODY_PROSE:{va_res.word_count}<{campaign.min_body_words}"
        return "EXCLUDED", df.exclusion_reason

    # 6. Two-Tier SHA-256 + MinHash LSH deduplication
    dup_type, _matched_key, cluster_id = dedup.screen_document(
        doc_key=f"doc_{df.id}",
        body_text=va_res.view_a_text,
        body_sha256=va_res.body_sha256,
    )
    if dup_type:
        df.is_duplicate = True
        df.near_dup_cluster_id = cluster_id
        df.eligibility_status = "EXCLUDED"
        df.exclusion_reason = dup_type  # EXACT_DUPLICATE or NEAR_DUPLICATE
        return "EXCLUDED", df.exclusion_reason

    df.eligibility_status = "INCLUDED"
    df.exclusion_reason = None
    return "INCLUDED", None


# ---------------------------------------------------------------------------
# 3. Targeted Thesis Campaign Executor & Resumable Retry Queue
# ---------------------------------------------------------------------------

def execute_thesis_campaign(
    campaign_id: int,
    *,
    max_scan_per_repo: Optional[int] = None,
    polite_delay_seconds: float = 1.5,
) -> Dict[str, Any]:
    """Execute a stratified MSc Thesis Harvest Campaign across selected Kenyan repositories
    with upstream pre-cutoff filtering, polite rate-limiting, resilient bitstream downloads,
    View A + DPA 2019 PII scrubbing, dual-date provenance verification, and quota enforcement."""
    settings = get_settings()
    corpus_root = settings.data_dir / "thesis_corpus" / f"campaign_{campaign_id}"
    raw_pdfs_root = corpus_root / "raw_pdfs"
    raw_pdfs_root.mkdir(parents=True, exist_ok=True)

    with SessionLocal() as db:
        campaign = db.get(HarvestCampaign, campaign_id)
        if not campaign:
            return {"status": "failed", "error": "Campaign not found"}
        campaign.status = "running"
        campaign.started_at = datetime.now(timezone.utc)
        db.commit()

        repo_ids = list(campaign.repository_ids or [])
        repos = db.query(Repository).filter(Repository.id.in_(repo_ids)).order_by(Repository.id.asc()).all()
        if not repos:
            campaign.status = "failed"
            campaign.progress_snapshot = {"error": "No repositories assigned to campaign."}
            db.commit()
            return {"status": "failed", "error": "No repositories assigned"}

        target_total = int(campaign.target_total_docs)
        inst_cap_default = max(1, int(math.ceil(target_total * float(campaign.max_institution_share or 0.40))))
        disc_quotas = dict(campaign.discipline_quotas or {})
        type_quotas = dict(campaign.doc_type_quotas or {})
        inst_caps = dict(campaign.institution_caps or {})
        min_year = int(campaign.min_year)
        max_year = int(campaign.max_year)

        # Initialize Two-Tier deduplicator with any already-INCLUDED docs in this campaign's repos
        dedup = TwoTierDeduplicator(num_perm=128, threshold=0.80)
        admitted_total = 0
        admitted_by_disc: Counter = Counter()
        admitted_by_type: Counter = Counter()
        admitted_by_inst: Counter = Counter()
        admitted_by_cell: Counter = Counter()
        discovered_total = 0
        failed_downloads = 0
        screening_log: List[Dict[str, Any]] = []

        # Preserve any community/collection selections configured on the campaign
        selected_scopes_by_repo: Dict[str, Any] = dict(
            ((campaign.progress_snapshot or {}).get("selected_scopes_by_repo")) or {}
        )
        # Polite rate limit (1.5–3s delay between requests -> 0.33–0.66 rps)
        rps = max(0.33, min(1.0 / max(polite_delay_seconds, 0.5), 2.0))
        scan_cap_per_repo = max_scan_per_repo or max(target_total * 2, 120)

        try:
            for repo in repos:
                db.refresh(campaign)
                if campaign.status in {"paused", "cancelled"}:
                    break
                if admitted_total >= target_total:
                    break

                inst_canon = repo.institution_canonical or resolve_canonical_institution(
                    base_url=repo.base_url, fallback_name=repo.institution.name if repo.institution else repo.name
                )
                repo_inst_cap = int(inst_caps.get(inst_canon, inst_cap_default))
                if admitted_by_inst[inst_canon] >= repo_inst_cap:
                    continue

                detection = _detection_from_repo(repo)
                with SafeHttpClient(
                    rate_limit_rps=rps,
                    timeout=60,
                    respect_robots_txt=repo.respect_robots_txt,
                ) as client:
                    adapter = get_adapter(detection, client)
                    comm_by_ext: Dict[str, Any] = {}
                    coll_by_ext: Dict[str, Any] = {}
                    try:
                        hier = adapter.discover_hierarchy()
                        comm_by_ext, coll_by_ext = persist_hierarchy(db, repo, hier)
                        db.commit()
                    except Exception as h_exc:
                        logger.warning("Hierarchy discovery skipped for %s: %s", repo.name, h_exc)

                    # Resolve researcher's chosen communities/collections for this repository (never blind-scan when scoped!)
                    repo_scope = selected_scopes_by_repo.get(str(repo.id)) or {}
                    extra_cfg = repo.extra_config if isinstance(repo.extra_config, dict) else {}
                    sel_comm_ids: List[str] = list(
                        repo_scope.get("community_external_ids")
                        or extra_cfg.get("selected_community_external_ids")
                        or []
                    )
                    sel_coll_ids: List[str] = list(
                        repo_scope.get("collection_external_ids")
                        or extra_cfg.get("selected_collection_external_ids")
                        or []
                    )

                    # Try primary adapter; fall back gracefully to OAI-PMH if primary yields 0 items
                    def _iter_repo_items():
                        yielded_any = False
                        try:
                            for item in adapter.iter_submissions(
                                community_external_ids=sel_comm_ids or None,
                                collection_external_ids=sel_coll_ids or None,
                                min_year=min_year,
                                max_year=max_year,
                                max_items=scan_cap_per_repo,
                            ):
                                yielded_any = True
                                yield item
                        except Exception as ad_exc:
                            logger.warning("Primary adapter failed on %s (%s); trying OAI-PMH fallback.", repo.name, ad_exc)

                        if not yielded_any and repo.oai_pmh_url and repo.platform_type != "oai_pmh":
                            oai_det = PlatformDetectionResult(
                                platform_type="oai_pmh",
                                discovery_strategy="oai_pmh",
                                base_url=repo.base_url,
                                entry_url=repo.oai_pmh_url,
                                scope_type="repository",
                                repository_name=repo.name,
                                institution_name=inst_canon,
                                oai_pmh_url=repo.oai_pmh_url,
                            )
                            oai_adapter = OaiPmhAdapter(client, oai_det)
                            for item in oai_adapter.iter_submissions(
                                community_external_ids=sel_comm_ids or None,
                                collection_external_ids=sel_coll_ids or None,
                                min_year=min_year,
                                max_year=max_year,
                                max_items=scan_cap_per_repo,
                            ):
                                yield item

                    for dsub in _iter_repo_items():
                        db.refresh(campaign)
                        if campaign.status in {"paused", "cancelled"}:
                            break
                        if admitted_total >= target_total:
                            break
                        if admitted_by_inst[inst_canon] >= repo_inst_cap:
                            break

                        discovered_total += 1
                        sub, _changed = upsert_submission(db, repo, dsub, comm_by_ext, coll_by_ext)
                        db.flush()

                        # Pick primary PDF bitstream (non-supplementary PDF preferred)
                        pdf_candidates = [
                            f for f in (sub.files or [])
                            if not f.is_supplementary and ((f.detected_format or "").lower() == "pdf" or (f.original_filename or "").lower().endswith(".pdf"))
                        ]
                        primary_df = pdf_candidates[0] if pdf_candidates else (sub.files[0] if sub.files else None)
                        if not primary_df:
                            continue

                        # Pre-download check 1: Non-academic URL/title filter
                        if sub.is_academic_scholarly is False:
                            primary_df.eligibility_status = "EXCLUDED"
                            primary_df.exclusion_reason = (sub.non_academic_reason or "NON_ACADEMIC_URL")[:128]
                            db.commit()
                            continue

                        # Pre-download check 2: Upstream repo_year check (NEVER download post-cutoff PDFs!)
                        if sub.repo_year is not None and sub.repo_year > max_year:
                            sub.provenance_status = "POST_CUTOFF_YEAR"
                            primary_df.eligibility_status = "EXCLUDED"
                            primary_df.exclusion_reason = "POST_CUTOFF_YEAR"
                            db.commit()
                            continue
                        if sub.repo_year is not None and sub.repo_year < min_year:
                            sub.provenance_status = "PRE_MIN_YEAR"
                            primary_df.eligibility_status = "EXCLUDED"
                            primary_df.exclusion_reason = "OUTSIDE_YEAR_COHORT"
                            db.commit()
                            continue

                        # Pre-download check 3: Stratified discipline quota check (when confidently classified)
                        disc = sub.discipline_stratum or "Unassigned"
                        if disc in disc_quotas and disc_quotas[disc] > 0 and admitted_by_disc[disc] >= disc_quotas[disc]:
                            primary_df.eligibility_status = "EXCLUDED"
                            primary_df.exclusion_reason = "QUOTA_DISCIPLINE_FULL"
                            db.commit()
                            continue

                        # Download (or reuse valid existing file on disk!)
                        raw_dest = raw_pdfs_root / f"{repo.id}_{primary_df.id}.pdf"
                        if primary_df.local_path and Path(primary_df.local_path).is_file():
                            raw_dest = Path(primary_df.local_path)
                            dl_ok, dl_err, val = True, None, None
                        else:
                            dl_ok, dl_err, val = _download_pdf_resilient(client, primary_df.download_url, raw_dest)

                        if not dl_ok:
                            failed_downloads += 1
                            primary_df.download_status = "failed"
                            primary_df.last_error = dl_err
                            primary_df.eligibility_status = "EXCLUDED"
                            primary_df.exclusion_reason = (dl_err or "DOWNLOAD_FAILED")[:128]
                            db.commit()
                            continue

                        primary_df.local_path = str(raw_dest)
                        primary_df.download_status = "completed"
                        primary_df.validation_status = "valid"
                        primary_df.downloaded_at = datetime.now(timezone.utc)
                        if val:
                            primary_df.file_size_bytes = val.file_size_bytes
                            primary_df.sha256_checksum = val.sha256_checksum
                            primary_df.page_count = val.page_count

                        elig, excl_reason = _screen_and_process_downloaded_doc(
                            db,
                            campaign=campaign,
                            repo=repo,
                            sub=sub,
                            df=primary_df,
                            raw_pdf_path=raw_dest,
                            corpus_root=corpus_root,
                            dedup=dedup,
                        )

                        # Post-screening quota check (after authoritative PDF title-page doc_type refinement)
                        if elig == "INCLUDED":
                            final_disc = sub.discipline_stratum or "Unassigned"
                            final_dt = sub.doc_type_normalized or "Master's Thesis"
                            if final_disc in disc_quotas and disc_quotas[final_disc] > 0 and admitted_by_disc[final_disc] >= disc_quotas[final_disc]:
                                primary_df.eligibility_status = "EXCLUDED"
                                primary_df.exclusion_reason = "QUOTA_DISCIPLINE_FULL"
                                elig = "EXCLUDED"
                            elif final_dt in type_quotas and type_quotas[final_dt] > 0 and admitted_by_type[final_dt] >= type_quotas[final_dt]:
                                primary_df.eligibility_status = "EXCLUDED"
                                primary_df.exclusion_reason = "QUOTA_DOC_TYPE_FULL"
                                elig = "EXCLUDED"
                            else:
                                admitted_total += 1
                                admitted_by_disc[final_disc] += 1
                                admitted_by_type[final_dt] += 1
                                admitted_by_inst[inst_canon] += 1
                                admitted_by_cell[(final_disc, final_dt)] += 1

                        screening_log.append(
                            {
                                "institution": inst_canon,
                                "discipline": sub.discipline_stratum or "Unassigned",
                                "doc_type": sub.doc_type_normalized or "Master's Thesis",
                                "year_verified": sub.year_verified,
                                "eligibility_status": primary_df.eligibility_status,
                                "exclusion_reason": primary_df.exclusion_reason,
                            }
                        )

                        # Live checkpoint & quota sync
                        sync_campaign_quota_rows(
                            db,
                            campaign,
                            admitted_by_disc=admitted_by_disc,
                            admitted_by_type=admitted_by_type,
                            admitted_by_inst=admitted_by_inst,
                            admitted_by_cell=admitted_by_cell,
                        )
                        campaign.progress_snapshot = {
                            "selected_scopes_by_repo": selected_scopes_by_repo,
                            "discovered_total": discovered_total,
                            "admitted_total": admitted_total,
                            "target_total_docs": target_total,
                            "failed_downloads": failed_downloads,
                            "current_repository": repo.name,
                            "admitted_by_discipline": dict(admitted_by_disc),
                            "admitted_by_doc_type": dict(admitted_by_type),
                            "admitted_by_institution": dict(admitted_by_inst),
                        }
                        campaign.screening_funnel = build_screening_funnel_and_crosstabs(
                            screening_log,
                            min_year=min_year,
                            max_year=max_year,
                            min_body_words=campaign.min_body_words,
                            min_extraction_quality=campaign.min_extraction_quality,
                        )
                        db.commit()

            # Export the MSc Thesis Bundle automatically on completion
            if campaign.status not in {"paused", "cancelled"}:
                bundle_res = export_msc_thesis_bundle(
                    db,
                    export_dir=corpus_root / "msc_thesis_bundle",
                    campaign=campaign,
                    repository_ids=repo_ids,
                    min_year=min_year,
                    max_year=max_year,
                    min_body_words=campaign.min_body_words,
                    min_extraction_quality=campaign.min_extraction_quality,
                )
                campaign.export_bundle_path = bundle_res["bundle_zip_path"]
                campaign.screening_funnel = bundle_res["screening_funnel"]
                campaign.status = "completed"
                campaign.completed_at = datetime.now(timezone.utc)
                db.commit()

            return {
                "status": campaign.status,
                "campaign_id": campaign.id,
                "discovered_total": discovered_total,
                "admitted_total": admitted_total,
                "failed_downloads": failed_downloads,
                "export_bundle_path": campaign.export_bundle_path,
            }
        except Exception as exc:
            logger.exception("Thesis campaign %s failed: %s", campaign_id, exc)
            campaign.status = "failed"
            campaign.progress_snapshot = {**(campaign.progress_snapshot or {}), "error": str(exc)}
            db.commit()
            return {"status": "failed", "error": str(exc)}


def retry_failed_campaign_downloads(
    db: Session,
    campaign: HarvestCampaign,
    *,
    limit: int = 100,
) -> Dict[str, Any]:
    """Resumable retry queue: re-fetch ONLY failed/missing local_path PDFs in this campaign's
    repositories without re-scraping any repository metadata!"""
    settings = get_settings()
    corpus_root = settings.data_dir / "thesis_corpus" / f"campaign_{campaign.id}"
    raw_pdfs_root = corpus_root / "raw_pdfs"
    raw_pdfs_root.mkdir(parents=True, exist_ok=True)

    repo_ids = list(campaign.repository_ids or [])
    q = (
        db.query(DocumentFile)
        .join(AcademicSubmission, AcademicSubmission.id == DocumentFile.submission_id)
        .filter(
            DocumentFile.is_supplementary == False,  # noqa: E712
            (DocumentFile.local_path.is_(None)) | (DocumentFile.download_status == "failed"),
            (AcademicSubmission.is_academic_scholarly.is_(None)) | (AcademicSubmission.is_academic_scholarly == True),  # noqa: E712
        )
    )
    if repo_ids:
        q = q.filter(DocumentFile.repository_id.in_(repo_ids))
    # Never retry post-cutoff items
    q = q.filter(
        (AcademicSubmission.repo_year.is_(None))
        | ((AcademicSubmission.repo_year >= campaign.min_year) & (AcademicSubmission.repo_year <= campaign.max_year))
    )

    candidates = q.order_by(DocumentFile.id.asc()).limit(limit).all()
    dedup = TwoTierDeduplicator(num_perm=128, threshold=0.80)

    retried = 0
    recovered = 0
    admitted = 0
    still_failed = 0

    with SafeHttpClient(rate_limit_rps=0.6, timeout=60, respect_robots_txt=True) as client:
        for df in candidates:
            retried += 1
            sub = df.submission
            repo = sub.repository
            raw_dest = raw_pdfs_root / f"{repo.id}_{df.id}.pdf"
            dl_ok, dl_err, val = _download_pdf_resilient(client, df.download_url, raw_dest)
            if not dl_ok:
                still_failed += 1
                df.download_status = "failed"
                df.last_error = dl_err
                df.eligibility_status = "EXCLUDED"
                df.exclusion_reason = (dl_err or "DOWNLOAD_FAILED")[:128]
                db.commit()
                continue

            recovered += 1
            df.local_path = str(raw_dest)
            df.download_status = "completed"
            df.validation_status = "valid"
            df.downloaded_at = datetime.now(timezone.utc)
            if val:
                df.file_size_bytes = val.file_size_bytes
                df.sha256_checksum = val.sha256_checksum
                df.page_count = val.page_count

            elig, _reason = _screen_and_process_downloaded_doc(
                db,
                campaign=campaign,
                repo=repo,
                sub=sub,
                df=df,
                raw_pdf_path=raw_dest,
                corpus_root=corpus_root,
                dedup=dedup,
            )
            if elig == "INCLUDED":
                admitted += 1
            db.commit()

    return {
        "retried": retried,
        "recovered_downloads": recovered,
        "newly_admitted": admitted,
        "still_failed": still_failed,
    }
