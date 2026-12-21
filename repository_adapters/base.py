from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from backend.app.core.config import get_settings
from backend.app.core.security import SecurityError, validate_url
from backend.app.services.date_service import ParsedDate, parse_academic_date

logger = logging.getLogger(__name__)


ACADEMIC_DOCUMENT_FORMATS = ("pdf", "docx", "doc", "txt", "rtf", "odt", "epub", "tex")

NON_DOCUMENT_EXTENSIONS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".bmp",
    ".tif",
    ".tiff",
    ".ico",
    ".heic",
    ".avif",
    ".css",
    ".js",
    ".html",
    ".htm",
    ".rdf",
    ".xml",
    ".json",
    ".mp3",
    ".mp4",
    ".wav",
    ".avi",
    ".mov",
    ".zip",
    ".tar",
    ".gz",
)

NON_DOCUMENT_BUNDLES = {
    "THUMBNAIL",
    "LICENSE",
    "TEXT",
    "CC-LICENSE",
    "BRANDED_PREVIEW",
    "METADATA",
    "SWF",
    "SWORD",
}

SUPPLEMENTARY_FILENAME_MARKERS = (
    "license",
    "licence",
    "thumb",
    "thumbnail",
    "preview",
    "icon",
    "logo",
    "banner",
    "cover_small",
    "readme",
    "extracted_text",
    ".txt.txt",
    ".pdf.txt",
    ".pdf.jpg",
    ".pdf.png",
    ".doc.txt",
    ".docx.txt",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".svg",
    ".ico",
    ".css",
    ".js",
)


def is_non_document_asset(
    filename: str,
    bundle_name: Optional[str] = None,
    mime_type: Optional[str] = None,
) -> bool:
    """Return True if this file is an image, thumbnail, license, extracted-text artifact,
    or web asset rather than an actual research document."""
    if bundle_name and bundle_name.strip().upper() in NON_DOCUMENT_BUNDLES:
        return True
    if mime_type:
        m = mime_type.lower().split(";")[0].strip()
        if (
            m.startswith("image/")
            or m.startswith("video/")
            or m.startswith("audio/")
            or m in {"text/css", "application/javascript", "text/javascript", "text/html", "application/rdf+xml"}
        ):
            return True
    lower = (filename or "").strip().lower()
    if not lower:
        return False
    if lower in {"license", "license.txt", "licence.txt", "license_rdf", "license.rdf", "readme", "readme.txt"}:
        return True
    if lower.endswith((".pdf.txt", ".doc.txt", ".docx.txt", ".txt.txt", ".pdf.jpg", ".pdf.jpeg", ".pdf.png")):
        return True
    if any(lower.endswith(ext) for ext in NON_DOCUMENT_EXTENSIONS):
        return True
    if "license_rdf" in lower or "thumbnail" in lower:
        return True
    return False


def is_likely_supplementary(filename: str, bundle_name: Optional[str] = None, mime_type: Optional[str] = None) -> bool:
    if is_non_document_asset(filename, bundle_name, mime_type):
        return True
    lower = (filename or "").lower()
    if any(marker in lower for marker in SUPPLEMENTARY_FILENAME_MARKERS):
        return True
    return False


def infer_format_from_name_or_mime(filename: str, mime_type: Optional[str] = None) -> str:
    lower = (filename or "").lower()
    for ext in ("pdf", "docx", "doc", "txt", "rtf", "odt", "epub", "tex"):
        if lower.endswith(f".{ext}"):
            return ext
    if mime_type:
        m = mime_type.lower().split(";")[0].strip()
        mime_map = {
            "application/pdf": "pdf",
            "application/x-pdf": "pdf",
            "application/msword": "doc",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
            "text/plain": "txt",
            "application/rtf": "rtf",
            "application/vnd.oasis.opendocument.text": "odt",
            "application/epub+zip": "epub",
        }
        if m in mime_map:
            return mime_map[m]
    return "unknown"


def classify_ml_license(license_name: Optional[str], license_url: Optional[str], rights: Optional[str]) -> Optional[bool]:
    """Conservative license classifier. Returns True only for explicitly open licenses,
    False for restrictive/all-rights-reserved, None when unknown."""
    combined = " ".join(filter(None, [license_name, license_url, rights])).lower()
    if not combined:
        return None
    if any(k in combined for k in ("all rights reserved", "restricted", "embargo", "nd", "no derivatives", "noderivs")):
        return False
    if any(
        k in combined
        for k in (
            "creativecommons.org/licenses/by/",
            "creativecommons.org/licenses/by-sa/",
            "creativecommons.org/publicdomain/zero",
            "cc-by",
            "cc by",
            "cc0",
            "public domain",
            "mit license",
            "apache-2.0",
            "open access",
        )
    ):
        return True
    return None


