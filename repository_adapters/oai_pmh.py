from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, Iterable, List, Optional, Set
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from repository_adapters.base import (
    BaseRepositoryAdapter,
    DiscoveredCollection,
    DiscoveredCommunity,
    DiscoveredFile,
    DiscoveredSubmission,
    HierarchyDiscoveryResult,
    extract_dublin_core_dates,
    infer_format_from_name_or_mime,
    is_likely_supplementary,
)
from backend.app.services.date_service import parse_academic_date
from backend.app.services.thesis_guardrails import is_blocked_non_academic_url

logger = logging.getLogger(__name__)

OAI_NS = {
    "oai": "http://www.openarchives.org/OAI/2.0/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


class OaiPmhAdapter(BaseRepositoryAdapter):
    platform_type = "oai_pmh"
    discovery_strategy = "oai_pmh"

    @property
    def endpoint(self) -> str:
        return self.detection.oai_pmh_url or self.detection.entry_url

    def _fetch_xml(self, params: Dict[str, Any]) -> ET.Element:
        resp = self.client.get(self.endpoint, params=params, headers={"Accept": "application/xml,text/xml"})
        resp.raise_for_status()
        return ET.fromstring(resp.content)

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        warnings: List[str] = []

        seen_comms: Set[str] = set()
        token: Optional[str] = None
        while True:
            params: Dict[str, Any] = {"verb": "ListSets"}
            if token:
                params = {"verb": "ListSets", "resumptionToken": token}
            try:
                root = self._fetch_xml(params)
            except Exception as exc:
                warnings.append(f"OAI-PMH ListSets unavailable: {exc}")
                break

            for set_el in root.findall(".//oai:set", OAI_NS):
                spec = (set_el.findtext("oai:setSpec", default="", namespaces=OAI_NS) or "").strip()
                name = (set_el.findtext("oai:setName", default=spec, namespaces=OAI_NS) or spec).strip()
                if not spec:
                    continue
                if spec.startswith("com_"):
                    if spec not in seen_comms:
                        seen_comms.add(spec)
                        communities.append(DiscoveredCommunity(external_id=spec, name=name))
                elif ":" in spec:
                    parent_spec = spec.split(":", 1)[0]
                    if parent_spec not in seen_comms:
                        seen_comms.add(parent_spec)
                        communities.append(DiscoveredCommunity(external_id=parent_spec, name=parent_spec))
                    collections.append(
                        DiscoveredCollection(
                            external_id=spec,
                            name=name,
                            community_external_id=parent_spec,
                        )
                    )
                else:
                    collections.append(DiscoveredCollection(external_id=spec, name=name))

            tok_el = root.find(".//oai:resumptionToken", OAI_NS)
            token = (tok_el.text or "").strip() if tok_el is not None else ""
            if not token:
                break

        if not communities and not collections:
            collections.append(
                DiscoveredCollection(
                    external_id="all_records",
                    name="All OAI-PMH Records",
                    url=self.endpoint,
                )
            )
        return HierarchyDiscoveryResult(communities=communities, collections=collections, warnings=warnings)

    def _discover_files_from_landing_page(self, page_url: str) -> List[DiscoveredFile]:
        files: List[DiscoveredFile] = []
        try:
            resp = self.client.get(page_url)
            if resp.status_code != 200:
                return files
            ctype = (resp.headers.get("content-type") or "").lower()
            if "pdf" in ctype or "msword" in ctype or "wordprocessingml" in ctype:
                fname = page_url.rstrip("/").split("/")[-1] or "document.pdf"
                return [
                    DiscoveredFile(
                        external_id=page_url,
                        original_filename=fname,
                        download_url=page_url,
                        mime_type=ctype.split(";")[0],
                        detected_format=infer_format_from_name_or_mime(fname, ctype),
                    )
                ]
            if "html" not in ctype:
                return files
            soup = BeautifulSoup(resp.text, "lxml")
            seen_urls: Set[str] = set()
            for meta in soup.find_all("meta", attrs={"name": re.compile(r"citation_pdf_url", re.I)}):
                href = meta.get("content")
                if href:
                    abs_url = urljoin(page_url, href)
                    if abs_url not in seen_urls:
                        seen_urls.add(abs_url)
                        fname = abs_url.rstrip("/").split("/")[-1] or "document.pdf"
                        files.append(
                            DiscoveredFile(
                                external_id=abs_url,
                                original_filename=fname,
                                download_url=abs_url,
                                mime_type="application/pdf",
                                detected_format="pdf",
                                is_supplementary=is_likely_supplementary(fname, None, "application/pdf"),
                            )
                        )
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if re.search(r"\.(pdf|docx?|txt)(\?.*)?$", href, re.I) or "/bitstream/" in href or "/download" in href:
                    abs_url = urljoin(page_url, href)
                    if abs_url in seen_urls:
                        continue
                    seen_urls.add(abs_url)
                    fname = abs_url.split("?")[0].rstrip("/").split("/")[-1] or "document.pdf"
                    fmt = infer_format_from_name_or_mime(fname)
                    files.append(
                        DiscoveredFile(
                            external_id=abs_url,
                            original_filename=fname,
                            download_url=abs_url,
                            detected_format=fmt if fmt != "unknown" else "pdf",
                            is_supplementary=is_likely_supplementary(fname),
                        )
                    )
        except Exception as exc:
            logger.debug("Landing page file discovery skipped for %s: %s", page_url, exc)
        return files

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
        target_sets: List[Optional[str]] = []
        if collection_external_ids:
            target_sets = [None if s == "all_records" else s for s in collection_external_ids]
        elif community_external_ids:
            target_sets = list(community_external_ids)
        else:
            target_sets = [None]

        yielded = 0
        seen_ids: Set[str] = set()

        for set_spec in target_sets:
            token: Optional[str] = None
            while True:
                if token:
                    params: Dict[str, Any] = {"verb": "ListRecords", "resumptionToken": token}
                else:
                    params = {"verb": "ListRecords", "metadataPrefix": "oai_dc"}
                    if set_spec:
                        params["set"] = set_spec
                    if since_iso:
                        params["from"] = since_iso[:10]
                    if max_year is not None:
                        # Push historical cutoff upstream into OAI-PMH ListRecords!
                        params["until"] = f"{int(max_year)}-12-31"
                try:
                    root = self._fetch_xml(params)
                except Exception as exc:
                    if "until" in params:
                        # Fallback without until if a server rejects OAI-PMH date granularity
                        params.pop("until", None)
                        try:
                            root = self._fetch_xml(params)
                        except Exception as exc2:
                            logger.warning("OAI-PMH ListRecords failed (set=%s): %s", set_spec, exc2)
                            break
                    else:
                        logger.warning("OAI-PMH ListRecords failed (set=%s): %s", set_spec, exc)
                        break

                records = root.findall(".//oai:record", OAI_NS)
                for rec in records:
                    header = rec.find("oai:header", OAI_NS)
                    if header is None or header.attrib.get("status") == "deleted":
                        continue
                    oai_id = (header.findtext("oai:identifier", default="", namespaces=OAI_NS) or "").strip()
                    if not oai_id or oai_id in seen_ids:
                        continue
                    seen_ids.add(oai_id)
                    datestamp = (header.findtext("oai:datestamp", default="", namespaces=OAI_NS) or "").strip()
                    rec_sets = [el.text.strip() for el in header.findall("oai:setSpec", OAI_NS) if el.text]

                    dc_map: Dict[str, List[str]] = {}
                    metadata_el = rec.find("oai:metadata", OAI_NS)
                    if metadata_el is not None:
                        for child in metadata_el.iter():
                            local = _strip_ns(child.tag).lower()
                            if child.text and child.text.strip():
                                dc_map.setdefault(f"dc.{local}", []).append(child.text.strip())

                    title = (dc_map.get("dc.title") or [oai_id])[0]
                    if is_blocked_non_academic_url("", title=title)[0]:
                        continue
                    dates_preview = extract_dublin_core_dates(dc_map)
                    pub_preview = dates_preview.get("publication") or dates_preview.get("accession") or dates_preview.get("availability")
                    if pub_preview and pub_preview.year is not None:
                        if max_year is not None and pub_preview.year > max_year:
                            continue
                        if min_year is not None and pub_preview.year < min_year:
                            continue
                    identifiers = dc_map.get("dc.identifier", []) + dc_map.get("dc.relation", [])
                    urls = [u for u in identifiers if u.startswith("http://") or u.startswith("https://")]
                    sub_url = urls[0] if urls else self.endpoint
                    doi = None
                    handle = None
                    for ident in identifiers:
                        m_doi = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", ident)
                        if m_doi and not doi:
                            doi = m_doi.group(1)
                        m_hdl = re.search(r"handle/([^/?#]+/[^/?#]+)", ident)
                        if m_hdl and not handle:
                            handle = m_hdl.group(1)

                    files: List[DiscoveredFile] = []
                    landing_pages: List[str] = []
                    for u in urls:
                        if re.search(r"\.(pdf|docx?|txt)(\?.*)?$", u, re.I):
                            fname = u.split("?")[0].rstrip("/").split("/")[-1]
                            files.append(
                                DiscoveredFile(
                                    external_id=u,
                                    original_filename=fname,
                                    download_url=u,
                                    detected_format=infer_format_from_name_or_mime(fname),
                                    is_supplementary=is_likely_supplementary(fname),
                                )
                            )
                        else:
                            landing_pages.append(u)
                    if not files and landing_pages:
                        files.extend(self._discover_files_from_landing_page(landing_pages[0]))

                    dates = extract_dublin_core_dates(dc_map)
                    if datestamp and "modification" not in dates:
                        dates["modification"] = parse_academic_date(
                            datestamp,
                            source_field="oai:header/datestamp",
                            provenance_note="OAI-PMH record datestamp",
                        )

                    col_ext = set_spec or (rec_sets[0] if rec_sets else "all_records")
                    comm_ext = col_ext.split(":", 1)[0] if col_ext and ":" in col_ext else None
                    sub = DiscoveredSubmission(
                        external_id=oai_id,
                        title=title,
                        submission_url=sub_url,
                        community_external_id=comm_ext,
                        collection_external_id=col_ext,
                        persistent_id=oai_id,
                        doi=doi,
                        handle=handle,
                        authors=dc_map.get("dc.creator", []),
                        supervisors=dc_map.get("dc.contributor", []),
                        abstract=(dc_map.get("dc.description") or [None])[0],
                        keywords=dc_map.get("dc.subject", []),
                        document_type=(dc_map.get("dc.type") or [None])[0],
                        language=(dc_map.get("dc.language") or [None])[0],
                        license_name=(dc_map.get("dc.rights") or [None])[0],
                        rights_statement=(dc_map.get("dc.rights") or [None])[0],
                        dates=dates,
                        files=files,
                        raw_metadata={"oai_identifier": oai_id, "datestamp": datestamp, "sets": rec_sets, "dc": dc_map},
                        last_modified_remote=datestamp or None,
                    )
                    if on_progress:
                        on_progress(sub.title)
                    yield sub
                    yielded += 1
                    if max_items and yielded >= max_items:
                        return

                tok_el = root.find(".//oai:resumptionToken", OAI_NS)
                token = (tok_el.text or "").strip() if tok_el is not None else ""
                if not token:
                    break
