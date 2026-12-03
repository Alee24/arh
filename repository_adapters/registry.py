from __future__ import annotations

from typing import Dict, Type

from repository_adapters.base import BaseRepositoryAdapter, PlatformDetectionResult, SafeHttpClient
from repository_adapters.custom_web import CustomWebAdapter
from repository_adapters.digital_commons import DigitalCommonsAdapter
from repository_adapters.direct_link import DirectLinkAdapter
from repository_adapters.dspace import DSpace56Adapter, DSpace78Adapter
from repository_adapters.eprints import EPrintsAdapter
from repository_adapters.invenio import InvenioRdmAdapter
from repository_adapters.oai_pmh import OaiPmhAdapter

ADAPTER_REGISTRY: Dict[str, Type[BaseRepositoryAdapter]] = {
    "dspace_7_8": DSpace78Adapter,
    "dspace_5_6": DSpace56Adapter,
    "eprints": EPrintsAdapter,
    "invenio_rdm": InvenioRdmAdapter,
    "digital_commons": DigitalCommonsAdapter,
    "oai_pmh": OaiPmhAdapter,
    "custom_web": CustomWebAdapter,
    "direct_link": DirectLinkAdapter,
}


def get_adapter(detection: PlatformDetectionResult, client: SafeHttpClient) -> BaseRepositoryAdapter:
    adapter_cls = ADAPTER_REGISTRY.get(detection.platform_type, CustomWebAdapter)
    return adapter_cls(client=client, detection=detection)


def list_supported_adapters() -> list[dict[str, str]]:
    return [
        {"platform_type": "dspace_7_8", "name": "DSpace 7 & 8", "strategy": "REST API (HAL JSON) + OAI-PMH"},
        {"platform_type": "dspace_5_6", "name": "DSpace 5 & 6", "strategy": "Legacy REST API + OAI-PMH"},
        {"platform_type": "eprints", "name": "EPrints", "strategy": "JSON Export / REST + OAI-PMH + Views"},
        {"platform_type": "invenio_rdm", "name": "InvenioRDM", "strategy": "REST API (/api/communities, /api/records)"},
        {"platform_type": "digital_commons", "name": "Digital Commons (bepress)", "strategy": "OAI-PMH + Structured Citation Meta"},
        {"platform_type": "oai_pmh", "name": "OAI-PMH 2.0", "strategy": "OAI-PMH ListSets / ListRecords (oai_dc)"},
        {"platform_type": "custom_web", "name": "Custom Institutional Web", "strategy": "Sitemap + Meta/JSON-LD + Scrapy/BS4 + Playwright"},
        {"platform_type": "direct_link", "name": "Direct Academic Document Link", "strategy": "Direct HTTP Validation & Download"},
    ]