@dataclass
class PlatformDetectionResult:
    platform_type: str  # dspace_7_8, dspace_5_6, eprints, invenio_rdm, digital_commons, oai_pmh, custom_web, direct_link
    discovery_strategy: str  # rest_api, oai_pmh, structured_sitemap, html_crawl, browser_automation, direct_link
    base_url: str
    entry_url: str
    scope_type: str  # repository, community, subcommunity, collection, submission, direct_link
    repository_name: str
    institution_name: str
    api_base_url: Optional[str] = None
    oai_pmh_url: Optional[str] = None
    robots_allowed: bool = True
    robots_crawl_delay: Optional[float] = None
    robots_policy_summary: str = ""
    connection_ok: bool = True
    http_status: Optional[int] = None
    confidence: float = 0.5
    notes: List[str] = field(default_factory=list)


@dataclass
class DiscoveredCommunity:
    external_id: str
    name: str
    parent_external_id: Optional[str] = None
    handle: Optional[str] = None
    description: Optional[str] = None
    url: Optional[str] = None


@dataclass
class DiscoveredCollection:
    external_id: str
    name: str
    community_external_id: Optional[str] = None
    handle: Optional[str] = None
    description: Optional[str] = None
    url: Optional[str] = None
    item_count: int = 0


@dataclass
class DiscoveredFile:
    external_id: str
    original_filename: str
    download_url: str
    mime_type: Optional[str] = None
    detected_format: Optional[str] = None
    file_size_bytes: Optional[int] = None
    sha256_checksum: Optional[str] = None
    is_supplementary: bool = False


