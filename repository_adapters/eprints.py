from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.app.services.date_service import parse_academic_date
from repository_adapters.base import (
    BaseRepositoryAdapter,
    DiscoveredCollection,
    DiscoveredCommunity,
    DiscoveredFile,
    DiscoveredSubmission,
    HierarchyDiscoveryResult,
    infer_format_from_name_or_mime,
    is_likely_supplementary,
)
from repository_adapters.oai_pmh import OaiPmhAdapter

logger = logging.getLogger(__name__)


class EPrintsAdapter(BaseRepositoryAdapter):
    platform_type = "eprints"
    discovery_strategy = "rest_api"

    def _try_json_export(self, url: str) -> Optional[Any]:
        try:
            resp = self.client.get(url, headers={"Accept": "application/json"})
            if resp.status_code == 200 and "json" in (resp.headers.get("content-type") or "").lower():
                return resp.json()
        except Exception:
            pass
        return None

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        direct_submissions: List[DiscoveredSubmission] = []

        # Single eprint check: /id/eprint/{id} or /{id}/
        m_single = re.search(r"/id/eprint/(\d+)", self.detection.entry_url)
        if m_single:
            eid = m_single.group(1)
            data = self._try_json_export(f"{self.detection.base_url.rstrip('/')}/cgi/export/eprint/{eid}/JSON/eprint-{eid}.js")
            if isinstance(data, dict):
                direct_submissions.append(self._parse_eprint_json(data, None))
                return HierarchyDiscoveryResult(communities, collections, direct_submissions)

        # Try JSON divisions / subjects endpoint or HTML browse pages
        base = self.detection.base_url.rstrip("/")
        for view_name in ("divisions", "subjects"):
            view_url = f"{base}/view/{view_name}/"
            try:
                resp = self.client.get(view_url)
                if resp.status_code == 200 and "html" in (resp.headers.get("content-type") or "").lower():
                    soup = BeautifulSoup(resp.text, "lxml")
                    comm_id = f"view_{view_name}"
                    communities.append(
                        DiscoveredCommunity(external_id=comm_id, name=view_name.title(), url=view_url)
                    )
                    seen: Set[str] = set()
                    for a in soup.select("ul li a[href]"):
                        href = a["href"].strip()
                        if not href or href.startswith("#") or href.startswith("mailto:"):
                            continue
                        abs_url = urljoin(view_url, href)
                        slug = href.rstrip("/").split("/")[-1].replace(".html", "")
                        if not slug or slug in seen:
                            continue
                        seen.add(slug)
                        collections.append(
                            DiscoveredCollection(
                                external_id=f"{view_name}:{slug}",
                                name=a.get_text(" ", strip=True) or slug,
                                community_external_id=comm_id,
                                url=abs_url,
                            )
                        )
                    if collections:
                        return HierarchyDiscoveryResult(communities, collections, direct_submissions)
            except Exception as exc:
                logger.debug("EPrints view %s unavailable: %s", view_name, exc)

        # Fallback to OAI-PMH sets if available
        if self.detection.oai_pmh_url:
            return OaiPmhAdapter(self.client, self.detection).discover_hierarchy()

        collections.append(
            DiscoveredCollection(external_id="all_eprints", name="All EPrints Submissions", url=base)
        )
        return HierarchyDiscoveryResult(communities, collections, direct_submissions)

    def _parse_eprint_json(self, rec: Dict[str, Any], collection_external_id: Optional[str]) -> DiscoveredSubmission:
        eid = str(rec.get("eprintid") or rec.get("id"))
        title = rec.get("title") or f"EPrint {eid}"
        creators = []
        for c in rec.get("creators") or []:
            nm = c.get("name") if isinstance(c, dict) else c
            if isinstance(nm, dict):
                full = f"{nm.get('given', '')} {nm.get('family', '')}".strip()
                if full:
                    creators.append(full)
            elif isinstance(nm, str) and nm.strip():
                creators.append(nm.strip())
        supervisors = []
        for s in rec.get("supervisors") or []:
            nm = s.get("name") if isinstance(s, dict) else s
            if isinstance(nm, dict):
                full = f"{nm.get('given', '')} {nm.get('family', '')}".strip()
                if full:
                    supervisors.append(full)
            elif isinstance(nm, str) and nm.strip():
                supervisors.append(nm.strip())

        dates = {}
        if rec.get("date"):
            dates["publication"] = parse_academic_date(
                rec["date"], source_field="eprints.date", provenance_note="EPrints publication date"
            )
        if rec.get("datestamp"):
            dates["submission"] = parse_academic_date(
                rec["datestamp"], source_field="eprints.datestamp", provenance_note="EPrints deposit datestamp"
            )
        if rec.get("lastmod"):
            dates["modification"] = parse_academic_date(
                rec["lastmod"], source_field="eprints.lastmod", provenance_note="EPrints last modified timestamp"
            )

        files: List[DiscoveredFile] = []
        for doc in rec.get("documents") or []:
            if not isinstance(doc, dict):
                continue
            main = doc.get("main") or ""
            uri = doc.get("uri") or ""
            mime = doc.get("mime_type") or doc.get("format")
            if uri:
                fname = main or uri.rstrip("/").split("/")[-1]
                files.append(
                    DiscoveredFile(
                        external_id=str(doc.get("docid") or uri),
                        original_filename=fname,
                        download_url=urljoin(self.detection.base_url, uri),
                        mime_type=mime,
                        detected_format=infer_format_from_name_or_mime(fname, mime),
                        is_supplementary=is_likely_supplementary(fname, None, mime),
                    )
                )

        sub_url = rec.get("uri") or f"{self.detection.base_url.rstrip('/')}/id/eprint/{eid}"
        return DiscoveredSubmission(
            external_id=eid,
            title=title,
            submission_url=sub_url,
            collection_external_id=collection_external_id,
            persistent_id=rec.get("uri") or eid,
            doi=rec.get("id_number") if str(rec.get("id_number", "")).startswith("10.") else None,
            authors=creators,
            supervisors=supervisors,
            abstract=rec.get("abstract"),
            keywords=[k.strip() for k in str(rec.get("keywords") or "").split(",") if k.strip()],
            department=rec.get("department"),
            document_type=rec.get("type"),
            language=rec.get("language"),
            license_name=rec.get("license"),
            dates=dates,
            files=files,
            raw_metadata=rec,
            last_modified_remote=rec.get("lastmod"),
        )

    def iter_submissions(
        self,
        *,
        community_external_ids: Optional[List[str]] = None,
        collection_external_ids: Optional[List[str]] = None,
        since_iso: Optional[str] = None,
        max_items: Optional[int] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Iterable[DiscoveredSubmission]:
        base = self.detection.base_url.rstrip("/")
        # 1. Try EPrints JSON export endpoint
        json_list = self._try_json_export(f"{base}/cgi/search/archive/simple/export_eprints_JSON.js")
        if not isinstance(json_list, list):
            json_list = self._try_json_export(f"{base}/rest/eprint/")
        if isinstance(json_list, list):
            yielded = 0
            allowed_colls = set(collection_external_ids or [])
            for rec in json_list:
                if not isinstance(rec, dict):
                    continue
                divs = rec.get("divisions") or []
                col_ext = f"divisions:{divs[0]}" if divs else "all_eprints"
                if allowed_colls and "all_eprints" not in allowed_colls and col_ext not in allowed_colls:
                    continue
                if since_iso and rec.get("lastmod") and str(rec["lastmod"]) < since_iso:
                    continue
                sub = self._parse_eprint_json(rec, col_ext)
                if on_progress:
                    on_progress(sub.title)
                yield sub
                yielded += 1
                if max_items and yielded >= max_items:
                    return
            return

        # 2. Fallback to OAI-PMH
        if self.detection.oai_pmh_url:
            oai = OaiPmhAdapter(self.client, self.detection)
            yield from oai.iter_submissions(
                community_external_ids=community_external_ids,
                collection_external_ids=collection_external_ids,
                since_iso=since_iso,
                max_items=max_items,
                on_progress=on_progress,
            )
