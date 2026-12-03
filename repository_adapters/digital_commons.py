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
    extract_dublin_core_dates,
    infer_format_from_name_or_mime,
    is_likely_supplementary,
)
from repository_adapters.oai_pmh import OaiPmhAdapter

logger = logging.getLogger(__name__)


class DigitalCommonsAdapter(BaseRepositoryAdapter):
    platform_type = "digital_commons"
    discovery_strategy = "oai_pmh"

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        if self.detection.oai_pmh_url:
            res = OaiPmhAdapter(self.client, self.detection).discover_hierarchy()
            if res.communities or res.collections:
                return res

        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        base = self.detection.base_url.rstrip("/")
        for candidate in (f"{base}/communities.html", self.detection.entry_url):
            try:
                resp = self.client.get(candidate)
                if resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.text, "lxml")
                seen: Set[str] = set()
                for a in soup.select("#communities a[href], .community a[href], ul.communities a[href], main a[href]"):
                    href = a["href"].strip()
                    if not href or href.startswith("#") or "mailto:" in href:
                        continue
                    abs_url = urljoin(candidate, href)
                    slug = href.strip("/").split("/")[0]
                    if not slug or slug in seen or slug.endswith(".html"):
                        continue
                    seen.add(slug)
                    collections.append(
                        DiscoveredCollection(
                            external_id=slug,
                            name=a.get_text(" ", strip=True) or slug,
                            url=abs_url,
                        )
                    )
                if collections:
                    break
            except Exception as exc:
                logger.debug("Digital Commons HTML hierarchy check failed for %s: %s", candidate, exc)

        if not collections:
            collections.append(
                DiscoveredCollection(external_id="all_publications", name="All Repository Works", url=self.detection.entry_url)
            )
        return HierarchyDiscoveryResult(communities=communities, collections=collections)

    def _parse_article_html(self, url: str, html: str, collection_id: Optional[str]) -> Optional[DiscoveredSubmission]:
        soup = BeautifulSoup(html, "lxml")
        meta_map: Dict[str, List[str]] = {}
        for m in soup.find_all("meta"):
            name = (m.get("name") or m.get("property") or "").strip().lower()
            content = (m.get("content") or "").strip()
            if name and content:
                meta_map.setdefault(name, []).append(content)

        title = (
            (meta_map.get("bepress_citation_title") or meta_map.get("citation_title") or meta_map.get("dc.title") or [None])[0]
            or (soup.title.string.strip() if soup.title and soup.title.string else None)
        )
        if not title:
            return None

        authors = meta_map.get("bepress_citation_author") or meta_map.get("citation_author") or meta_map.get("dc.creator") or []
        pdf_urls = meta_map.get("bepress_citation_pdf_url") or meta_map.get("citation_pdf_url") or []
        files: List[DiscoveredFile] = []
        seen_urls: Set[str] = set()
        for pu in pdf_urls:
            abs_u = urljoin(url, pu)
            if abs_u in seen_urls:
                continue
            seen_urls.add(abs_u)
            fname = abs_u.split("?")[0].rstrip("/").split("/")[-1] or "document.pdf"
            if "." not in fname:
                fname = f"{fname}.pdf"
            files.append(
                DiscoveredFile(
                    external_id=abs_u,
                    original_filename=fname,
                    download_url=abs_u,
                    mime_type="application/pdf",
                    detected_format="pdf",
                    is_supplementary=is_likely_supplementary(fname, None, "application/pdf"),
                )
            )
        if not files:
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "viewcontent.cgi" in href or re.search(r"\.(pdf|docx?)(\?|$)", href, re.I):
                    abs_u = urljoin(url, href)
                    if abs_u in seen_urls:
                        continue
                    seen_urls.add(abs_u)
                    fname = "document.pdf" if "viewcontent.cgi" in href else abs_u.split("?")[0].rstrip("/").split("/")[-1]
                    files.append(
                        DiscoveredFile(
                            external_id=abs_u,
                            original_filename=fname,
                            download_url=abs_u,
                            detected_format=infer_format_from_name_or_mime(fname) if "." in fname else "pdf",
                            is_supplementary=is_likely_supplementary(fname),
                        )
                    )

        dates = extract_dublin_core_dates(meta_map)
        if "publication" not in dates:
            pub_raw = (meta_map.get("bepress_citation_date") or meta_map.get("citation_publication_date") or [None])[0]
            if pub_raw:
                dates["publication"] = parse_academic_date(pub_raw, source_field="bepress_citation_date")
        if "availability" not in dates:
            on_raw = (meta_map.get("bepress_citation_online_date") or meta_map.get("citation_online_date") or [None])[0]
            if on_raw:
                dates["availability"] = parse_academic_date(on_raw, source_field="bepress_citation_online_date")

        doi = (meta_map.get("bepress_citation_doi") or meta_map.get("citation_doi") or [None])[0]
        return DiscoveredSubmission(
            external_id=url,
            title=title,
            submission_url=url,
            collection_external_id=collection_id,
            persistent_id=f"doi:{doi}" if doi else url,
            doi=doi,
            authors=authors,
            abstract=(meta_map.get("description") or meta_map.get("bepress_citation_abstract") or [None])[0],
            keywords=[k.strip() for k in ",".join(meta_map.get("keywords", [])).split(",") if k.strip()],
            document_type=(meta_map.get("bepress_citation_dissertation_name") or meta_map.get("dc.type") or [None])[0],
            license_name=(meta_map.get("dc.rights") or [None])[0],
            dates=dates,
            files=files,
            raw_metadata=meta_map,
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
        if self.detection.oai_pmh_url:
            oai = OaiPmhAdapter(self.client, self.detection)
            yielded_any = False
            for sub in oai.iter_submissions(
                community_external_ids=community_external_ids,
                collection_external_ids=collection_external_ids,
                since_iso=since_iso,
                max_items=max_items,
                on_progress=on_progress,
            ):
                yielded_any = True
                yield sub
            if yielded_any:
                return

        # HTML crawl fallback for Digital Commons pages
        hierarchy = self.discover_hierarchy()
        allowed = set(collection_external_ids or [])
        targets = [c for c in hierarchy.collections if not allowed or c.external_id in allowed]
        yielded = 0
        seen_pages: Set[str] = set()
        for col in targets:
            if not col.url:
                continue
            try:
                resp = self.client.get(col.url)
                if resp.status_code != 200:
                    continue
                # Check if target itself is an article page
                single = self._parse_article_html(col.url, resp.text, col.external_id)
                if single and single.files:
                    yield single
                    yielded += 1
                    if max_items and yielded >= max_items:
                        return
                    continue
                soup = BeautifulSoup(resp.text, "lxml")
                for a in soup.find_all("a", href=True):
                    abs_url = urljoin(col.url, a["href"])
                    if abs_url in seen_pages or not abs_url.startswith(self.detection.base_url):
                        continue
                    if re.search(r"/\d+/?$", abs_url):
                        seen_pages.add(abs_url)
                        art_resp = self.client.get(abs_url)
                        if art_resp.status_code == 200:
                            sub = self._parse_article_html(abs_url, art_resp.text, col.external_id)
                            if sub:
                                if on_progress:
                                    on_progress(sub.title)
                                yield sub
                                yielded += 1
                                if max_items and yielded >= max_items:
                                    return
            except Exception as exc:
                logger.warning("Digital Commons crawl error on %s: %s", col.url, exc)
