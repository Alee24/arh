from __future__ import annotations

import logging
import re
from typing import List, Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from repository_adapters.base import PlatformDetectionResult, SafeHttpClient

logger = logging.getLogger(__name__)

DIRECT_DOC_EXT_RE = re.compile(r"\.(pdf|docx?|txt|rtf|odt)(\?.*)?$", re.IGNORECASE)


def _infer_scope_type(url: str) -> str:
    lower = url.lower()
    if DIRECT_DOC_EXT_RE.search(lower):
        return "direct_link"
    if any(seg in lower for seg in ("/items/", "/records/", "/id/eprint/", "/bitstream/")):
        return "submission"
    if "/collections/" in lower or "/collection/" in lower:
        return "collection"
    if "/subcommunities/" in lower:
        return "subcommunity"
    if "/communities/" in lower or "/community/" in lower:
        return "community"
    if "/handle/" in lower:
        return "community"  # refined during hierarchy resolution
    return "repository"


def _derive_institution_name(hostname: str, title: Optional[str] = None) -> str:
    if title:
        cleaned = re.sub(r"\s*[-|:]\s*(DSpace|Home|Repository|Digital Commons|EPrints).*$", "", title, flags=re.I).strip()
        if 3 <= len(cleaned) <= 100:
            return cleaned
    parts = [p for p in hostname.lower().split(".") if p not in {"www", "repo", "repository", "ir", "dspace", "erepository", "digital", "lib", "library"}]
    if parts:
        return parts[0].replace("-", " ").title()
    return hostname


