from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from collections import deque
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from backend.app.services.date_service import parse_academic_date
from backend.app.services.thesis_guardrails import (
    classify_academic_scholarly_submission,
    is_blocked_non_academic_url,
)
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
    is_non_document_asset,
)

logger = logging.getLogger(__name__)

DOCUMENT_EXT_RE = re.compile(r"\.(pdf|docx?|txt|rtf|odt)(\?.*)?$", re.IGNORECASE)


def parse_structured_html_submission(
    url: str,
    html: str,
    collection_external_id: Optional[str] = None,
) -> Optional[DiscoveredSubmission]:
    """Extract scholarly metadata & document links from citation_*, DC.*, JSON-LD, and links."""
    # Block administrative corporate URLs (tenders, service forms, KUCCPS downloads, fee structures, vacancies, brochures, etc.)
    blocked_page, _reason = is_blocked_non_academic_url(url)
    if blocked_page:
        return None

    soup = BeautifulSoup(html, "lxml")

    # Meta tags
    meta_map: Dict[str, List[str]] = {}
    for m in soup.find_all("meta"):
        key = (m.get("name") or m.get("property") or "").strip().lower()
        val = (m.get("content") or "").strip()
        if key and val:
            meta_map.setdefault(key, []).append(val)

    # JSON-LD extraction
    json_ld_records: List[Dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            loaded = json.loads(script.string or "")
            if isinstance(loaded, dict):
                json_ld_records.append(loaded)
            elif isinstance(loaded, list):
                json_ld_records.extend([x for x in loaded if isinstance(x, dict)])
        except Exception:
            continue

    ld = next(
        (
            r
            for r in json_ld_records
            if str(r.get("@type", "")).lower() in {"scholarlyarticle", "thesis", "article", "creativework", "dataset", "report"}
        ),
        json_ld_records[0] if json_ld_records else {},
    )

    files: List[DiscoveredFile] = []
    seen_file_urls: Set[str] = set()

    for pdf_url in meta_map.get("citation_pdf_url", []) + meta_map.get("bepress_citation_pdf_url", []):
        abs_u = urljoin(url, pdf_url)
        if abs_u not in seen_file_urls:
            seen_file_urls.add(abs_u)
            fname = abs_u.split("?")[0].rstrip("/").split("/")[-1] or "document.pdf"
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

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith("#") or href.startswith("javascript:") or href.startswith("mailto:"):
            continue
        abs_u = urljoin(url, href)
        if DOCUMENT_EXT_RE.search(abs_u) or "/bitstream/" in abs_u or "/download/" in abs_u:
            if abs_u in seen_file_urls:
                continue
            seen_file_urls.add(abs_u)
            fname = abs_u.split("?")[0].rstrip("/").split("/")[-1] or "document.pdf"
            if is_non_document_asset(fname):
                continue
            blocked_file, _bf_reason = is_blocked_non_academic_url(abs_u, filename=fname, title=a.get_text(" ", strip=True))
            if blocked_file:
                continue
            fmt = infer_format_from_name_or_mime(fname)
            files.append(
                DiscoveredFile(
                    external_id=abs_u,
                    original_filename=fname,
                    download_url=abs_u,
                    detected_format=fmt if fmt != "unknown" else "pdf",
                    is_supplementary=is_likely_supplementary(fname),
                )
            )

    has_scholarly_meta = any(
        k in meta_map for k in ("citation_title", "dc.title", "dcterms.title", "bepress_citation_title")
    ) or bool(ld.get("headline") or ld.get("name"))

    if not files and not has_scholarly_meta:
        return None

    title = (
        (meta_map.get("citation_title") or meta_map.get("dc.title") or meta_map.get("dcterms.title") or [None])[0]
        or ld.get("headline")
        or ld.get("name")
        or (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else None)
        or (soup.title.string.strip() if soup.title and soup.title.string else None)
        or url
    )

    is_scholarly, _sch_reason = classify_academic_scholarly_submission(
        url=url,
        title=title,
        dc_meta=meta_map,
        platform_type="custom_web",
        handle=None,
    )
    if not is_scholarly:
        return None

    authors = meta_map.get("citation_author") or meta_map.get("dc.creator") or meta_map.get("author") or []
    if not authors and ld.get("author"):
        raw_auth = ld["author"] if isinstance(ld["author"], list) else [ld["author"]]
        for a_item in raw_auth:
            if isinstance(a_item, dict) and a_item.get("name"):
                authors.append(str(a_item["name"]))
            elif isinstance(a_item, str):
                authors.append(a_item)

    supervisors = meta_map.get("dc.contributor.advisor") or meta_map.get("dc.contributor.supervisor") or []
    abstract = (
        (meta_map.get("citation_abstract") or meta_map.get("dc.description.abstract") or meta_map.get("description") or [None])[0]
        or ld.get("abstract")
        or ld.get("description")
    )
    keywords = meta_map.get("citation_keywords") or meta_map.get("dc.subject") or []
    if len(keywords) == 1 and ("," in keywords[0] or ";" in keywords[0]):
        keywords = [k.strip() for k in re.split(r"[,;]", keywords[0]) if k.strip()]

    dates = extract_dublin_core_dates(meta_map)
    if "publication" not in dates and ld.get("datePublished"):
        dates["publication"] = parse_academic_date(ld["datePublished"], source_field="jsonld.datePublished")
    if "submission" not in dates and ld.get("dateCreated"):
        dates["submission"] = parse_academic_date(ld["dateCreated"], source_field="jsonld.dateCreated")
    if "modification" not in dates and ld.get("dateModified"):
        dates["modification"] = parse_academic_date(ld["dateModified"], source_field="jsonld.dateModified")

    doi = (meta_map.get("citation_doi") or meta_map.get("dc.identifier.doi") or [None])[0]
    license_name = (meta_map.get("dc.rights") or [None])[0] or (ld.get("license") if isinstance(ld.get("license"), str) else None)

    return DiscoveredSubmission(
        external_id=url,
        title=title,
        submission_url=url,
        collection_external_id=collection_external_id,
        persistent_id=f"doi:{doi}" if doi else url,
        doi=doi,
        authors=authors,
        supervisors=supervisors,
        abstract=abstract,
        keywords=keywords,
        department=(meta_map.get("citation_dissertation_institution") or meta_map.get("dc.publisher") or [None])[0],
        document_type=(meta_map.get("dc.type") or [None])[0] or ld.get("@type"),
        language=(meta_map.get("citation_language") or meta_map.get("dc.language") or [None])[0] or ld.get("inLanguage"),
        license_name=license_name,
        rights_statement=license_name,
        dates=dates,
        files=files,
        raw_metadata={"meta": meta_map, "json_ld": ld},
    )


def render_page_with_playwright(url: str, timeout_ms: int = 25000, user_agent: Optional[str] = None) -> Optional[str]:
    """Optional Playwright browser automation fallback for JS-rendered public repositories.
    Never bypasses authentication or CAPTCHAs."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("Playwright is not installed; skipping JS browser fallback for %s", url)
        return None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(user_agent=user_agent) if user_agent else browser.new_context()
            page = context.new_page()
            page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            html = page.content()
            browser.close()
            return html
    except Exception as exc:
        logger.warning("Playwright rendering failed for %s: %s", url, exc)
        return None


try:
    import scrapy

    class AcademicRepositorySpider(scrapy.Spider):
        """Reusable Scrapy spider for institutional HTML repository crawling."""

        name = "arh_institutional_spider"
        custom_settings = {
            "ROBOTSTXT_OBEY": True,
            "CONCURRENT_REQUESTS": 2,
            "DOWNLOAD_DELAY": 1.0,
            "LOG_ENABLED": False,
        }

        def __init__(self, start_url: str, collected: Optional[List[DiscoveredSubmission]] = None, max_pages: int = 50, *args: Any, **kwargs: Any):
            super().__init__(*args, **kwargs)
            self.start_urls = [start_url]
            parsed = urlparse(start_url)
            self.allowed_domains = [parsed.hostname] if parsed.hostname else []
            self.collected = collected if collected is not None else []
            self.max_pages = max_pages
            self.pages_visited = 0

        def parse(self, response: Any) -> Iterable[Any]:
            self.pages_visited += 1
            sub = parse_structured_html_submission(response.url, response.text)
            if sub and sub.files:
                self.collected.append(sub)
            if self.pages_visited >= self.max_pages:
                return
            for href in response.css("a::attr(href)").getall():
                if href and not href.startswith("#") and not DOCUMENT_EXT_RE.search(href):
                    yield response.follow(href, callback=self.parse)
except ImportError:
    AcademicRepositorySpider = None  # type: ignore[assignment]


class CustomWebAdapter(BaseRepositoryAdapter):
    platform_type = "custom_web"
    discovery_strategy = "structured_sitemap"

    def _discover_sitemap_urls(self) -> List[str]:
        base = self.detection.base_url.rstrip("/")
        candidates = [f"{base}/sitemap.xml", f"{base}/sitemap_index.xml"]
        urls: List[str] = []
        visited_sitemaps: Set[str] = set()
        queue = deque(candidates)

        while queue and len(urls) < 50000:
            sm_url = queue.popleft()
            if sm_url in visited_sitemaps:
                continue
            visited_sitemaps.add(sm_url)
            try:
                resp = self.client.get(sm_url, timeout=20)
                if resp.status_code != 200 or "xml" not in (resp.headers.get("content-type") or "").lower() and "<urlset" not in resp.text and "<sitemapindex" not in resp.text:
                    continue
                root = ET.fromstring(resp.content)
                for loc in root.iter():
                    if loc.tag.endswith("loc") and loc.text:
                        val = loc.text.strip()
                        if val.endswith(".xml") and "sitemap" in val.lower():
                            queue.append(val)
                        else:
                            urls.append(val)
                            if len(urls) >= 50000:
                                break
            except Exception:
                continue
        return urls

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        communities: List[DiscoveredCommunity] = []
        collections: List[DiscoveredCollection] = []
        direct_submissions: List[DiscoveredSubmission] = []

        entry = self.detection.entry_url
        try:
            resp = self.client.get(entry)
            html = resp.text if resp.status_code == 200 else ""
        except Exception as exc:
            return HierarchyDiscoveryResult(warnings=[f"Failed fetching entry URL: {exc}"])

        # Check if JS-rendered empty shell -> optional Playwright fallback
        if self.detection.discovery_strategy == "browser_automation" or (
            html and len(BeautifulSoup(html, "lxml").get_text(strip=True)) < 80 and "<script" in html.lower()
        ):
            rendered = render_page_with_playwright(entry, user_agent=self.client.user_agent)
            if rendered:
                html = rendered

        single = parse_structured_html_submission(entry, html)
        if single and single.files and self.detection.scope_type == "submission":
            direct_submissions.append(single)
            return HierarchyDiscoveryResult(communities, collections, direct_submissions)

        # Look for collection/category links on entry page
        # Block administrative corporate URLs (tenders, service forms, KUCCPS downloads, fee structures, vacancies, brochures, etc.)
    blocked_page, _reason = is_blocked_non_academic_url(url)
    if blocked_page:
        return None

    soup = BeautifulSoup(html, "lxml")
        entry_origin = f"{urlparse(entry).scheme}://{urlparse(entry).netloc}"
        seen: Set[str] = set()
        for a in soup.select("nav a[href], .collections a[href], .communities a[href], section a[href], ul a[href]"):
            href = a["href"].strip()
            if not href or href.startswith("#") or href.startswith("mailto:") or DOCUMENT_EXT_RE.search(href):
                continue
            abs_u = urljoin(entry, href)
            if not abs_u.startswith(entry_origin) or abs_u == entry or abs_u in seen:
                continue
            if any(kw in abs_u.lower() for kw in ("collection", "community", "department", "faculty", "school", "thesis", "dissertation", "archive", "browse")):
                seen.add(abs_u)
                collections.append(
                    DiscoveredCollection(
                        external_id=abs_u,
                        name=a.get_text(" ", strip=True) or abs_u.rstrip("/").split("/")[-1],
                        url=abs_u,
                    )
                )

        if not collections:
            collections.append(
                DiscoveredCollection(
                    external_id=entry,
                    name=f"{self.detection.repository_name} Scope",
                    url=entry,
                )
            )
        return HierarchyDiscoveryResult(communities=communities, collections=collections, direct_submissions=direct_submissions)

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
        origin = f"{urlparse(self.detection.entry_url).scheme}://{urlparse(self.detection.entry_url).netloc}"
        queue: deque[Tuple[str, Optional[str], int]] = deque()
        visited: Set[str] = set()

        # Priority 3: Sitemap URLs if crawling full repository
        if not collection_external_ids and self.detection.scope_type == "repository":
            for sm_u in self._discover_sitemap_urls():
                if sm_u.startswith(origin) and not is_blocked_non_academic_url(sm_u)[0]:
                    queue.append((sm_u, self.detection.entry_url, 0))

        seeds = collection_external_ids or [self.detection.entry_url]
        for seed in seeds:
            if seed.startswith("http://") or seed.startswith("https://"):
                if not is_blocked_non_academic_url(seed)[0]:
                    queue.append((seed, seed, 0))
            else:
                queue.append((self.detection.entry_url, seed, 0))

        yielded = 0
        max_pages = max(max_items * 4, 200) if max_items else 5000
        pages_fetched = 0

        while queue and pages_fetched < max_pages:
            page_url, col_ext, depth = queue.popleft()
            norm_url = page_url.split("#")[0]
            if norm_url in visited or not norm_url.startswith(origin):
                continue
            if is_blocked_non_academic_url(norm_url)[0]:
                continue
            visited.add(norm_url)

            try:
                resp = self.client.get(norm_url)
            except Exception as exc:
                logger.debug("Skipping %s: %s", norm_url, exc)
                continue
            pages_fetched += 1
            if resp.status_code != 200:
                continue
            ctype = (resp.headers.get("content-type") or "").lower()
            if "html" not in ctype:
                continue

            html = resp.text
            if self.detection.discovery_strategy == "browser_automation" or (
                len(BeautifulSoup(html, "lxml").get_text(strip=True)) < 80 and "<script" in html.lower()
            ):
                rendered = render_page_with_playwright(norm_url, user_agent=self.client.user_agent)
                if rendered:
                    html = rendered

            sub = parse_structured_html_submission(norm_url, html, col_ext)
            if sub and sub.files:
                pub_d = sub.dates.get("publication") or sub.dates.get("accession") or sub.dates.get("availability")
                yr = pub_d.year if pub_d else None
                if (max_year is not None and yr is not None and yr > max_year) or (min_year is not None and yr is not None and yr < min_year):
                    pass
                else:
                    if on_progress:
                        on_progress(sub.title)
                    yield sub
                    yielded += 1
                    if max_items and yielded >= max_items:
                        return

            if depth >= 4:
                continue

            # Block administrative corporate URLs (tenders, service forms, KUCCPS downloads, fee structures, vacancies, brochures, etc.)
    blocked_page, _reason = is_blocked_non_academic_url(url)
    if blocked_page:
        return None

    soup = BeautifulSoup(html, "lxml")
            # Follow pagination links and submission links
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if not href or href.startswith("#") or href.startswith("mailto:") or DOCUMENT_EXT_RE.search(href):
                    continue
                abs_u = urljoin(norm_url, href).split("#")[0]
                if not abs_u.startswith(origin) or abs_u in visited:
                    continue
                rel = a.get("rel") or []
                text_l = a.get_text(" ", strip=True).lower()
                is_pagination = "next" in [r.lower() for r in rel] or text_l in {"next", "next >", "»"} or "page=" in abs_u.lower()
                next_depth = depth if is_pagination else depth + 1
                if is_pagination or depth < 2:
                    queue.append((abs_u, col_ext, next_depth))
