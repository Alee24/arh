from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, Iterable, List, Optional, Set
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from repository_adapters.base import (
    BaseRepositoryAdapter,
    DiscoveredCollection,
    DiscoveredCommunity,
    DiscoveredFile,
    DiscoveredSubmission,
    HierarchyDiscoveryResult,
    NON_DOCUMENT_BUNDLES,
    extract_dublin_core_dates,
    infer_format_from_name_or_mime,
    is_likely_supplementary,
    is_non_document_asset,
)

logger = logging.getLogger(__name__)


def _dspace7_meta_map(metadata: Dict[str, Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    if not isinstance(metadata, dict):
        return out
    for key, entries in metadata.items():
        if isinstance(entries, list):
            vals = [str(e.get("value")).strip() for e in entries if isinstance(e, dict) and e.get("value")]
            if vals:
                out[key] = vals
        elif isinstance(entries, str) and entries.strip():
            out[key] = [entries.strip()]
    return out


def _dspace6_meta_map(metadata: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    if not isinstance(metadata, list):
        return out
    for entry in metadata:
        if not isinstance(entry, dict):
            continue
        k = entry.get("key")
        v = entry.get("value")
        if k and v:
            out.setdefault(str(k), []).append(str(v).strip())
    return out


def _build_submission_from_dc(
    *,
    external_id: str,
    submission_url: str,
    handle: Optional[str],
    dc: Dict[str, List[str]],
    files: List[DiscoveredFile],
    community_external_id: Optional[str],
    collection_external_id: Optional[str],
    raw_metadata: Dict[str, Any],
    last_modified: Optional[str] = None,
) -> DiscoveredSubmission:
    def first(*keys: str) -> Optional[str]:
        for k in keys:
            vals = dc.get(k)
            if vals:
                return vals[0]
        return None

    def all_vals(*keys: str) -> List[str]:
        seen: Set[str] = set()
        res: List[str] = []
        for k in keys:
            for v in dc.get(k, []):
                if v and v not in seen:
                    seen.add(v)
                    res.append(v)
        return res

    title = first("dc.title", "dcterms.title") or f"Submission {external_id}"
    authors = all_vals("dc.contributor.author", "dc.creator", "dcterms.creator")
    supervisors = all_vals("dc.contributor.advisor", "dc.contributor.supervisor", "dc.contributor.other")
    abstract = first("dc.description.abstract", "dcterms.abstract", "dc.description")
    keywords = all_vals("dc.subject", "dc.subject.other", "dcterms.subject")
    department = first("dc.contributor.department", "dc.publisher.department", "dc.publisher")
    doc_type = first("dc.type", "dcterms.type")
    language = first("dc.language.iso", "dc.language")
    license_name = first("dc.rights", "dcterms.rights", "dc.rights.license")
    license_url = first("dc.rights.uri", "dcterms.license")

    doi = first("dc.identifier.doi")
    if not doi:
        for ident in dc.get("dc.identifier.uri", []) + dc.get("dc.identifier", []):
            m = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", ident)
            if m:
                doi = m.group(1)
                break

    persistent_id = first("dc.identifier.uri") or (f"hdl:{handle}" if handle else None) or doi
    dates = extract_dublin_core_dates(dc)

    return DiscoveredSubmission(
        external_id=str(external_id),
        title=title,
        submission_url=submission_url,
        community_external_id=community_external_id,
        collection_external_id=collection_external_id,
        persistent_id=persistent_id,
        doi=doi,
        handle=handle,
        authors=authors,
        supervisors=supervisors,
        abstract=abstract,
        keywords=keywords,
        department=department,
        document_type=doc_type,
        language=language,
        license_name=license_name,
        license_url=license_url,
        rights_statement=first("dc.rights"),
        dates=dates,
        files=files,
        raw_metadata=raw_metadata,
        last_modified_remote=last_modified,
    )


class DSpace78Adapter(BaseRepositoryAdapter):
    platform_type = "dspace_7_8"
    discovery_strategy = "rest_api"

    @property
    def api_base(self) -> str:
        return (self.detection.api_base_url or f"{self.detection.base_url.rstrip('/')}/server/api").rstrip("/")

    def _get_json(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        resp = self.client.get(url, params=params, headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()

    def _paginate_embedded(self, url: str, key: str, params: Optional[Dict[str, Any]] = None, page_size: int = 50) -> Iterable[Dict[str, Any]]:
        page = 0
        seen_ids: Set[str] = set()
        while True:
            q = dict(params or {})
            q.setdefault("size", page_size)
            q["page"] = page
            data = self._get_json(url, params=q)
            embedded = data.get("_embedded") or {}
            items = embedded.get(key) or []
            if not items:
                break
            new_count = 0
            for item in items:
                uid = str(item.get("uuid") or item.get("id") or "")
                if uid and uid in seen_ids:
                    continue
                if uid:
                    seen_ids.add(uid)
                new_count += 1
                yield item
            page_info = data.get("page") or {}
            total_pages = page_info.get("totalPages")
            if total_pages is not None:
                if page + 1 >= int(total_pages):
                    break
            elif new_count == 0 or len(items) < int(q["size"]):
                break
            page += 1

    def _resolve_scope_object(self) -> Optional[Dict[str, Any]]:
        entry = self.detection.entry_url.rstrip("/")
        # Check for /handle/{prefix}/{suffix} or /communities/{uuid} or /collections/{uuid} or /items/{uuid}
        m_handle = re.search(r"/handle/([^/?#]+/[^/?#]+)", entry)
        if m_handle:
            try:
                return self._get_json(f"{self.api_base}/pid/find", params={"id": m_handle.group(1)})
            except Exception as exc:
                logger.warning("DSpace 7/8 handle lookup failed: %s", exc)
        m_uuid = re.search(r"/(communities|collections|items)/([0-9a-fA-F-]{8,})", entry)
        if m_uuid:
            kind, uid = m_uuid.group(1), m_uuid.group(2)
            try:
                return self._get_json(f"{self.api_base}/core/{kind}/{uid}")
            except Exception as exc:
                logger.warning("DSpace 7/8 core object lookup failed: %s", exc)
        return None

    def _walk_community(
        self,
        comm_obj: Dict[str, Any],
        parent_id: Optional[str],
        communities: List[DiscoveredCommunity],
        collections: List[DiscoveredCollection],
        visited_comm: Set[str],
    ) -> None:
        cid = str(comm_obj.get("uuid") or comm_obj.get("id"))
        if not cid or cid in visited_comm:
            return
        visited_comm.add(cid)
        dc = _dspace7_meta_map(comm_obj.get("metadata") or {})
        name = comm_obj.get("name") or (dc.get("dc.title") or [cid])[0]
        handle = comm_obj.get("handle")
        communities.append(
            DiscoveredCommunity(
                external_id=cid,
                name=name,
                parent_external_id=parent_id,
                handle=handle,
                description=(dc.get("dc.description.abstract") or dc.get("dc.description") or [None])[0],
                url=f"{self.detection.base_url.rstrip('/')}/communities/{cid}",
            )
        )
        # Collections under this community
        coll_url = (comm_obj.get("_links", {}).get("collections", {}) or {}).get("href") or f"{self.api_base}/core/communities/{cid}/collections"
        try:
            for coll in self._paginate_embedded(coll_url, "collections"):
                col_id = str(coll.get("uuid") or coll.get("id"))
                col_dc = _dspace7_meta_map(coll.get("metadata") or {})
                collections.append(
                    DiscoveredCollection(
                        external_id=col_id,
                        name=coll.get("name") or (col_dc.get("dc.title") or [col_id])[0],
                        community_external_id=cid,
                        handle=coll.get("handle"),
                        description=(col_dc.get("dc.description.abstract") or col_dc.get("dc.description") or [None])[0],
                        url=f"{self.detection.base_url.rstrip('/')}/collections/{col_id}",
                        item_count=int(coll.get("archivedItemsCount") or 0),
                    )
                )
        except Exception as exc:
            logger.warning("Could not list collections for DSpace community %s: %s", cid, exc)

        # Subcommunities
        sub_url = (comm_obj.get("_links", {}).get("subcommunities", {}) or {}).get("href") or f"{self.api_base}/core/communities/{cid}/subcommunities"
        try:
            for sub in self._paginate_embedded(sub_url, "subcommunities"):
                self._walk_community(sub, cid, communities, collections, visited_comm)
        except Exception as exc:
            logger.debug("No subcommunities for %s: %s", cid, exc)

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        direct_submissions: List[DiscoveredSubmission] = []
        warnings: List[str] = []
        visited: Set[str] = set()

        scoped = self._resolve_scope_object()
        if scoped:
            obj_type = (scoped.get("type") or "").lower()
            if obj_type == "community":
                self._walk_community(scoped, None, communities, collections, visited)
                return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)
            if obj_type == "collection":
                col_id = str(scoped.get("uuid") or scoped.get("id"))
                collections.append(
                    DiscoveredCollection(
                        external_id=col_id,
                        name=scoped.get("name") or col_id,
                        handle=scoped.get("handle"),
                        url=f"{self.detection.base_url.rstrip('/')}/collections/{col_id}",
                        item_count=int(scoped.get("archivedItemsCount") or 0),
                    )
                )
                return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)
            if obj_type == "item":
                sub = self._parse_item(scoped, None, None)
                direct_submissions.append(sub)
                return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)

        # Full repository top-level communities
        top_url = f"{self.api_base}/core/communities/search/top"
        try:
            top_comms = list(self._paginate_embedded(top_url, "communities"))
        except Exception:
            top_comms = list(self._paginate_embedded(f"{self.api_base}/core/communities", "communities"))

        for comm in top_comms:
            self._walk_community(comm, None, communities, collections, visited)

        return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)

    def _fetch_item_files(self, item_obj: Dict[str, Any]) -> List[DiscoveredFile]:
        item_id = str(item_obj.get("uuid") or item_obj.get("id"))
        bundles_url = (item_obj.get("_links", {}).get("bundles", {}) or {}).get("href") or f"{self.api_base}/core/items/{item_id}/bundles"
        files: List[DiscoveredFile] = []
        original_files: List[DiscoveredFile] = []
        other_files: List[DiscoveredFile] = []
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                for bundle in self._paginate_embedded(bundles_url, "bundles", page_size=20):
                    bname = str(bundle.get("name") or "ORIGINAL")
                    if bname.strip().upper() in NON_DOCUMENT_BUNDLES:
                        continue
                    is_orig_bundle = bname.strip().upper() == "ORIGINAL"
                    bit_url = (bundle.get("_links", {}).get("bitstreams", {}) or {}).get("href") or f"{self.api_base}/core/bundles/{bundle.get('uuid')}/bitstreams"
                    for bs in self._paginate_embedded(bit_url, "bitstreams", page_size=50):
                        bs_id = str(bs.get("uuid") or bs.get("id"))
                        fname = bs.get("name") or f"{bs_id}.bin"
                        content_href = (bs.get("_links", {}).get("content", {}) or {}).get("href") or f"{self.api_base}/core/bitstreams/{bs_id}/content"
                        mime = bs.get("mimeType") or (bs.get("_embedded", {}).get("format", {}) or {}).get("mimetype")
                        if is_non_document_asset(fname, bname, mime):
                            continue
                        fmt = infer_format_from_name_or_mime(fname, mime)
                        supp = is_likely_supplementary(fname, bname, mime)
                        checksum = None
                        cs = bs.get("checkSum") or bs.get("checksum")
                        if isinstance(cs, dict) and str(cs.get("checkSumAlgorithm", "")).upper().replace("-", "") == "SHA256":
                            checksum = cs.get("value")
                        df = DiscoveredFile(
                            external_id=bs_id,
                            original_filename=fname,
                            download_url=urljoin(self.detection.base_url, content_href),
                            mime_type=mime,
                            detected_format=fmt,
                            file_size_bytes=bs.get("sizeBytes"),
                            sha256_checksum=checksum,
                            is_supplementary=supp,
                        )
                        if is_orig_bundle:
                            original_files.append(df)
                        else:
                            other_files.append(df)
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
        if last_exc is not None:
            logger.warning("Failed fetching bundles for DSpace 7/8 item %s: %s", item_id, last_exc)
        # Prioritize ORIGINAL bundle primary PDFs first (largest non-supplementary PDF first)
        original_files.sort(key=lambda f: (f.is_supplementary, f.detected_format != "pdf", -(f.file_size_bytes or 0)))
        files = original_files + other_files
        return files

    def _parse_item(
        self,
        item_obj: Dict[str, Any],
        community_external_id: Optional[str],
        collection_external_id: Optional[str],
    ) -> DiscoveredSubmission:
        item_id = str(item_obj.get("uuid") or item_obj.get("id"))
        handle = item_obj.get("handle")
        dc = _dspace7_meta_map(item_obj.get("metadata") or {})
        files = self._fetch_item_files(item_obj)
        sub_url = f"{self.detection.base_url.rstrip('/')}/items/{item_id}"
        return _build_submission_from_dc(
            external_id=item_id,
            submission_url=sub_url,
            handle=handle,
            dc=dc,
            files=files,
            community_external_id=community_external_id,
            collection_external_id=collection_external_id,
            raw_metadata=item_obj,
            last_modified=item_obj.get("lastModified"),
        )

    def iter_submissions(
        self,
        *,
        community_external_ids: Optional[List[str]] = None,
        collection_external_ids: Optional[List[str]] = None,
        since_iso: Optional[str] = None,
        min_year: Optional[int] = None,
        max_year: Optional[int] = None,
        max_items: Optional[int] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Iterable[DiscoveredSubmission]:
        scopes: List[tuple[Optional[str], Optional[str]]] = []
        if collection_external_ids:
            for col_id in collection_external_ids:
                scopes.append((None, col_id))
        elif community_external_ids:
            for com_id in community_external_ids:
                scopes.append((com_id, None))
        else:
            scoped = self._resolve_scope_object()
            if scoped and (scoped.get("type") or "").lower() == "item":
                yield self._parse_item(scoped, None, None)
                return
            if scoped and (scoped.get("type") or "").lower() == "collection":
                scopes.append((None, str(scoped.get("uuid") or scoped.get("id"))))
            elif scoped and (scoped.get("type") or "").lower() == "community":
                scopes.append((str(scoped.get("uuid") or scoped.get("id")), None))
            else:
                scopes.append((None, None))

        yielded = 0
        seen_items: Set[str] = set()
        search_url = f"{self.api_base}/discover/search/objects"

        for comm_id, col_id in scopes:
            scope_id = col_id or comm_id
            page = 0
            use_upstream_date_filter = (min_year is not None or max_year is not None)
            while True:
                params: Dict[str, Any] = {"dsoType": "ITEM", "size": 100, "page": page}
                if scope_id:
                    params["scope"] = scope_id
                if since_iso:
                    params["query"] = f"lastModified:[{since_iso} TO *]"
                if use_upstream_date_filter:
                    lo = str(min_year) if min_year is not None else "*"
                    hi = str(max_year) if max_year is not None else "*"
                    # Push date range directly into DSpace 7/8 Discovery facet filter
                    params["f.dateIssued"] = f"[{lo} TO {hi}],equals"
                try:
                    data = self._get_json(search_url, params=params)
                except Exception as exc:
                    if use_upstream_date_filter and page == 0:
                        logger.info("DSpace 7/8 upstream f.dateIssued unsupported (%s); retrying with client-side pre-download date filter.", exc)
                        use_upstream_date_filter = False
                        continue
                    logger.warning("DSpace 7/8 discover search failed (scope=%s): %s", scope_id, exc)
                    break

                sr = (data.get("_embedded") or {}).get("searchResult") or {}
                objects = (sr.get("_embedded") or {}).get("objects") or []
                if not objects:
                    if use_upstream_date_filter and page == 0:
                        # Some DSpace 7 instances ignore or return 0 for bracket range syntax; try standard query fallback once
                        use_upstream_date_filter = False
                        continue
                    break

                page_items: List[Dict[str, Any]] = []
                for obj in objects:
                    idx_obj = (obj.get("_embedded") or {}).get("indexableObject") or obj
                    uid = str(idx_obj.get("uuid") or idx_obj.get("id") or "")
                    if not uid or uid in seen_items:
                        continue
                    seen_items.add(uid)
                    # Pre-filter post-cutoff / out-of-range items BEFORE fetching bitstreams!
                    if min_year is not None or max_year is not None:
                        dc_prev = _dspace7_meta_map(idx_obj.get("metadata") or {})
                        d_prev = extract_dublin_core_dates(dc_prev)
                        p_d = d_prev.get("publication") or d_prev.get("accession") or d_prev.get("availability")
                        if p_d and p_d.year is not None:
                            if max_year is not None and p_d.year > max_year:
                                continue
                            if min_year is not None and p_d.year < min_year:
                                continue
                    page_items.append(idx_obj)
                    if max_items and (yielded + len(page_items)) >= max_items:
                        break

                # Resolve bundles/bitstreams concurrently and stream EACH item as soon as it finishes!
                if page_items:
                    with ThreadPoolExecutor(max_workers=min(8, len(page_items))) as pool:
                        futs = [pool.submit(self._parse_item, item, comm_id, col_id) for item in page_items]
                        for fut in as_completed(futs):
                            try:
                                sub = fut.result()
                            except Exception as exc:
                                logger.debug("Skipping DSpace 7/8 item parse error: %s", exc)
                                continue
                            if on_progress:
                                on_progress(sub.title)
                            yield sub
                            yielded += 1
                            if max_items and yielded >= max_items:
                                return

                page_info = sr.get("page") or {}
                total_pages = page_info.get("totalPages")
                if total_pages is not None:
                    if page + 1 >= int(total_pages):
                        break
                elif len(objects) < 20:
                    break
                page += 1


class DSpace56Adapter(BaseRepositoryAdapter):
    platform_type = "dspace_5_6"
    discovery_strategy = "rest_api"

    @property
    def api_base(self) -> str:
        return (self.detection.api_base_url or f"{self.detection.base_url.rstrip('/')}/rest").rstrip("/")

    def _get_json(self, url: str, params: Optional[Dict[str, Any]] = None) -> Any:
        resp = self.client.get(url, params=params, headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()

    def _walk_community(
        self,
        comm: Dict[str, Any],
        parent_id: Optional[str],
        communities: List[DiscoveredCommunity],
        collections: List[DiscoveredCollection],
        visited: Set[str],
    ) -> None:
        cid = str(comm.get("uuid") or comm.get("id"))
        if not cid or cid in visited:
            return
        visited.add(cid)
        handle = comm.get("handle")
        communities.append(
            DiscoveredCommunity(
                external_id=cid,
                name=comm.get("name") or cid,
                parent_external_id=parent_id,
                handle=handle,
                description=comm.get("shortDescription") or comm.get("introductoryText"),
                url=f"{self.detection.base_url.rstrip('/')}/handle/{handle}" if handle else None,
            )
        )
        try:
            colls = self._get_json(f"{self.api_base}/communities/{cid}/collections", params={"limit": 200})
            for col in colls if isinstance(colls, list) else []:
                col_id = str(col.get("uuid") or col.get("id"))
                col_handle = col.get("handle")
                collections.append(
                    DiscoveredCollection(
                        external_id=col_id,
                        name=col.get("name") or col_id,
                        community_external_id=cid,
                        handle=col_handle,
                        description=col.get("shortDescription"),
                        url=f"{self.detection.base_url.rstrip('/')}/handle/{col_handle}" if col_handle else None,
                        item_count=int(col.get("numberItems") or 0),
                    )
                )
        except Exception as exc:
            logger.warning("DSpace 5/6 collections fetch failed for %s: %s", cid, exc)

        try:
            subs = self._get_json(f"{self.api_base}/communities/{cid}/communities", params={"limit": 200})
            for sub in subs if isinstance(subs, list) else []:
                self._walk_community(sub, cid, communities, collections, visited)
        except Exception:
            pass

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        if self.detection.api_base_url:
            try:
                return self._discover_hierarchy_rest()
            except Exception as exc:
                logger.warning("DSpace 5/6 REST hierarchy failed (%s); falling back to HTML XMLUI/JSPUI.", exc)
        return self._discover_hierarchy_html()

    def _discover_hierarchy_rest(self) -> HierarchyDiscoveryResult:
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        direct_submissions: List[DiscoveredSubmission] = []
        visited: Set[str] = set()

        m_handle = re.search(r"/handle/([^/?#]+/[^/?#]+)", self.detection.entry_url)
        if m_handle:
            obj = self._get_json(f"{self.api_base}/handle/{m_handle.group(1)}", params={"expand": "metadata,bitstreams"})
            otype = str(obj.get("type") or "").lower()
            if otype == "community":
                self._walk_community(obj, None, communities, collections, visited)
                return HierarchyDiscoveryResult(communities, collections, direct_submissions)
            if otype == "collection":
                col_id = str(obj.get("uuid") or obj.get("id"))
                collections.append(
                    DiscoveredCollection(
                        external_id=col_id,
                        name=obj.get("name") or col_id,
                        handle=obj.get("handle"),
                        url=self.detection.entry_url,
                        item_count=int(obj.get("numberItems") or 0),
                    )
                )
                return HierarchyDiscoveryResult(communities, collections, direct_submissions)
            if otype == "item":
                direct_submissions.append(self._parse_item(obj, None, None))
                return HierarchyDiscoveryResult(communities, collections, direct_submissions)

        try:
            tops = self._get_json(f"{self.api_base}/communities/top-communities", params={"limit": 200})
        except Exception:
            tops = self._get_json(f"{self.api_base}/communities", params={"limit": 200})
        for comm in tops if isinstance(tops, list) else []:
            self._walk_community(comm, None, communities, collections, visited)
        return HierarchyDiscoveryResult(communities, collections, direct_submissions)

    @staticmethod
    def _extract_handle_from_href(href: str) -> Optional[str]:
        m = re.search(r"/handle/([^/?#]+/[^/?#]+)", href or "")
        return m.group(1) if m else None

    @staticmethod
    def _parse_label_and_count(text: str) -> tuple[str, int]:
        cleaned = re.sub(r"\s+", " ", (text or "")).strip()
        m = re.search(r"\[\s*(\d[\d,]*)\s*\]\s*$", cleaned)
        if m:
            count = int(m.group(1).replace(",", ""))
            name = cleaned[: m.start()].strip()
            return name or cleaned, count
        return cleaned, 0

    def _discover_hierarchy_html(self) -> HierarchyDiscoveryResult:
        """Parse DSpace XMLUI/JSPUI /community-list or a scoped /handle/... page."""
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        direct_submissions: List[DiscoveredSubmission] = []
        warnings: List[str] = []
        base = self.detection.base_url.rstrip("/")
        entry = self.detection.entry_url.rstrip("/")

        m_handle = re.search(r"/handle/([^/?#]+/[^/?#]+)", entry)
        if m_handle:
            handle = m_handle.group(1)
            try:
                resp = self.client.get(entry, timeout=15)
                resp.raise_for_status()
                soup = BeautifulSoup(resp.text, "lxml")

                # Check if entry URL is an individual Item page
                has_bitstream = bool(soup.find("a", href=re.compile(r"/bitstream/handle/", re.I)))
                has_citation_meta = bool(soup.find("meta", attrs={"name": re.compile(r"^(citation_title|DC\.title)$", re.I)}))
                if has_bitstream or (has_citation_meta and not soup.find("a", href=re.compile(r"/handle/[^/?#]+/[^/?#]+/browse"))):
                    sub = self._parse_html_item_page(entry, resp.text, None, None)
                    if sub:
                        direct_submissions.append(sub)
                        return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)

                # Extract page heading
                h_el = soup.select_one("h1, h2.ds-div-head, .page-header h2, .page-header h1")
                page_name = (h_el.get_text(" ", strip=True) if h_el else handle)
                page_name, page_count = self._parse_label_and_count(page_name)

                # Look for sub-communities & collections sections on a community page
                sub_links: List[tuple[str, str, str, int, bool]] = []  # (handle, name, url, count, is_collection)
                seen_h: Set[str] = {handle}

                # XMLUI structure: div ids containing community-list / collection-list / sub-community
                for container in soup.select(
                    "#aspect_artifactbrowser_CommunityViewer_div_community-home, "
                    "#aspect_artifactbrowser_CommunityBrowser_div_comunity-browser, "
                    ".community-list, .ds-static-div, main, #content, #body"
                ):
                    for ul in container.find_all("ul"):
                        prev_heading = ul.find_previous(["h2", "h3", "h4", "p"])
                        h_txt = prev_heading.get_text(" ", strip=True).lower() if prev_heading else ""
                        is_subcomm_list = "sub-communit" in h_txt or "subcommunit" in h_txt
                        is_coll_list = "collection" in h_txt
                        if not (is_subcomm_list or is_coll_list):
                            continue
                        for li in ul.find_all("li", recursive=False):
                            a = li.find("a", href=re.compile(r"/handle/[^/?#]+/[^/?#]+$"))
                            if not a:
                                continue
                            ch = self._extract_handle_from_href(a["href"])
                            if not ch or ch in seen_h:
                                continue
                            seen_h.add(ch)
                            cname, ccount = self._parse_label_and_count(li.get_text(" ", strip=True))
                            a_text, a_count = self._parse_label_and_count(a.get_text(" ", strip=True))
                            sub_links.append(
                                (ch, a_text or cname, urljoin(entry + "/", a["href"]), ccount or a_count, is_coll_list)
                            )
                    if sub_links:
                        break

                if sub_links:
                    communities.append(
                        DiscoveredCommunity(external_id=handle, handle=handle, name=page_name, url=entry)
                    )
                    for ch, cname, curl, ccount, is_coll in sub_links:
                        if is_coll:
                            collections.append(
                                DiscoveredCollection(
                                    external_id=ch,
                                    handle=ch,
                                    name=cname,
                                    community_external_id=handle,
                                    url=curl,
                                    item_count=ccount,
                                )
                            )
                        else:
                            communities.append(
                                DiscoveredCommunity(
                                    external_id=ch,
                                    handle=ch,
                                    name=cname,
                                    parent_external_id=handle,
                                    url=curl,
                                )
                            )
                            # Also treat leaf subcommunity as selectable collection target if needed
                            collections.append(
                                DiscoveredCollection(
                                    external_id=f"comm:{ch}",
                                    handle=ch,
                                    name=f"{cname} (All Items)",
                                    community_external_id=ch,
                                    url=curl,
                                    item_count=ccount,
                                )
                            )
                    return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)

                # Otherwise treat scoped handle page as a Collection
                collections.append(
                    DiscoveredCollection(
                        external_id=handle,
                        handle=handle,
                        name=page_name,
                        url=entry,
                        item_count=page_count,
                    )
                )
                return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)
            except Exception as exc:
                warnings.append(f"Could not parse scoped DSpace handle page {entry}: {exc}")

        # Full repository: parse /community-list (standard across DSpace 4/5/6 XMLUI & JSPUI)
        list_url = f"{base}/community-list"
        try:
            resp = self.client.get(list_url, timeout=20)
            if resp.status_code != 200:
                resp = self.client.get(entry, timeout=20)
            soup = BeautifulSoup(resp.text, "lxml")

            seen_comm: Set[str] = set()
            seen_coll: Set[str] = set()

            def walk_ul(ul_tag: Any, parent_comm_id: Optional[str]) -> None:
                for li in ul_tag.find_all("li", recursive=False):
                    a = li.find("a", href=re.compile(r"/handle/[^/?#]+/[^/?#]+/?$"))
                    if not a:
                        continue
                    h = self._extract_handle_from_href(a["href"])
                    if not h:
                        continue
                    raw_name = a.get_text(" ", strip=True)
                    # Check sibling span or full li direct text for [count]
                    direct_txt = " ".join(
                        str(t).strip() for t in li.find_all(string=True, recursive=False) if str(t).strip()
                    )
                    _, cnt_li = self._parse_label_and_count(raw_name + " " + direct_txt)
                    name, cnt_a = self._parse_label_and_count(raw_name)
                    count = cnt_a or cnt_li
                    abs_url = urljoin(base + "/", a["href"])
                    nested_uls = li.find_all("ul", recursive=False)
                    # Also check nested div > ul (XMLUI Mirage2 / Bootstrap theme)
                    if not nested_uls:
                        for div in li.find_all("div", recursive=False):
                            nested_uls.extend(div.find_all("ul", recursive=False))

                    li_cls = " ".join(li.get("class") or []).lower()
                    is_collection = (
                        not nested_uls
                        and parent_comm_id is not None
                        and ("collection" in li_cls or "community" not in li_cls)
                    )
                    if is_collection:
                        if h not in seen_coll:
                            seen_coll.add(h)
                            collections.append(
                                DiscoveredCollection(
                                    external_id=h,
                                    handle=h,
                                    name=name or h,
                                    community_external_id=parent_comm_id,
                                    url=abs_url,
                                    item_count=count,
                                )
                            )
                    else:
                        if h not in seen_comm:
                            seen_comm.add(h)
                            communities.append(
                                DiscoveredCommunity(
                                    external_id=h,
                                    handle=h,
                                    name=name or h,
                                    parent_external_id=parent_comm_id,
                                    url=abs_url,
                                )
                            )
                        for nul in nested_uls:
                            walk_ul(nul, h)

            root_container = (
                soup.select_one(
                    "#aspect_artifactbrowser_CommunityBrowser_div_comunity-browser, "
                    ".community-list, ul.ds-artifact-list, main, #content, #body"
                )
                or soup
            )
            top_uls = root_container.find_all("ul", recursive=False)
            if not top_uls:
                top_uls = [u for u in root_container.find_all("ul") if u.find("a", href=re.compile(r"/handle/"))]
            for ul in top_uls:
                # Only walk outermost ULs (skip ULs already inside an li with a handle)
                if ul.find_parent("li") and ul.find_parent("li").find("a", href=re.compile(r"/handle/")):
                    continue
                walk_ul(ul, None)

            # Fallback flat handle scan if theme uses divs/tables instead of nested <ul>
            if not communities and not collections:
                for a in soup.find_all("a", href=re.compile(r"/handle/[^/?#]+/[^/?#]+/?$")):
                    h = self._extract_handle_from_href(a["href"])
                    if not h or h in seen_coll:
                        continue
                    name, cnt = self._parse_label_and_count(a.get_text(" ", strip=True))
                    if not name or len(name) < 2:
                        continue
                    seen_coll.add(h)
                    collections.append(
                        DiscoveredCollection(
                            external_id=h,
                            handle=h,
                            name=name,
                            url=urljoin(base + "/", a["href"]),
                            item_count=cnt,
                        )
                    )
        except Exception as exc:
            warnings.append(f"DSpace HTML /community-list parse warning: {exc}")

        return HierarchyDiscoveryResult(communities, collections, direct_submissions, warnings)

    def _parse_html_item_page(
        self,
        item_url: str,
        html: str,
        community_external_id: Optional[str],
        collection_external_id: Optional[str],
    ) -> Optional[DiscoveredSubmission]:
        soup = BeautifulSoup(html, "lxml")
        dc: Dict[str, List[str]] = {}

        # 1. Extract <meta name="DC.*" / "DCTERMS.*" / "citation_*">
        for meta in soup.find_all("meta"):
            name = (meta.get("name") or "").strip()
            val = (meta.get("content") or "").strip()
            if not name or not val:
                continue
            low = name.lower()
            if low.startswith("dc.") or low.startswith("dcterms.") or low.startswith("citation_"):
                dc.setdefault(low, []).append(val)
            if low == "dc.creator":
                dc.setdefault("dc.contributor.author", []).append(val)
            elif low == "dcterms.issued":
                dc.setdefault("dc.date.issued", []).append(val)
            elif low == "dcterms.dateaccepted":
                dc.setdefault("dc.date.accessioned", []).append(val)
            elif low == "dcterms.available":
                dc.setdefault("dc.date.available", []).append(val)
            elif low == "dcterms.abstract":
                dc.setdefault("dc.description.abstract", []).append(val)

        # 2. Extract bitstream download links (/bitstream/handle/...)
        files: List[DiscoveredFile] = []
        seen_urls: Set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/bitstream/" not in href:
                continue
            abs_u = urljoin(item_url, href)
            clean_u = abs_u.split("#")[0]
            if clean_u in seen_urls:
                continue
            seen_urls.add(clean_u)
            fname = unquote(clean_u.split("?")[0].rstrip("/").split("/")[-1]) or "document.pdf"
            if is_non_document_asset(fname):
                continue
            fmt = infer_format_from_name_or_mime(fname)
            supp = is_likely_supplementary(fname)
            files.append(
                DiscoveredFile(
                    external_id=clean_u,
                    original_filename=fname,
                    download_url=clean_u,
                    detected_format=fmt if fmt != "unknown" else "pdf",
                    is_supplementary=supp,
                )
            )

        handle = self._extract_handle_from_href(item_url)
        if not dc.get("dc.title") and not dc.get("citation_title"):
            h1 = soup.select_one("h1, h2.page-header, .item-page-title")
            if h1 and h1.get_text(strip=True):
                dc["dc.title"] = [h1.get_text(" ", strip=True)]
        if not files and not dc.get("dc.title"):
            return None

        return _build_submission_from_dc(
            external_id=handle or item_url,
            submission_url=item_url,
            handle=handle,
            dc=dc,
            files=files,
            community_external_id=community_external_id,
            collection_external_id=collection_external_id,
            raw_metadata={"html_meta": dc, "item_url": item_url},
        )

    def _iter_submissions_html(
        self,
        *,
        community_external_ids: Optional[List[str]] = None,
        collection_external_ids: Optional[List[str]] = None,
        max_items: Optional[int] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Iterable[DiscoveredSubmission]:
        base = self.detection.base_url.rstrip("/")
        targets: List[tuple[Optional[str], str, str]] = []  # (comm_ext, coll_ext, browse_url)

        if collection_external_ids:
            for cid in collection_external_ids:
                h = cid.replace("comm:", "")
                targets.append((None, cid, f"{base}/handle/{h}/browse?type=dateissued&rpp=100&order=DESC"))
        elif community_external_ids:
            for comm_h in community_external_ids:
                targets.append((comm_h, comm_h, f"{base}/handle/{comm_h}/browse?type=dateissued&rpp=100&order=DESC"))
        else:
            m_handle = re.search(r"/handle/([^/?#]+/[^/?#]+)", self.detection.entry_url)
            if m_handle:
                h = m_handle.group(1)
                targets.append((None, h, f"{base}/handle/{h}/browse?type=dateissued&rpp=100&order=DESC"))
            else:
                targets.append((None, "repository", f"{base}/browse?type=dateissued&rpp=100&order=DESC"))

        yielded = 0
        seen_item_handles: Set[str] = set()
        limit_items = max_items  # None = unlimited full repository harvest

        for comm_ext, coll_ext, start_url in targets:
            page_url: Optional[str] = start_url
            pages_walked = 0
            visited_pages: Set[str] = set()

            while page_url and pages_walked < 5000:
                if page_url in visited_pages:
                    break
                visited_pages.add(page_url)
                pages_walked += 1
                try:
                    resp = self.client.get(page_url, timeout=20)
                    if resp.status_code != 200:
                        # Fallback to direct handle URL if /browse returned 404
                        if "/browse" in page_url:
                            page_url = page_url.split("/browse")[0]
                            continue
                        break
                except Exception as exc:
                    logger.warning("DSpace HTML browse failed on %s: %s", page_url, exc)
                    break

                soup = BeautifulSoup(resp.text, "lxml")
                # Check if this page is itself a single item page
                if soup.find("a", href=re.compile(r"/bitstream/handle/", re.I)):
                    sub = self._parse_html_item_page(page_url, resp.text, comm_ext, coll_ext)
                    if sub:
                        if on_progress:
                            on_progress(sub.title)
                        yield sub
                        yielded += 1
                        if limit_items and yielded >= limit_items:
                            return
                    break

                # Collect item handle links from browse / recent-submissions listing
                item_urls: List[str] = []
                for a in soup.select(
                    ".artifact-title a[href*='/handle/'], "
                    ".ds-artifact-item a[href*='/handle/'], "
                    "td a[href*='/handle/'], "
                    "h4 a[href*='/handle/']"
                ):
                    href = a["href"].strip()
                    if any(skip in href for skip in ("/browse", "/discover", "/recent-submissions", "/submit")):
                        continue
                    h = self._extract_handle_from_href(href)
                    if not h or h in seen_item_handles or h == coll_ext.replace("comm:", ""):
                        continue
                    seen_item_handles.add(h)
                    item_urls.append(urljoin(base + "/", href.split("?")[0]))
                    if limit_items and (yielded + len(item_urls)) >= limit_items:
                        break

                def _fetch_html_item(item_u: str) -> Optional[DiscoveredSubmission]:
                    try:
                        ir = self.client.get(item_u, timeout=20)
                        if ir.status_code != 200:
                            return None
                        return self._parse_html_item_page(item_u, ir.text, comm_ext, coll_ext)
                    except Exception as exc:
                        logger.debug("Skipping DSpace HTML item %s: %s", item_u, exc)
                        return None

                if item_urls:
                    with ThreadPoolExecutor(max_workers=min(8, len(item_urls))) as pool:
                        futs = [pool.submit(_fetch_html_item, u) for u in item_urls]
                        for fut in as_completed(futs):
                            sub = fut.result()
                            if sub:
                                if on_progress:
                                    on_progress(sub.title)
                                yield sub
                                yielded += 1
                                if limit_items and yielded >= limit_items:
                                    return

                # Pagination: find Next link
                next_a = soup.select_one("a.next-page-link[href], a[rel='next'][href]")
                if not next_a:
                    for a in soup.find_all("a", href=True):
                        if a.get_text(" ", strip=True).lower() in {"next", "next >", "next page", "»"}:
                            next_a = a
                            break
                page_url = urljoin(page_url, next_a["href"]) if next_a and next_a.get("href") else None

    def _parse_item(
        self,
        item: Dict[str, Any],
        community_external_id: Optional[str],
        collection_external_id: Optional[str],
    ) -> DiscoveredSubmission:
        item_id = str(item.get("uuid") or item.get("id"))
        handle = item.get("handle")
        dc = _dspace6_meta_map(item.get("metadata") or [])
        bitstreams = item.get("bitstreams")
        if bitstreams is None:
            try:
                bitstreams = self._get_json(f"{self.api_base}/items/{item_id}/bitstreams")
            except Exception:
                bitstreams = []

        files: List[DiscoveredFile] = []
        for bs in bitstreams if isinstance(bitstreams, list) else []:
            bs_id = str(bs.get("uuid") or bs.get("id"))
            fname = bs.get("name") or f"{bs_id}.bin"
            bname = bs.get("bundleName") or "ORIGINAL"
            mime = bs.get("mimeType")
            if is_non_document_asset(fname, bname, mime):
                continue
            retrieve = bs.get("retrieveLink") or f"/rest/bitstreams/{bs_id}/retrieve"
            files.append(
                DiscoveredFile(
                    external_id=bs_id,
                    original_filename=fname,
                    download_url=urljoin(self.detection.base_url.rstrip("/") + "/", retrieve.lstrip("/")),
                    mime_type=mime,
                    detected_format=infer_format_from_name_or_mime(fname, mime),
                    file_size_bytes=bs.get("sizeBytes"),
                    is_supplementary=is_likely_supplementary(fname, bname, mime),
                )
            )
        sub_url = f"{self.detection.base_url.rstrip('/')}/handle/{handle}" if handle else f"{self.api_base}/items/{item_id}"
        return _build_submission_from_dc(
            external_id=item_id,
            submission_url=sub_url,
            handle=handle,
            dc=dc,
            files=files,
            community_external_id=community_external_id,
            collection_external_id=collection_external_id,
            raw_metadata=item,
            last_modified=item.get("lastModified"),
        )

    def iter_submissions(
        self,
        *,
        community_external_ids: Optional[List[str]] = None,
        collection_external_ids: Optional[List[str]] = None,
        since_iso: Optional[str] = None,
        min_year: Optional[int] = None,
        max_year: Optional[int] = None,
        max_items: Optional[int] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Iterable[DiscoveredSubmission]:
        if not self.detection.api_base_url:
            for sub in self._iter_submissions_html(
                community_external_ids=community_external_ids,
                collection_external_ids=collection_external_ids,
                max_items=None,
                on_progress=on_progress,
            ):
                p_d = sub.dates.get("publication") or sub.dates.get("accession") or sub.dates.get("availability")
                if p_d and p_d.year is not None:
                    if max_year is not None and p_d.year > max_year:
                        continue
                    if min_year is not None and p_d.year < min_year:
                        continue
                yield sub
                if max_items:
                    max_items -= 1
                    if max_items <= 0:
                        return
            return

        target_collections: List[tuple[Optional[str], str]] = []
        if collection_external_ids:
            target_collections = [(None, cid) for cid in collection_external_ids]
        else:
            hierarchy = self.discover_hierarchy()
            if hierarchy.direct_submissions:
                for sub in hierarchy.direct_submissions:
                    yield sub
                return
            comm_filter = set(community_external_ids or [])
            for col in hierarchy.collections:
                if not comm_filter or col.community_external_id in comm_filter:
                    target_collections.append((col.community_external_id, col.external_id))

        yielded = 0
        seen: Set[str] = set()
        for comm_id, col_id in target_collections:
            offset = 0
            limit = 100
            while True:
                items = self._get_json(
                    f"{self.api_base}/collections/{col_id}/items",
                    params={"expand": "metadata,bitstreams", "limit": limit, "offset": offset},
                )
                if not isinstance(items, list) or not items:
                    break
                for item in items:
                    uid = str(item.get("uuid") or item.get("id"))
                    if uid in seen:
                        continue
                    seen.add(uid)
                    if since_iso and item.get("lastModified") and str(item["lastModified"]) < since_iso:
                        continue
                    if min_year is not None or max_year is not None:
                        dc_prev = _dspace6_meta_map(item.get("metadata") or [])
                        d_prev = extract_dublin_core_dates(dc_prev)
                        p_d = d_prev.get("publication") or d_prev.get("accession") or d_prev.get("availability")
                        if p_d and p_d.year is not None:
                            if max_year is not None and p_d.year > max_year:
                                continue
                            if min_year is not None and p_d.year < min_year:
                                continue
                    sub = self._parse_item(item, comm_id, col_id)
                    if on_progress:
                        on_progress(sub.title)
                    yield sub
                    yielded += 1
                    if max_items and yielded >= max_items:
                        return
                if len(items) < limit:
                    break
                offset += limit