@dataclass
class DiscoveredSubmission:
    external_id: str
    title: str
    submission_url: str
    community_external_id: Optional[str] = None
    collection_external_id: Optional[str] = None
    persistent_id: Optional[str] = None
    doi: Optional[str] = None
    handle: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    supervisors: List[str] = field(default_factory=list)
    abstract: Optional[str] = None
    keywords: List[str] = field(default_factory=list)
    department: Optional[str] = None
    document_type: Optional[str] = None
    language: Optional[str] = None
    license_name: Optional[str] = None
    license_url: Optional[str] = None
    rights_statement: Optional[str] = None
    dates: Dict[str, ParsedDate] = field(default_factory=dict)
    files: List[DiscoveredFile] = field(default_factory=list)
    raw_metadata: Dict[str, Any] = field(default_factory=dict)
    last_modified_remote: Optional[str] = None

    def compute_metadata_checksum(self) -> str:
        payload = {
            "title": self.title,
            "authors": self.authors,
            "supervisors": self.supervisors,
            "abstract": self.abstract,
            "doi": self.doi,
            "handle": self.handle,
            "license": self.license_name,
            "dates": {k: v.normalized_iso for k, v in self.dates.items()},
            "files": [f.download_url for f in self.files],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass
class HierarchyDiscoveryResult:
    communities: List[DiscoveredCommunity] = field(default_factory=list)
    collections: List[DiscoveredCollection] = field(default_factory=list)
    direct_submissions: List[DiscoveredSubmission] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


class RateLimiter:
    def __init__(self, rps: float = 6.0) -> None:
        self.min_interval = 1.0 / max(rps, 0.05)
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        # Reserve the next slot inside the lock, then sleep OUTSIDE the lock so concurrent
        # worker threads never serialize behind another thread's sleep!
        with self._lock:
            now = time.monotonic()
            if now < self._next_allowed:
                sleep_for = self._next_allowed - now
                self._next_allowed += self.min_interval
            else:
                sleep_for = 0.0
                self._next_allowed = now + self.min_interval
        if sleep_for > 0:
            time.sleep(sleep_for)


class RobotsCache:
    """Fetches and caches robots.txt rules per origin."""

    def __init__(self) -> None:
        self._cache: Dict[str, Tuple[RobotFileParser, Optional[float], str]] = {}
        self._lock = threading.Lock()

    def check(
        self,
        url: str,
        client: "SafeHttpClient",
        user_agent: str,
        respect_robots: bool = True,
    ) -> Tuple[bool, Optional[float], str]:
        if not respect_robots:
            return True, None, "robots.txt check disabled by repository config"
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        with self._lock:
            cached = self._cache.get(origin)
        if cached:
            rp, delay, summary = cached
            return rp.can_fetch(user_agent, url), delay, summary

        robots_url = f"{origin}/robots.txt"
        rp = RobotFileParser()
        rp.set_url(robots_url)
        summary = "No robots.txt found (default allow)"
        delay: Optional[float] = None
        try:
            resp = client.get(robots_url, check_robots=False, timeout=15)
            if resp.status_code == 200 and resp.text:
                lines = resp.text.splitlines()
                rp.parse(lines)
                crawl_delay = rp.crawl_delay(user_agent) or rp.crawl_delay("*")
                delay = float(crawl_delay) if crawl_delay is not None else None
                summary = f"Loaded robots.txt ({len(lines)} lines, crawl-delay={delay})"
            else:
                rp.parse([])
                summary = f"robots.txt returned HTTP {resp.status_code} (default allow)"
        except Exception as exc:
            rp.parse([])
            summary = f"Could not fetch robots.txt: {exc}"

        with self._lock:
            self._cache[origin] = (rp, delay, summary)
        return rp.can_fetch(user_agent, url), delay, summary


_GLOBAL_ROBOTS_CACHE = RobotsCache()


class SafeHttpClient:
    """Rate-limited HTTPX wrapper with SSRF protection, redirect validation, robots.txt checks,
    and automatic fallback when a public university server has an incomplete TLS certificate chain."""

    def __init__(
        self,
        *,
        rate_limit_rps: float = 6.0,
        timeout: Optional[int] = None,
        user_agent: Optional[str] = None,
        respect_robots_txt: bool = True,
        allow_private: Optional[bool] = None,
        max_redirects: int = 6,
        verify_ssl: bool = True,
    ) -> None:
        settings = get_settings()
        self.user_agent = user_agent or settings.user_agent
        self.timeout = timeout or settings.request_timeout_seconds
        self.respect_robots_txt = respect_robots_txt
        self.allow_private = settings.allow_private_networks if allow_private is None else allow_private
        self.max_redirects = max_redirects
        self.verify_ssl = verify_ssl
        self.ssl_fallback_hosts: set[str] = set()
        self.limiter = RateLimiter(rate_limit_rps)
        self._headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
        }
        self._pool_limits = httpx.Limits(max_connections=64, max_keepalive_connections=32)
        self._timeout_cfg = httpx.Timeout(connect=15.0, read=min(float(self.timeout), 45.0), write=30.0, pool=30.0)
        self._client = httpx.Client(
            headers=self._headers,
            timeout=self._timeout_cfg,
            limits=self._pool_limits,
            follow_redirects=False,
            verify=self.verify_ssl,
        )
        self._insecure_client: Optional[httpx.Client] = None

    def _get_insecure_client(self) -> httpx.Client:
        if self._insecure_client is None:
            self._insecure_client = httpx.Client(
                headers=self._headers,
                timeout=self._timeout_cfg,
                limits=self._pool_limits,
                follow_redirects=False,
                verify=False,
            )
        return self._insecure_client

    def _client_for_url(self, url: str) -> httpx.Client:
        host = (urlparse(url).hostname or "").lower()
        if not self.verify_ssl or host in self.ssl_fallback_hosts:
            return self._get_insecure_client()
        return self._client

    @staticmethod
    def _is_ssl_verify_error(exc: Exception) -> bool:
        msg = str(exc).upper()
        return "CERTIFICATE_VERIFY_FAILED" in msg or "SSL" in msg and "CERTIFICATE" in msg

    def close(self) -> None:
        self._client.close()
        if self._insecure_client is not None:
            self._insecure_client.close()

    def __enter__(self) -> "SafeHttpClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _validate_target(self, url: str) -> str:
        return validate_url(url, allow_private=self.allow_private)

    def check_robots(self, url: str) -> Tuple[bool, Optional[float], str]:
        return _GLOBAL_ROBOTS_CACHE.check(url, self, self.user_agent, self.respect_robots_txt)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        check_robots: bool = True,
        timeout: Optional[int] = None,
    ) -> httpx.Response:
        current_url = self._validate_target(url)
        if check_robots and self.respect_robots_txt:
            allowed, crawl_delay, _ = self.check_robots(current_url)
            if not allowed:
                raise PermissionError(f"Access disallowed by robots.txt for URL: {current_url}")
            if crawl_delay and crawl_delay > self.limiter.min_interval:
                self.limiter.min_interval = min(crawl_delay, 10.0)

        redirects = 0
        req_params = params
        while True:
            self.limiter.wait()
            active_client = self._client_for_url(current_url)
            try:
                resp = active_client.request(
                    method,
                    current_url,
                    params=req_params,
                    headers=headers,
                    timeout=timeout or self.timeout,
                )
            except httpx.ConnectError as exc:
                if self._is_ssl_verify_error(exc) and active_client is self._client:
                    host = (urlparse(current_url).hostname or "").lower()
                    logger.warning(
                        "TLS certificate verification failed for '%s' (incomplete certificate chain); "
                        "retrying public read-only request with unverified TLS.",
                        host,
                    )
                    self.ssl_fallback_hosts.add(host)
                    resp = self._get_insecure_client().request(
                        method,
                        current_url,
                        params=req_params,
                        headers=headers,
                        timeout=timeout or self.timeout,
                    )
                else:
                    raise
            req_params = None  # only apply query params on first hop
            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                redirects += 1
                if redirects > self.max_redirects:
                    raise SecurityError(f"Exceeded maximum redirects ({self.max_redirects}) for {url}")
                next_url = urljoin(current_url, resp.headers["location"])
                current_url = self._validate_target(next_url)
                if check_robots and self.respect_robots_txt:
                    allowed, _, _ = self.check_robots(current_url)
                    if not allowed:
                        raise PermissionError(f"Redirect target disallowed by robots.txt: {current_url}")
                continue
            return resp

    def get(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        check_robots: bool = True,
        timeout: Optional[int] = None,
    ) -> httpx.Response:
        return self.request("GET", url, params=params, headers=headers, check_robots=check_robots, timeout=timeout)

    def head(
        self,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        check_robots: bool = True,
        timeout: Optional[int] = None,
    ) -> httpx.Response:
        return self.request("HEAD", url, headers=headers, check_robots=check_robots, timeout=timeout)

    def stream_get(
        self,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        check_robots: bool = True,
        timeout: Optional[int] = None,
    ):
        """Follow validated redirects manually and return a streaming response context manager."""
        current_url = self._validate_target(url)
        if check_robots and self.respect_robots_txt:
            allowed, _, _ = self.check_robots(current_url)
            if not allowed:
                raise PermissionError(f"Download disallowed by robots.txt: {current_url}")

        redirects = 0
        while redirects <= self.max_redirects:
            self.limiter.wait()
            active_client = self._client_for_url(current_url)
            try:
                ctx = active_client.stream("GET", current_url, headers=headers, timeout=timeout or self.timeout)
                resp = ctx.__enter__()
            except httpx.ConnectError as exc:
                if self._is_ssl_verify_error(exc) and active_client is self._client:
                    host = (urlparse(current_url).hostname or "").lower()
                    self.ssl_fallback_hosts.add(host)
                    ctx = self._get_insecure_client().stream("GET", current_url, headers=headers, timeout=timeout or self.timeout)
                    resp = ctx.__enter__()
                else:
                    raise
            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                loc = resp.headers["location"]
                ctx.__exit__(None, None, None)
                redirects += 1
                current_url = self._validate_target(urljoin(current_url, loc))
                if check_robots and self.respect_robots_txt:
                    allowed, _, _ = self.check_robots(current_url)
                    if not allowed:
                        raise PermissionError(f"Redirect target disallowed by robots.txt: {current_url}")
                continue
            return ctx, resp
        raise SecurityError(f"Exceeded maximum redirects ({self.max_redirects}) for {url}")