def detect_repository_platform(
    entry_url: str,
    client: SafeHttpClient,
) -> PlatformDetectionResult:
    """Detect repository platform and select harvesting strategy in required priority order:
    1. Official repository REST API (DSpace 7/8, DSpace 5/6, InvenioRDM, EPrints)
    2. OAI-PMH metadata harvesting
    3. Structured metadata and sitemap discovery
    4. HTML crawling
    5. Browser automation where necessary and permitted
    """
    parsed = urlparse(entry_url.strip())
    origin = f"{parsed.scheme}://{parsed.netloc}"
    scope_type = _infer_scope_type(entry_url)
    notes: List[str] = []

    robots_allowed, crawl_delay, robots_summary = client.check_robots(entry_url)
    if not robots_allowed:
        notes.append("Entry URL is disallowed by robots.txt; automated harvesting will be blocked.")

    # Direct academic document link check
    if scope_type == "direct_link":
        status = None
        conn_ok = True
        try:
            r = client.head(entry_url, check_robots=False)
            status = r.status_code
            conn_ok = status < 400
        except Exception as exc:
            conn_ok = False
            notes.append(f"HEAD check failed: {exc}")
        inst = _derive_institution_name(parsed.hostname or "direct")
        return PlatformDetectionResult(
            platform_type="direct_link",
            discovery_strategy="direct_link",
            base_url=origin,
            entry_url=entry_url,
            scope_type="direct_link",
            repository_name=f"{inst} Direct Document",
            institution_name=inst,
            robots_allowed=robots_allowed,
            robots_crawl_delay=crawl_delay,
            robots_policy_summary=robots_summary,
            connection_ok=conn_ok,
            http_status=status,
            confidence=0.98,
            notes=notes,
        )

    # Probe entry URL
    entry_html = ""
    entry_ctype = ""
    http_status = None
    conn_ok = False
    page_title: Optional[str] = None
    try:
        resp = client.get(entry_url, check_robots=False)
        http_status = resp.status_code
        conn_ok = http_status < 500
        entry_ctype = (resp.headers.get("content-type") or "").lower()
        if "pdf" in entry_ctype or "msword" in entry_ctype or "wordprocessingml" in entry_ctype:
            inst = _derive_institution_name(parsed.hostname or "direct")
            return PlatformDetectionResult(
                platform_type="direct_link",
                discovery_strategy="direct_link",
                base_url=origin,
                entry_url=entry_url,
                scope_type="direct_link",
                repository_name=f"{inst} Direct Document",
                institution_name=inst,
                robots_allowed=robots_allowed,
                robots_crawl_delay=crawl_delay,
                robots_policy_summary=robots_summary,
                connection_ok=True,
                http_status=http_status,
                confidence=0.98,
                notes=["Detected direct academic document by Content-Type."],
            )
        if "xml" in entry_ctype and ("OAI-PMH" in resp.text or "oai-pmh" in resp.text.lower()):
            inst = _derive_institution_name(parsed.hostname or "oai")
            return PlatformDetectionResult(
                platform_type="oai_pmh",
                discovery_strategy="oai_pmh",
                base_url=origin,
                entry_url=entry_url,
                scope_type="repository",
                repository_name=f"{inst} OAI-PMH Repository",
                institution_name=inst,
                oai_pmh_url=entry_url.split("?")[0],
                robots_allowed=robots_allowed,
                robots_crawl_delay=crawl_delay,
                robots_policy_summary=robots_summary,
                connection_ok=True,
                http_status=http_status,
                confidence=0.95,
                notes=["Detected direct OAI-PMH endpoint."],
            )
        entry_html = resp.text
        if "html" in entry_ctype:
            soup = BeautifulSoup(entry_html, "lxml")
            if soup.title and soup.title.string:
                page_title = soup.title.string.strip()
    except Exception as exc:
        notes.append(f"Initial fetch error: {exc}")

    inst_name = _derive_institution_name(parsed.hostname or "repository", page_title)
    repo_name = page_title or f"{inst_name} Institutional Repository"
    if client.ssl_fallback_hosts:
        notes.append(
            "Remote server presented an incomplete TLS certificate chain; fell back to unverified HTTPS for public read-only access."
        )

    # PRIORITY 1: Official Repository REST APIs
    # 1a. DSpace 7/8 (/server/api)
    for api_candidate in (f"{origin}/server/api", f"{origin}/api"):
        try:
            r = client.get(api_candidate, headers={"Accept": "application/json"}, check_robots=False, timeout=8)
            if r.status_code == 200 and "json" in (r.headers.get("content-type") or "").lower():
                payload = r.json()
                if isinstance(payload, dict) and (
                    "dspaceVersion" in payload
                    or "dspaceUI" in payload
                    or ("_links" in payload and any(k in payload["_links"] for k in ("communities", "collections", "discover")))
                ):
                    notes.append(f"Detected DSpace 7/8 REST API at {api_candidate}")
                    return PlatformDetectionResult(
                        platform_type="dspace_7_8",
                        discovery_strategy="rest_api",
                        base_url=origin,
                        entry_url=entry_url,
                        scope_type=scope_type,
                        repository_name=payload.get("dspaceName") or repo_name,
                        institution_name=inst_name,
                        api_base_url=api_candidate,
                        oai_pmh_url=f"{origin}/server/oai/request",
                        robots_allowed=robots_allowed,
                        robots_crawl_delay=crawl_delay,
                        robots_policy_summary=robots_summary,
                        connection_ok=True,
                        http_status=http_status or 200,
                        confidence=0.98,
                        notes=notes,
                    )
        except Exception:
            pass

    # 1b. DSpace 5/6 (/rest/status or /rest/communities)
    for d6_probe in (f"{origin}/rest/status", f"{origin}/rest/communities?limit=1"):
        try:
            r = client.get(d6_probe, headers={"Accept": "application/json"}, check_robots=False, timeout=8)
            if r.status_code == 200 and "json" in (r.headers.get("content-type") or "").lower():
                payload = r.json()
                if (isinstance(payload, dict) and ("okay" in payload or "apiVersion" in payload)) or (
                    isinstance(payload, list) and (not payload or "handle" in payload[0] or "type" in payload[0])
                ):
                    notes.append(f"Detected DSpace 5/6 REST API at {origin}/rest")
                    return PlatformDetectionResult(
                        platform_type="dspace_5_6",
                        discovery_strategy="rest_api",
                        base_url=origin,
                        entry_url=entry_url,
                        scope_type=scope_type,
                        repository_name=repo_name,
                        institution_name=inst_name,
                        api_base_url=f"{origin}/rest",
                        oai_pmh_url=f"{origin}/oai/request",
                        robots_allowed=robots_allowed,
                        robots_crawl_delay=crawl_delay,
                        robots_policy_summary=robots_summary,
                        connection_ok=True,
                        http_status=http_status or 200,
                        confidence=0.95,
                        notes=notes,
                    )
        except Exception:
            pass

    # 1b-html. DSpace 4/5/6 XMLUI or JSPUI detected via HTML markers (when /rest API is disabled/restricted)
    lower_html = entry_html.lower()
    is_dspace_html = any(
        marker in lower_html
        for marker in (
            'content="dspace',
            "dspace-",
            "ds-community-list",
            "aspect_artifactbrowser",
            "/community-list",
            "xmlui",
            "jspui",
            "dspace software",
        )
    ) or ("/handle/" in entry_url.lower() and ("/bitstream/" in lower_html or "dspace" in lower_html or "dc." in lower_html))
    if is_dspace_html:
        oai_url = None
        for oai_p in ("/oai/request", "/server/oai/request"):
            try:
                ro = client.get(f"{origin}{oai_p}", params={"verb": "Identify"}, check_robots=False, timeout=7)
                if ro.status_code == 200 and "<OAI-PMH" in ro.text:
                    oai_url = f"{origin}{oai_p}"
                    break
            except Exception:
                pass
        notes.append(
            "Detected DSpace XMLUI/JSPUI repository; using structured HTML hierarchy (/community-list & /handle/) discovery"
            + (f" with OAI-PMH ({oai_url})." if oai_url else ".")
        )
        return PlatformDetectionResult(
            platform_type="dspace_5_6",
            discovery_strategy="html_crawl",
            base_url=origin,
            entry_url=entry_url,
            scope_type=scope_type,
            repository_name=repo_name,
            institution_name=inst_name,
            api_base_url=None,
            oai_pmh_url=oai_url,
            robots_allowed=robots_allowed,
            robots_crawl_delay=crawl_delay,
            robots_policy_summary=robots_summary,
            connection_ok=conn_ok,
            http_status=http_status or 200,
            confidence=0.92,
            notes=notes,
        )

    # 1c. InvenioRDM (/api/records)
    try:
        r = client.get(f"{origin}/api/records", params={"size": 1}, headers={"Accept": "application/json"}, check_robots=False, timeout=8)
        if r.status_code == 200 and "json" in (r.headers.get("content-type") or "").lower():
            payload = r.json()
            if isinstance(payload, dict) and "hits" in payload and isinstance(payload["hits"], dict):
                notes.append(f"Detected InvenioRDM REST API at {origin}/api")
                return PlatformDetectionResult(
                    platform_type="invenio_rdm",
                    discovery_strategy="rest_api",
                    base_url=origin,
                    entry_url=entry_url,
                    scope_type=scope_type,
                    repository_name=repo_name,
                    institution_name=inst_name,
                    api_base_url=f"{origin}/api",
                    oai_pmh_url=f"{origin}/oai2d",
                    robots_allowed=robots_allowed,
                    robots_crawl_delay=crawl_delay,
                    robots_policy_summary=robots_summary,
                    connection_ok=True,
                    http_status=http_status or 200,
                    confidence=0.95,
                    notes=notes,
                )
    except Exception:
        pass

    # 1d. EPrints HTML / REST / OAI detection
    is_eprints_html = 'content="eprints' in lower_html or "ep_tm_" in lower_html or "/cgi/oai2" in lower_html
    if is_eprints_html:
        oai_url = f"{origin}/cgi/oai2"
        notes.append("Detected EPrints repository markers in HTML.")
        return PlatformDetectionResult(
            platform_type="eprints",
            discovery_strategy="rest_api",
            base_url=origin,
            entry_url=entry_url,
            scope_type=scope_type,
            repository_name=repo_name,
            institution_name=inst_name,
            api_base_url=f"{origin}/rest/eprint/",
            oai_pmh_url=oai_url,
            robots_allowed=robots_allowed,
            robots_crawl_delay=crawl_delay,
            robots_policy_summary=robots_summary,
            connection_ok=conn_ok,
            http_status=http_status,
            confidence=0.90,
            notes=notes,
        )

    # 1e. Digital Commons / bepress markers
    is_digital_commons = "bepress_citation" in lower_html or "digital commons" in lower_html or "/do/oai/" in lower_html
    if is_digital_commons:
        oai_url = None
        try:
            r = client.get(f"{origin}/do/oai/", params={"verb": "Identify"}, check_robots=False, timeout=10)
            if r.status_code == 200 and "OAI-PMH" in r.text:
                oai_url = f"{origin}/do/oai/"
        except Exception:
            pass
        notes.append("Detected Digital Commons / bepress repository.")
        return PlatformDetectionResult(
            platform_type="digital_commons",
            discovery_strategy="oai_pmh" if oai_url else "structured_sitemap",
            base_url=origin,
            entry_url=entry_url,
            scope_type=scope_type,
            repository_name=repo_name,
            institution_name=inst_name,
            oai_pmh_url=oai_url,
            robots_allowed=robots_allowed,
            robots_crawl_delay=crawl_delay,
            robots_policy_summary=robots_summary,
            connection_ok=conn_ok,
            http_status=http_status,
            confidence=0.90,
            notes=notes,
        )

    # PRIORITY 2: OAI-PMH Discovery
    for oai_path in ("/oai/request", "/server/oai/request", "/cgi/oai2", "/do/oai/", "/oai2d", "/oai"):
        oai_candidate = f"{origin}{oai_path}"
        try:
            r = client.get(oai_candidate, params={"verb": "Identify"}, check_robots=False, timeout=10)
            if r.status_code == 200 and "<OAI-PMH" in r.text:
                notes.append(f"Detected OAI-PMH 2.0 endpoint at {oai_candidate}")
                return PlatformDetectionResult(
                    platform_type="oai_pmh",
                    discovery_strategy="oai_pmh",
                    base_url=origin,
                    entry_url=entry_url,
                    scope_type=scope_type,
                    repository_name=repo_name,
                    institution_name=inst_name,
                    oai_pmh_url=oai_candidate,
                    robots_allowed=robots_allowed,
                    robots_crawl_delay=crawl_delay,
                    robots_policy_summary=robots_summary,
                    connection_ok=True,
                    http_status=http_status or 200,
                    confidence=0.92,
                    notes=notes,
                )
        except Exception:
            pass

    # PRIORITY 3: Structured Metadata & Sitemap Discovery
    has_sitemap = False
    try:
        sm = client.get(f"{origin}/sitemap.xml", check_robots=False, timeout=10)
        has_sitemap = sm.status_code == 200 and ("<urlset" in sm.text or "<sitemapindex" in sm.text)
    except Exception:
        pass

    has_structured_meta = any(
        marker in lower_html for marker in ("citation_title", "dc.title", "dcterms.title", "application/ld+json")
    )
    if has_sitemap or has_structured_meta:
        notes.append("Using structured metadata and sitemap discovery.")
        return PlatformDetectionResult(
            platform_type="custom_web",
            discovery_strategy="structured_sitemap",
            base_url=origin,
            entry_url=entry_url,
            scope_type=scope_type,
            repository_name=repo_name,
            institution_name=inst_name,
            robots_allowed=robots_allowed,
            robots_crawl_delay=crawl_delay,
            robots_policy_summary=robots_summary,
            connection_ok=conn_ok,
            http_status=http_status,
            confidence=0.78,
            notes=notes,
        )

    # PRIORITY 4 & 5: HTML Crawling vs Browser Automation (if JS-only SPA shell)
    visible_text = BeautifulSoup(entry_html, "lxml").get_text(strip=True) if entry_html else ""
    needs_browser = bool(entry_html and len(visible_text) < 80 and "<script" in lower_html)
    strategy = "browser_automation" if needs_browser else "html_crawl"
    notes.append(
        "Detected JavaScript-rendered page; browser automation fallback selected."
        if needs_browser
        else "Using standard HTML crawling strategy."
    )
    return PlatformDetectionResult(
        platform_type="custom_web",
        discovery_strategy=strategy,
        base_url=origin,
        entry_url=entry_url,
        scope_type=scope_type,
        repository_name=repo_name,
        institution_name=inst_name,
        robots_allowed=robots_allowed,
        robots_crawl_delay=crawl_delay,
        robots_policy_summary=robots_summary,
        connection_ok=conn_ok,
        http_status=http_status,
        confidence=0.65,
        notes=notes,
    )
