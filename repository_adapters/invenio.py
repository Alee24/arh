from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set
from urllib.parse import urljoin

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

logger = logging.getLogger(__name__)


class InvenioRdmAdapter(BaseRepositoryAdapter):
    platform_type = "invenio_rdm"
    discovery_strategy = "rest_api"

    @property
    def api_base(self) -> str:
        return (self.detection.api_base_url or f"{self.detection.base_url.rstrip('/')}/api").rstrip("/")

    def _get_json(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        resp = self.client.get(url, params=params, headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        direct_submissions: List[DiscoveredSubmission] = []

        # Single record URL check: /records/{id}
        m_rec = re.search(r"/records/([^/?#]+)", self.detection.entry_url)
        if m_rec:
            rec_data = self._get_json(f"{self.api_base}/records/{m_rec.group(1)}")
            direct_submissions.append(self._parse_record(rec_data, None))
            return HierarchyDiscoveryResult(communities, collections, direct_submissions)

        # Specific community URL check: /communities/{slug}
        m_comm = re.search(r"/communities/([^/?#]+)", self.detection.entry_url)
        if m_comm:
            slug = m_comm.group(1)
            c = self._get_json(f"{self.api_base}/communities/{slug}")
            cid = str(c.get("id") or slug)
            title = (c.get("metadata") or {}).get("title") or slug
            communities.append(
                DiscoveredCommunity(
                    external_id=cid,
                    name=title,
                    url=f"{self.detection.base_url.rstrip('/')}/communities/{slug}",
                )
            )
            collections.append(
                DiscoveredCollection(
                    external_id=slug,
                    name=f"{title} Records",
                    community_external_id=cid,
                    url=f"{self.detection.base_url.rstrip('/')}/communities/{slug}/records",
                )
            )
            return HierarchyDiscoveryResult(communities, collections, direct_submissions)

        page = 1
        while page <= 20:
            try:
                data = self._get_json(f"{self.api_base}/communities", params={"size": 50, "page": page})
            except Exception as exc:
                logger.warning("InvenioRDM communities listing failed: %s", exc)
                break
            hits = (data.get("hits") or {}).get("hits") or []
            if not hits:
                break
            for h in hits:
                slug = str(h.get("slug") or h.get("id"))
                cid = str(h.get("id") or slug)
                meta = h.get("metadata") or {}
                title = meta.get("title") or slug
                communities.append(
                    DiscoveredCommunity(
                        external_id=cid,
                        name=title,
                        description=meta.get("description"),
                        url=f"{self.detection.base_url.rstrip('/')}/communities/{slug}",
                    )
                )
                collections.append(
                    DiscoveredCollection(
                        external_id=slug,
                        name=f"{title} Collection",
                        community_external_id=cid,
                        url=f"{self.detection.base_url.rstrip('/')}/communities/{slug}/records",
                    )
                )
            if len(hits) < 50:
                break
            page += 1

        if not collections:
            collections.append(
                DiscoveredCollection(
                    external_id="all_records",
                    name="All Repository Records",
                    url=f"{self.detection.base_url.rstrip('/')}/records",
                )
            )
        return HierarchyDiscoveryResult(communities, collections, direct_submissions)

    def _parse_record(self, rec: Dict[str, Any], collection_external_id: Optional[str]) -> DiscoveredSubmission:
        rec_id = str(rec.get("id"))
        meta = rec.get("metadata") or {}
        title = meta.get("title") or f"Record {rec_id}"
        creators = []
        for c in meta.get("creators") or []:
            po = c.get("person_or_org") or {}
            name = po.get("name") or f"{po.get('given_name', '')} {po.get('family_name', '')}".strip()
            if name:
                creators.append(name)
        supervisors = []
        for c in meta.get("contributors") or []:
            po = c.get("person_or_org") or {}
            name = po.get("name")
            if name:
                supervisors.append(name)

        doi = (rec.get("pids") or {}).get("doi", {}).get("identifier") or meta.get("doi")
        rights_list = meta.get("rights") or []
        license_name = None
        license_url = None
        if rights_list and isinstance(rights_list[0], dict):
            r0 = rights_list[0]
            t = r0.get("title")
            license_name = t.get("en") if isinstance(t, dict) else (t or r0.get("id"))
            license_url = r0.get("link")

        dates = {}
        if meta.get("publication_date"):
            dates["publication"] = parse_academic_date(
                meta["publication_date"],
                source_field="metadata.publication_date",
                provenance_note="InvenioRDM metadata.publication_date",
            )
        if rec.get("created"):
            dates["submission"] = parse_academic_date(
                rec["created"],
                source_field="created",
                provenance_note="InvenioRDM record created timestamp",
            )
        if rec.get("updated"):
            dates["modification"] = parse_academic_date(
                rec["updated"],
                source_field="updated",
                provenance_note="InvenioRDM record updated timestamp",
            )

        files: List[DiscoveredFile] = []
        entries = (rec.get("files") or {}).get("entries") or {}
        file_items = entries.values() if isinstance(entries, dict) else entries
        for f in file_items:
            if not isinstance(f, dict):
                continue
            fname = f.get("key") or f.get("filename") or "file.bin"
            href = (f.get("links") or {}).get("content") or f"{self.api_base}/records/{rec_id}/files/{fname}/content"
            mime = f.get("mimetype")
            files.append(
                DiscoveredFile(
                    external_id=str(f.get("id") or fname),
                    original_filename=fname,
                    download_url=urljoin(self.detection.base_url, href),
                    mime_type=mime,
                    detected_format=infer_format_from_name_or_mime(fname, mime),
                    file_size_bytes=f.get("size"),
                    is_supplementary=is_likely_supplementary(fname, None, mime),
                )
            )

        sub_url = (rec.get("links") or {}).get("self_html") or f"{self.detection.base_url.rstrip('/')}/records/{rec_id}"
        subjects = [s.get("subject") for s in (meta.get("subjects") or []) if isinstance(s, dict) and s.get("subject")]
        languages = meta.get("languages") or []
        lang = languages[0].get("id") if languages and isinstance(languages[0], dict) else None
        doc_type = (meta.get("resource_type") or {}).get("id") if isinstance(meta.get("resource_type"), dict) else None

        return DiscoveredSubmission(
            external_id=rec_id,
            title=title,
            submission_url=sub_url,
            collection_external_id=collection_external_id,
            persistent_id=f"doi:{doi}" if doi else rec_id,
            doi=doi,
            authors=creators,
            supervisors=supervisors,
            abstract=meta.get("description"),
            keywords=subjects,
            document_type=doc_type,
            language=lang,
            license_name=license_name,
            license_url=license_url,
            rights_statement=license_name,
            dates=dates,
            files=files,
            raw_metadata=rec,
            last_modified_remote=rec.get("updated"),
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
        m_rec = re.search(r"/records/([^/?#]+)", self.detection.entry_url)
        if m_rec:
            rec_data = self._get_json(f"{self.api_base}/records/{m_rec.group(1)}")
            yield self._parse_record(rec_data, None)
            return

        slugs: List[Optional[str]] = []
        if collection_external_ids:
            slugs = [None if s == "all_records" else s for s in collection_external_ids]
        elif community_external_ids:
            slugs = list(community_external_ids)
        else:
            slugs = [None]

        yielded = 0
        seen: Set[str] = set()
        for slug in slugs:
            url = f"{self.api_base}/communities/{slug}/records" if slug else f"{self.api_base}/records"
            page = 1
            while True:
                params: Dict[str, Any] = {"size": 50, "page": page}
                if since_iso:
                    params["q"] = f"updated:[{since_iso} TO *]"
                try:
                    data = self._get_json(url, params=params)
                except Exception as exc:
                    logger.warning("InvenioRDM records query failed (%s): %s", url, exc)
                    break
                hits = (data.get("hits") or {}).get("hits") or []
                if not hits:
                    break
                for rec in hits:
                    rid = str(rec.get("id"))
                    if rid in seen:
                        continue
                    seen.add(rid)
                    sub = self._parse_record(rec, slug or "all_records")
                    if on_progress:
                        on_progress(sub.title)
                    yield sub
                    yielded += 1
                    if max_items and yielded >= max_items:
                        return
                if len(hits) < 50:
                    break
                page += 1