class BaseRepositoryAdapter(ABC):
    """Abstract interface implemented by every academic repository platform adapter."""

    platform_type: str = "unknown"
    discovery_strategy: str = "html_crawl"

    def __init__(self, client: SafeHttpClient, detection: PlatformDetectionResult) -> None:
        self.client = client
        self.detection = detection

    @abstractmethod
    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        """Discover communities, subcommunities, collections (or direct submissions if scoped to an item)."""

    @abstractmethod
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
        """Yield discovered academic submissions with metadata, dates, and candidate document files."""


def extract_dublin_core_dates(dc_fields: Dict[str, List[str]]) -> Dict[str, ParsedDate]:
    """Map Dublin Core / DSpace metadata keys to independent date roles without fabricating values."""
    role_map = [
        ("publication", ["dc.date.issued", "dcterms.issued", "citation_publication_date", "citation_date", "publication_date", "date_issued", "dc.date"]),
        ("submission", ["dc.date.submitted", "dcterms.dateSubmitted", "date_submitted", "datestamp"]),
        ("accession", ["dc.date.accessioned", "date_accessioned", "accessioned"]),
        ("availability", ["dc.date.available", "dcterms.available", "citation_online_date", "date_available"]),
        ("modification", ["dc.date.updated", "dcterms.modified", "last_modified", "updated"]),
    ]
    result: Dict[str, ParsedDate] = {}
    lowered = {k.lower(): v for k, v in dc_fields.items()}
    for role, keys in role_map:
        for key in keys:
            vals = lowered.get(key.lower())
            if vals:
                val = vals[0] if isinstance(vals, list) else vals
                parsed = parse_academic_date(val, source_field=key, provenance_note=f"Extracted from {key}")
                if parsed.raw_value is not None:
                    result[role] = parsed
                    break
    return result
