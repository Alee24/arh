from __future__ import annotations

from typing import Callable, Iterable, List, Optional
from urllib.parse import unquote, urlparse

from repository_adapters.base import (
    BaseRepositoryAdapter,
    DiscoveredCollection,
    DiscoveredFile,
    DiscoveredSubmission,
    HierarchyDiscoveryResult,
    infer_format_from_name_or_mime,
)
from repository_adapters.custom_web import parse_structured_html_submission


class DirectLinkAdapter(BaseRepositoryAdapter):
    platform_type = "direct_link"
    discovery_strategy = "direct_link"

    def _build_direct_submission(self) -> DiscoveredSubmission:
        url = self.detection.entry_url
        parsed = urlparse(url)
        fname = unquote(parsed.path.rstrip("/").split("/")[-1]) or "document.pdf"
        mime = None
        size = None
        try:
            resp = self.client.head(url)
            if resp.status_code >= 400:
                resp = self.client.get(url)
            mime = (resp.headers.get("content-type") or "").split(";")[0].strip() or None
            if resp.headers.get("content-length"):
                size = int(resp.headers["content-length"])
            if mime and "html" in mime.lower() and hasattr(resp, "text") and resp.text:
                parsed_html = parse_structured_html_submission(url, resp.text, "direct_link")
                if parsed_html:
                    return parsed_html
        except Exception:
            pass

        fmt = infer_format_from_name_or_mime(fname, mime)
        title = fname.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").strip() or "Direct Academic Document"
        return DiscoveredSubmission(
            external_id=url,
            title=title,
            submission_url=url,
            collection_external_id="direct_links",
            persistent_id=url,
            files=[
                DiscoveredFile(
                    external_id=url,
                    original_filename=fname,
                    download_url=url,
                    mime_type=mime,
                    detected_format=fmt if fmt != "unknown" else "pdf",
                    file_size_bytes=size,
                    is_supplementary=False,
                )
            ],
            raw_metadata={"direct_url": url, "mime_type": mime},
        )

    def discover_hierarchy(self) -> HierarchyDiscoveryResult:
        sub = self._build_direct_submission()
        return HierarchyDiscoveryResult(
            communities=[],
            collections=[
                DiscoveredCollection(
                    external_id="direct_links",
                    name="Direct Academic Document",
                    url=self.detection.entry_url,
                    item_count=1,
                )
            ],
            direct_submissions=[sub],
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
        sub = self._build_direct_submission()
        if on_progress:
            on_progress(sub.title)
        yield sub
