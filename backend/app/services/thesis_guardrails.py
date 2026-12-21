from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models.models import AuthorPseudonymKey

# ---------------------------------------------------------------------------
# 1. Canonical Kenyan Open-Access University Repositories & Handle Mapping
# ---------------------------------------------------------------------------

KENYAN_THESIS_REPOSITORIES: List[Dict[str, Any]] = [
    {
        "key": "uon",
        "institution_canonical": "University of Nairobi",
        "short_name": "UoN",
        "country": "KE",
        "name": "University of Nairobi Digital Repository",
        "url": "https://erepository.uonbi.ac.ke",
        "oai_pmh_url": "https://erepository.uonbi.ac.ke/server/oai/request",
        "platform_hint": "dspace_7_8",
        "handle_prefixes": ["11295"],
        "host_patterns": ["erepository.uonbi.ac.ke", "uonbi.ac.ke"],
    },
    {
        "key": "ku",
        "institution_canonical": "Kenyatta University",
        "short_name": "KU",
        "country": "KE",
        "name": "Kenyatta University Institutional Repository",
        "url": "https://ir-library.ku.ac.ke",
        "oai_pmh_url": "https://ir-library.ku.ac.ke/oai/request",
        "platform_hint": "dspace_5_6",
        "handle_prefixes": [],
        "host_patterns": ["ir-library.ku.ac.ke", "ku.ac.ke"],
    },
    {
        "key": "jkuat",
        "institution_canonical": "Jomo Kenyatta University of Agriculture and Technology",
        "short_name": "JKUAT",
        "country": "KE",
        "name": "JKUAT Digital Repository",
        "url": "https://ir.jkuat.ac.ke",
        "oai_pmh_url": "https://ir.jkuat.ac.ke/oai/request",
        "platform_hint": "dspace_5_6",
        "handle_prefixes": [],
        "host_patterns": ["ir.jkuat.ac.ke", "jkuat.ac.ke"],
    },
    {
        "key": "strathmore",
        "institution_canonical": "Strathmore University",
        "short_name": "SU",
        "country": "KE",
        "name": "Strathmore University SU+ Repository",
        "url": "https://su-plus.strathmore.edu",
        "oai_pmh_url": "https://su-plus.strathmore.edu/server/oai/request",
        "platform_hint": "dspace_7_8",
        "handle_prefixes": ["11071"],
        "host_patterns": ["su-plus.strathmore.edu", "strathmore.edu"],
    },
    {
        "key": "egerton",
        "institution_canonical": "Egerton University",
        "short_name": "Egerton",
        "country": "KE",
        "name": "Egerton University Institutional Repository",
        "url": "http://ir-library.egerton.ac.ke",
        "oai_pmh_url": "http://ir-library.egerton.ac.ke/oai/request",
        "platform_hint": "dspace_5_6",
        "handle_prefixes": [],
        "host_patterns": ["ir-library.egerton.ac.ke", "egerton.ac.ke"],
    },
    {
        "key": "moi",
        "institution_canonical": "Moi University",
        "short_name": "MU",
        "country": "KE",
        "name": "Moi University Institutional Repository",
        "url": "http://ir.mu.ac.ke:8080",
        "oai_pmh_url": "http://ir.mu.ac.ke:8080/oai/request",
        "platform_hint": "dspace_5_6",
        "handle_prefixes": [],
        "host_patterns": ["ir.mu.ac.ke", "mu.ac.ke"],
    },
    {
        "key": "maseno",
        "institution_canonical": "Maseno University",
        "short_name": "Maseno",
        "country": "KE",
        "name": "Maseno University Institutional Repository",
        "url": "https://repository.maseno.ac.ke",
        "oai_pmh_url": "https://repository.maseno.ac.ke/oai/request",
        "platform_hint": "dspace_5_6",
        "handle_prefixes": [],
        "host_patterns": ["repository.maseno.ac.ke", "maseno.ac.ke"],
    },
    {
        "key": "rongo",
        "institution_canonical": "Rongo University",
        "short_name": "RU",
        "country": "KE",
        "name": "Rongo University Institutional Repository",
        "url": "https://repository.rongovarsity.ac.ke",
        "oai_pmh_url": "https://repository.rongovarsity.ac.ke/oai/request",
        "platform_hint": "dspace_5_6",
        "handle_prefixes": [],
        "host_patterns": ["repository.rongovarsity.ac.ke", "rongovarsity.ac.ke"],
    },
]

# Handle prefix -> Canonical institution (deterministic global mapping)
HANDLE_PREFIX_INSTITUTION_MAP: Dict[str, str] = {
    "11295": "University of Nairobi",
    "11071": "Strathmore University",
    "11427": "University of Cape Town",
    "2263": "University of Pretoria",
    "10570": "Makerere University",
    "1721.1": "Massachusetts Institute of Technology",
}

HOST_INSTITUTION_MAP: Dict[str, str] = {
    "erepository.uonbi.ac.ke": "University of Nairobi",
    "uonbi.ac.ke": "University of Nairobi",
    "ir-library.ku.ac.ke": "Kenyatta University",
    "ku.ac.ke": "Kenyatta University",
    "ir.jkuat.ac.ke": "Jomo Kenyatta University of Agriculture and Technology",
    "jkuat.ac.ke": "Jomo Kenyatta University of Agriculture and Technology",
    "su-plus.strathmore.edu": "Strathmore University",
    "strathmore.edu": "Strathmore University",
    "ir-library.egerton.ac.ke": "Egerton University",
    "egerton.ac.ke": "Egerton University",
    "ir.mu.ac.ke": "Moi University",
    "mu.ac.ke": "Moi University",
    "repository.maseno.ac.ke": "Maseno University",
    "maseno.ac.ke": "Maseno University",
    "repository.rongovarsity.ac.ke": "Rongo University",
    "rongovarsity.ac.ke": "Rongo University",
    "open.uct.ac.za": "University of Cape Town",
    "repository.up.ac.za": "University of Pretoria",
    "makir.mak.ac.ug": "Makerere University",
    "dspace.mit.edu": "Massachusetts Institute of Technology",
    "dash.harvard.edu": "Harvard University",
    "repository.cam.ac.uk": "University of Cambridge",
    "ora.ox.ac.uk": "University of Oxford",
}

GENERIC_BAD_INSTITUTION_LABELS = {
    "dspace",
    "dspace repository",
    "ir library",
    "ir-library",
    "repository",
    "digital repository",
    "institutional repository",
    "home",
    "open access repository",
    "uon ir",
    "uon ir :",
    "openuct",
    "openuct :",
    "unknown",
    "unknown institution",
}


def normalize_base_url(url: str) -> str:
    """Normalize a repository URL for deduplication (lowercase scheme+host, strip default ports & trailing slash)."""
    parsed = urlparse((url or "").strip())
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{host}:{port}" if port else host
    return f"{scheme}://{netloc}"


def resolve_canonical_institution(
    base_url: Optional[str] = None,
    handle: Optional[str] = None,
    fallback_name: Optional[str] = None,
) -> str:
    """Resolve a clean, canonical university name. Never returns 'DSpace', 'Ir Library', or raw HTML titles."""
    # 1. Check Handle prefix first (e.g. 11295/12345 -> University of Nairobi, 11071/456 -> Strathmore University)
    if handle:
        prefix = str(handle).strip().split("/", 1)[0]
        if prefix in HANDLE_PREFIX_INSTITUTION_MAP:
            return HANDLE_PREFIX_INSTITUTION_MAP[prefix]

    # 2. Check normalized host against canonical institution map
    if base_url:
        parsed = urlparse(base_url.strip())
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if host in HOST_INSTITUTION_MAP:
            return HOST_INSTITUTION_MAP[host]
        for suffix, canon in HOST_INSTITUTION_MAP.items():
            if host == suffix or host.endswith("." + suffix):
                return canon

    # 3. Clean fallback name if provided and not generic junk
    if fallback_name:
        cleaned = re.sub(r"\s*[:|\-–—]\s*(DSpace|Home|Repository|Digital Commons|EPrints|Fountain of excellence).*$", "", fallback_name, flags=re.I).strip()
        cleaned = cleaned.rstrip(":- ").strip()
        if cleaned and cleaned.lower() not in GENERIC_BAD_INSTITUTION_LABELS and len(cleaned) <= 120:
            # Map common abbreviations
            low = cleaned.lower()
            if "nairobi" in low or low.startswith("uon"):
                return "University of Nairobi"
            if "strathmore" in low or low.startswith("su+"):
                return "Strathmore University"
            if "kenyatta" in low and "jomo" not in low:
                return "Kenyatta University"
            if "jomo kenyatta" in low or "jkuat" in low:
                return "Jomo Kenyatta University of Agriculture and Technology"
            if "egerton" in low:
                return "Egerton University"
            if "moi university" in low:
                return "Moi University"
            if "maseno" in low:
                return "Maseno University"
            if "rongo" in low:
                return "Rongo University"
            return cleaned

    if base_url:
        host = (urlparse(base_url).hostname or "Unknown Institution").lower()
        parts = [p for p in host.split(".") if p not in {"www", "repo", "repository", "ir", "ir-library", "dspace", "erepository", "digital", "lib", "library", "ac", "ke", "edu", "org"}]
        if parts:
            return parts[0].replace("-", " ").title() + " University"
    return "Unknown Institution"


# ---------------------------------------------------------------------------
# 2. Strict Academic Thesis/Dissertation Classifier & Administrative URL Filter
# ---------------------------------------------------------------------------

BLOCKED_ADMIN_URL_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"/(?:tenders?|procurement|rfq|rfp|bids?)(?:/|$|[._-])", re.I),
    re.compile(r"/(?:service-forms?|forms?|student-forms?|staff-forms?)(?:/|$|[._-])", re.I),
    re.compile(r"/(?:kuccps-downloads?|student-downloads?|staff-downloads?|general-downloads?|downloads?)(?:/|$)", re.I),
    re.compile(r"/(?:fee|fees|fee-structure|tuition|finance-forms?)(?:/|$|[._-])", re.I),
    re.compile(r"/(?:vacanc(?:y|ies)|careers?|jobs?|recruitment|advert)(?:/|$|[._-])", re.I),
    re.compile(r"(?:/|-)(?:brochures?|flyers?|posters?|banners?|newsletter|bulletins?)(?:/|$|[._-])", re.I),
    re.compile(r"(?:/|-)(?:memos?|notices?|circulars?|announcements?|minutes|press-releases?)(?:/|$|[._-])", re.I),
    re.compile(r"(?:/|-)(?:academic-programmes?|programmes?|courses?|prospectus|admission|intake)(?:/|$|[._-])", re.I),
    re.compile(r"/(?:timetables?|exam-?timetables?|graduation-?list|almanac|calendar|charter|strategic-plan)(?:/|$|[._-])", re.I),
    re.compile(r"/(?:wp-content/uploads)/(?!.*(?:thesis|dissertation|journal|paper))", re.I),
)

BLOCKED_ADMIN_FILENAME_OR_TITLE_RE = re.compile(
    r"\b(?:tender\s+(?:document|notice|no)|invitation\s+to\s+tender|request\s+for\s+(?:quotation|proposal)"
    r"|procurement\s+plan|pre-?qualification\s+of\s+suppliers|fee\s+structure|fees\s+structure"
    r"|application\s+form|clearance\s+form|admission\s+letter|joining\s+instructions|kuccps"
    r"|job\s+vacanc(?:y|ies)|internal\s+memo|service\s+charter|graduation\s+list|graduation\s+booklet"
    r"|student\s+handbook|exam(?:ination)?\s+timetable|academic\s+calendar|almanac"
    r"|strategic\s+plan|audited\s+financial\s+statements|annual\s+procurement|bidding\s+document"
    r"|course\s+brochure|programme\s+brochure|advert(?:isement)?\s+for\s+post)\b",
    re.I,
)

POSITIVE_SCHOLARLY_TITLE_OR_META_RE = re.compile(
    r"\b(?:thesis|dissertation|research\s+project|master(?:'s|\s+of)|\bmsc\b|\bmba\b|\bmed\b|\bphd\b"
    r"|doctor\s+of\s+philosophy|bachelor\s+of|undergraduate\s+project|monograph|working\s+paper"
    r"|journal\s+article|conference\s+paper|empirical\s+study|determinants\s+of|factors\s+influencing"
    r"|effect\s+of|effects\s+of|impact\s+of|assessment\s+of|analysis\s+of|evaluation\s+of|investigation\s+of"
    r"|influence\s+of|relationship\s+between|predictors\s+of|modelling|modeling|prevalence\s+of)\b",
    re.I,
)

SCHOLARLY_PDF_STRUCTURAL_MARKERS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("abstract", re.compile(r"\babstract\b", re.I)),
    ("chapter_one", re.compile(r"\bchapter\s+(?:one|1|i)\b", re.I)),
    ("declaration", re.compile(r"\bdeclaration\b", re.I)),
    ("supervisor", re.compile(r"\bsupervisor(?:s)?\b|\badvisor(?:s)?\b", re.I)),
    ("university", re.compile(r"\buniversity\b|\bcollege\b|\bschool\s+of\b|\bfaculty\s+of\b", re.I)),
    ("partial_fulfilment", re.compile(r"partial\s+fulfil?lment|award\s+of\s+(?:the\s+)?degree", re.I)),
    ("methodology", re.compile(r"\b(?:research\s+)?methodology\b|\bliterature\s+review\b", re.I)),
    ("references", re.compile(r"\b(?:references|bibliography|works\s+cited)\b", re.I)),
)


def is_blocked_non_academic_url(url: str, filename: Optional[str] = None, title: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Pre-download URL/filename/title filter blocking university administrative junk
    (/tenders/, /service-forms/, /kuccps-downloads/, /fee/, /vacancies/, etc.)."""
    u = (url or "").strip()
    if u:
        parsed = urlparse(u)
        path_q = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
        for pat in BLOCKED_ADMIN_URL_PATTERNS:
            if pat.search(path_q):
                return True, f"NON_ACADEMIC_URL_PATTERN:{pat.pattern[:48]}"

    combined = " ".join(filter(None, [filename, title]))
    if combined:
        m = BLOCKED_ADMIN_FILENAME_OR_TITLE_RE.search(combined)
        if m:
            return True, f"NON_ACADEMIC_TITLE_OR_FILENAME:{m.group(0).lower()}"
    return False, None


def classify_academic_scholarly_submission(
    *,
    url: str,
    title: Optional[str] = None,
    dc_meta: Optional[Dict[str, Any]] = None,
    platform_type: Optional[str] = None,
    handle: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """Pre-download classifier verifying whether a discovered item is an academic scholarly submission."""
    blocked, reason = is_blocked_non_academic_url(url, title=title)
    if blocked:
        return False, reason

    # Official DSpace / OAI-PMH / EPrints / Invenio item handles are scholarly unless blocked above
    is_scholarly_repo = (platform_type or "").lower() in {
        "dspace_7_8", "dspace_5_6", "oai_pmh", "eprints", "invenio_rdm", "digital_commons"
    }
    if handle or is_scholarly_repo:
        return True, None

    # For custom_web / direct_link, require explicit positive scholarly metadata or title signals!
    meta_text = ""
    if isinstance(dc_meta, dict):
        meta_keys = {k.lower() for k in dc_meta.keys()}
        if any(k.startswith(("dc.", "dcterms.", "citation_")) for k in meta_keys):
            return True, None
        meta_text = " ".join(str(v) for v in dc_meta.values())

    combined = f"{title or ''} {meta_text}"
    if POSITIVE_SCHOLARLY_TITLE_OR_META_RE.search(combined):
        return True, None
    return False, "NON_ACADEMIC_NO_SCHOLARLY_MARKERS"


def verify_academic_pdf_content(
    first_pages_text: str,
    full_text: str,
    *,
    has_repo_handle: bool = False,
) -> Tuple[bool, List[str], Optional[str]]:
    """Post-extraction verification confirming the PDF contains genuine academic thesis/research prose
    rather than a tender, form, brochure, or notice."""
    sample_head = (first_pages_text or "")[:8000]
    m_junk = BLOCKED_ADMIN_FILENAME_OR_TITLE_RE.search(sample_head)
    if m_junk:
        return False, [], f"NON_ACADEMIC_CONTENT:{m_junk.group(0).lower()}"

    matched_markers: List[str] = []
    probe_text = f"{sample_head}\n{(full_text or '')[:30000]}\n{(full_text or '')[-15000:]}"
    for name, pat in SCHOLARLY_PDF_STRUCTURAL_MARKERS:
        if pat.search(probe_text):
            matched_markers.append(name)

    # Require >= 2 structural markers for DSpace/OAI items, or >= 3 for web-crawled PDFs
    min_required = 2 if has_repo_handle else 3
    if len(matched_markers) >= min_required:
        return True, matched_markers, None
    return False, matched_markers, f"NON_ACADEMIC_INSUFFICIENT_STRUCTURAL_MARKERS:{len(matched_markers)}"


# ---------------------------------------------------------------------------
# 3. 4-Strata Thesis Discipline Classifier & 3-Level Degree Classifier
# ---------------------------------------------------------------------------

THESIS_DISCIPLINES: Tuple[str, ...] = (
    "Computing & Engineering",
    "Natural & Health Sciences",
    "Business & Economics",
    "Humanities, Education & Social Sciences",
)

THESIS_DOC_TYPES: Tuple[str, ...] = (
    "Undergraduate Project",
    "Master's Thesis",
    "Doctoral Dissertation",
)

_DISCIPLINE_KEYWORDS: Dict[str, Tuple[Tuple[str, float], ...]] = {
    "Computing & Engineering": (
        ("computer science", 3.0), ("information technology", 3.0), ("software engineering", 3.0),
        ("information systems", 2.5), ("cybersecurity", 3.0), ("machine learning", 3.0),
        ("artificial intelligence", 3.0), ("data science", 3.0), ("deep learning", 3.0),
        ("network security", 2.5), ("cloud computing", 2.5), ("blockchain", 2.5),
        ("telecommunication", 2.5), ("electrical engineering", 3.0), ("civil engineering", 3.0),
        ("mechanical engineering", 3.0), ("mechatronics", 3.0), ("structural engineering", 2.5),
        ("geospatial", 2.5), ("gis", 2.0), ("remote sensing", 2.0), ("iot", 2.5),
        ("computing", 2.5), ("informatics", 2.5), ("algorithm", 2.0), ("neural network", 2.5),
        ("engineering", 2.0), ("architecture", 2.0), ("construction management", 2.0),
        ("renewable energy", 2.0), ("photovoltaic", 2.0), ("microcontroller", 2.5),
        ("mobile application", 2.5), ("web application", 2.5), ("database", 2.0),
        ("ict", 2.0), ("e-learning system", 2.0), ("school of computing", 3.5),
        ("school of engineering", 3.5), ("faculty of engineering", 3.5),
    ),
    "Natural & Health Sciences": (
        ("public health", 3.0), ("medicine", 3.0), ("nursing", 3.0), ("pharmacy", 3.0),
        ("epidemiology", 3.0), ("clinical", 2.5), ("pathology", 3.0), ("microbiology", 3.0),
        ("biochemistry", 3.0), ("biotechnology", 3.0), ("genetics", 3.0), ("molecular biology", 3.0),
        ("veterinary", 3.0), ("dentistry", 3.0), ("surgery", 2.5), ("paediatrics", 3.0),
        ("obstetrics", 3.0), ("malaria", 2.5), ("hiv", 2.5), ("tuberculosis", 2.5),
        ("diabetes", 2.5), ("hypertension", 2.5), ("cancer", 2.5), ("nutrition", 2.5),
        ("agriculture", 2.5), ("agronomy", 3.0), ("horticulture", 3.0), ("soil science", 3.0),
        ("crop", 2.0), ("livestock", 2.5), ("dairy", 2.0), ("aquaculture", 2.5), ("fisheries", 2.5),
        ("ecology", 2.5), ("biodiversity", 2.5), ("forestry", 2.5), ("wildlife", 2.5),
        ("hydrology", 2.5), ("climate change", 2.0), ("environmental science", 3.0),
        ("chemistry", 3.0), ("physics", 3.0), ("biology", 3.0), ("botany", 3.0), ("zoology", 3.0),
        ("mathematics", 2.5), ("statistics", 2.0), ("actuarial", 2.0), ("geology", 3.0),
        ("meteorology", 3.0), ("health sciences", 3.5), ("college of health", 3.5),
        ("college of biological", 3.5), ("college of agriculture", 3.5), ("faculty of science", 3.0),
    ),
    "Business & Economics": (
        ("business administration", 3.5), ("strategic management", 3.0), ("procurement", 2.5),
        ("supply chain", 3.0), ("human resource", 3.0), ("entrepreneurship", 3.0),
        ("accounting", 3.0), ("auditing", 3.0), ("corporate governance", 3.0),
        ("financial performance", 3.0), ("microfinance", 3.0), ("banking", 3.0),
        ("commercial banks", 3.0), ("sacco", 3.0), ("capital markets", 3.0),
        ("nairobi securities exchange", 3.5), ("monetary policy", 3.0), ("fiscal policy", 3.0),
        ("macroeconomic", 3.0), ("econometric", 2.5), ("economics", 3.0), ("finance", 2.5),
        ("marketing", 2.5), ("customer satisfaction", 2.5), ("competitive advantage", 2.5),
        ("project management", 2.5), ("organizational performance", 3.0), ("sme", 2.5),
        ("small and medium enterprises", 3.0), ("taxation", 2.5), ("insurance", 2.5),
        ("commerce", 3.0), ("mba", 3.0), ("school of business", 3.5), ("faculty of commerce", 3.5),
        ("school of economics", 3.5), ("agribusiness", 2.5), ("tourism management", 2.0),
        ("hospitality", 2.0), ("real estate", 2.0),
    ),
    "Humanities, Education & Social Sciences": (
        ("education", 2.5), ("pedagogy", 3.0), ("curriculum", 3.0), ("secondary schools", 3.0),
        ("primary schools", 3.0), ("teachers", 2.5), ("academic performance", 2.5),
        ("sociology", 3.0), ("anthropology", 3.0), ("psychology", 3.0), ("counselling", 3.0),
        ("counseling", 3.0), ("social work", 3.0), ("criminology", 3.0), ("political science", 3.0),
        ("international relations", 3.0), ("diplomacy", 3.0), ("peace and conflict", 3.0),
        ("public administration", 2.5), ("devolution", 2.5), ("county government", 2.0),
        ("law", 2.5), ("jurisprudence", 3.0), ("constitutional", 2.5), ("human rights", 2.5),
        ("linguistics", 3.0), ("literature", 2.5), ("kiswahili", 3.0), ("communication studies", 3.0),
        ("journalism", 3.0), ("media studies", 3.0), ("history", 2.5), ("philosophy", 3.0),
        ("theology", 3.0), ("religious studies", 3.0), ("gender studies", 3.0),
        ("development studies", 3.0), ("demography", 2.5), ("urban planning", 2.0),
        ("geography", 2.0), ("library and information", 2.5), ("school of education", 3.5),
        ("school of law", 3.5), ("faculty of arts", 3.5), ("humanities", 3.5), ("social sciences", 3.5),
    ),
}


def classify_discipline_stratum(
    *,
    community_name: Optional[str] = None,
    collection_name: Optional[str] = None,
    department: Optional[str] = None,
    subjects: Optional[Sequence[str]] = None,
    title: Optional[str] = None,
    abstract: Optional[str] = None,
    min_confidence: float = 0.45,
) -> Tuple[str, float]:
    """Classify an academic submission into one of the 4 MSc thesis discipline strata,
    or 'Unassigned' if confidence is below min_confidence."""
    # Higher weight on institutional hierarchy (community/collection/department) + subjects + title
    weighted_sources: List[Tuple[str, float]] = [
        (" ".join(filter(None, [community_name, collection_name, department])).lower(), 1.8),
        (" ".join(subjects or []).lower(), 1.4),
        ((title or "").lower(), 1.2),
        ((abstract or "")[:1200].lower(), 0.5),
    ]

    scores: Dict[str, float] = {d: 0.0 for d in THESIS_DISCIPLINES}
    for text, src_w in weighted_sources:
        if not text:
            continue
        for disc, kw_list in _DISCIPLINE_KEYWORDS.items():
            for kw, kw_w in kw_list:
                if len(kw) <= 3:
                    if re.search(rf"\b{re.escape(kw)}\b", text):
                        scores[disc] += kw_w * src_w
                elif kw in text:
                    scores[disc] += kw_w * src_w

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best_disc, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    total_score = sum(scores.values())

    if best_score < 2.0 or total_score <= 0.0:
        return "Unassigned", 0.0

    # Confidence combines dominance margin and absolute evidence strength
    share = best_score / total_score
    margin = (best_score - second_score) / max(best_score, 1e-6)
    strength = min(1.0, best_score / 8.0)
    conf = round(min(0.99, 0.45 * share + 0.30 * margin + 0.25 * strength), 4)
    if conf < min_confidence:
        return "Unassigned", conf
    return best_disc, conf


_DOCTORAL_RE = re.compile(
    r"\b(?:doctor\s+of\s+philosophy|doctoral\s+dissertation|doctoral\s+thesis|ph\.?\s*d\.?\s*(?:thesis|dissertation|degree)?|d\.?\s*phil\.?|doctorate)\b",
    re.I,
)
_MASTERS_RE = re.compile(
    r"\b(?:master(?:'s|\s+of)\s+(?:science|arts|business|education|laws|public|philosophy|technology|engineering|commerce|medicine|applied|project|information)"
    r"|master(?:'s)?\s+thesis|master(?:'s)?\s+research\s+project|\bm\.?\s*sc\.?\b|\bm\.?\s*b\.?\s*a\.?\b|\bm\.?\s*ed\.?\b|\bm\.?\s*a\.?\s+thesis\b|\bm\.?\s*phil\.?\b|\bll\.?\s*m\.?\b|postgraduate\s+thesis)\b",
    re.I,
)
_UNDERGRAD_RE = re.compile(
    r"\b(?:bachelor(?:'s|\s+of)\s+(?:science|arts|business|commerce|education|laws|technology|engineering|architecture)"
    r"|undergraduate\s+(?:research\s+)?project|b\.?\s*sc\.?\s+project|b\.?\s*a\.?\s+project|b\.?\s*ed\.?\s+project|degree\s+of\s+bachelor|senior\s+project|honours\s+project)\b",
    re.I,
)


def classify_doc_type(
    *,
    dc_type: Optional[str] = None,
    collection_name: Optional[str] = None,
    community_name: Optional[str] = None,
    title: Optional[str] = None,
    title_page_text: Optional[str] = None,
) -> str:
    """Classify degree level into one of the 3 MSc thesis strata:
    'Doctoral Dissertation', 'Master's Thesis', or 'Undergraduate Project'."""
    # Check title page first (most authoritative), then dc.type / collection / title
    for source in (
        (title_page_text or "")[:5000],
        " ".join(filter(None, [dc_type, collection_name, community_name, title])),
    ):
        if not source:
            continue
        if _DOCTORAL_RE.search(source):
            return "Doctoral Dissertation"
        if _MASTERS_RE.search(source):
            return "Master's Thesis"
        if _UNDERGRAD_RE.search(source):
            return "Undergraduate Project"

    low = " ".join(filter(None, [dc_type, collection_name, title])).lower()
    if "dissertation" in low:
        return "Doctoral Dissertation"
    if "thesis" in low or "postgraduate" in low:
        return "Master's Thesis"
    if "project" in low or "undergraduate" in low:
        return "Undergraduate Project"
    return "Master's Thesis"


# ---------------------------------------------------------------------------
# 4. Dual-Date Provenance Verification (Chapter 3 Section 3.7)
# ---------------------------------------------------------------------------

_MONTH_YEAR_RE = re.compile(
    r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s*,?\s*((?:19|20)\d{2})\b",
    re.I,
)
_SUBMITTED_YEAR_RE = re.compile(
    r"(?:copyright|©|submitted|dated|declaration|signed|award\s+of|partial\s+fulfil?lment|nairobi|kenya|university)[^\n]{0,80}\b((?:19|20)\d{2})\b",
    re.I,
)
_STANDALONE_YEAR_LINE_RE = re.compile(r"^\s*(?:©\s*)?((?:19|20)\d{2})\s*$", re.M)


def extract_internal_pdf_year(first_pages_text: str) -> Tuple[Optional[int], Optional[str]]:
    """Parse the internal submission/publication year from the first 4 pages of a PDF
    (title page, declaration, copyright block) while ignoring reference citations."""
    if not first_pages_text or not first_pages_text.strip():
        return None, None

    # Truncate before References/Abstract/Chapter One if present so we only inspect front matter
    front = first_pages_text[:9000]
    m_stop = re.search(r"(?im)^\s*(?:chapter\s+(?:one|1)|references|bibliography|table\s+of\s+contents)\b", front)
    if m_stop and m_stop.start() > 200:
        front = front[: m_stop.start()]

    candidates: List[Tuple[int, int, str]] = []  # (priority, year, snippet)

    # Priority 1: Month + Year (e.g., "NOVEMBER, 2018" or "June 2019") on title/declaration page
    for m in _MONTH_YEAR_RE.finditer(front):
        yr = int(m.group(1))
        if 1970 <= yr <= 2030:
            snippet = front[max(0, m.start() - 35) : min(len(front), m.end() + 35)].replace("\n", " ").strip()
            candidates.append((1, yr, snippet))

    # Priority 2: Standalone year line on title page (e.g., "2017")
    for m in _STANDALONE_YEAR_LINE_RE.finditer(front):
        yr = int(m.group(1))
        if 1970 <= yr <= 2030:
            snippet = front[max(0, m.start() - 40) : min(len(front), m.end() + 40)].replace("\n", " ").strip()
            candidates.append((2, yr, snippet))

    # Priority 3: Contextual submission/copyright/declaration year
    for m in _SUBMITTED_YEAR_RE.finditer(front):
        yr = int(m.group(1))
        if 1970 <= yr <= 2030:
            snippet = front[max(0, m.start() - 20) : min(len(front), m.end() + 20)].replace("\n", " ").strip()
            candidates.append((3, yr, snippet))

    if not candidates:
        return None, None

    # Prefer highest priority (lowest number); among ties prefer the most recent plausible front-matter year
    # (declaration date is often equal to or 1 year after registration year, never picking a founding year like 1970)
    best_prio = min(c[0] for c in candidates)
    top = [c for c in candidates if c[0] == best_prio]
    # Filter out university founding years if a modern year is present
    modern = [c for c in top if c[1] >= 1995]
    chosen = max(modern or top, key=lambda c: c[1])
    return chosen[1], chosen[2][:240]


@dataclass
class DualDateProvenanceResult:
    repo_year: Optional[int]
    internal_pdf_year: Optional[int]
    year_verified: Optional[int]
    date_conflict_flag: bool
    provenance_status: str  # VERIFIED_PRE_CUTOFF, POST_CUTOFF_YEAR, PRE_MIN_YEAR, DATE_CONFLICT_NEEDS_REVIEW
    exclusion_reason: Optional[str]


def evaluate_dual_date_provenance(
    *,
    repo_year: Optional[int],
    internal_pdf_year: Optional[int],
    min_year: int = 2014,
    max_year: int = 2020,
) -> DualDateProvenanceResult:
    """Apply Chapter 3 Section 3.7 Dual-Date Provenance Cross-Check:
    - If EITHER repo_year or internal_pdf_year > max_year -> EXCLUDED (POST_CUTOFF_YEAR).
    - If BOTH present and abs(repo_year - internal_pdf_year) > 2 -> DATE_CONFLICT_NEEDS_REVIEW.
    - If BOTH missing -> DATE_CONFLICT_NEEDS_REVIEW (unresolved date).
    - If consistent & <= max_year:
        year_verified = repo_year if within 1 year else min(repo_year, internal_pdf_year)
        if year_verified < min_year -> EXCLUDED (PRE_MIN_YEAR)
        else -> VERIFIED_PRE_CUTOFF.
    """
    # 1. Strict post-cutoff rejection if EITHER date exceeds max_year
    if (repo_year is not None and repo_year > max_year) or (internal_pdf_year is not None and internal_pdf_year > max_year):
        conflict = (
            repo_year is not None
            and internal_pdf_year is not None
            and abs(repo_year - internal_pdf_year) > 2
        )
        return DualDateProvenanceResult(
            repo_year=repo_year,
            internal_pdf_year=internal_pdf_year,
            year_verified=max(y for y in (repo_year, internal_pdf_year) if y is not None),
            date_conflict_flag=conflict,
            provenance_status="POST_CUTOFF_YEAR",
            exclusion_reason="POST_CUTOFF_YEAR",
        )

    # 2. Both missing -> unresolved date, needs review
    if repo_year is None and internal_pdf_year is None:
        return DualDateProvenanceResult(
            repo_year=None,
            internal_pdf_year=None,
            year_verified=None,
            date_conflict_flag=True,
            provenance_status="DATE_CONFLICT_NEEDS_REVIEW",
            exclusion_reason="UNRESOLVED_OR_CONFLICTING_DATE",
        )

    # 3. Both present -> check consistency (<= 2 years discrepancy)
    if repo_year is not None and internal_pdf_year is not None:
        diff = abs(repo_year - internal_pdf_year)
        if diff > 2:
            return DualDateProvenanceResult(
                repo_year=repo_year,
                internal_pdf_year=internal_pdf_year,
                year_verified=None,
                date_conflict_flag=True,
                provenance_status="DATE_CONFLICT_NEEDS_REVIEW",
                exclusion_reason="UNRESOLVED_OR_CONFLICTING_DATE",
            )
        verified = repo_year if diff <= 1 else min(repo_year, internal_pdf_year)
    else:
        # Single valid pre-cutoff date available
        verified = repo_year if repo_year is not None else internal_pdf_year

    if verified is not None and verified < min_year:
        return DualDateProvenanceResult(
            repo_year=repo_year,
            internal_pdf_year=internal_pdf_year,
            year_verified=verified,
            date_conflict_flag=False,
            provenance_status="PRE_MIN_YEAR",
            exclusion_reason="OUTSIDE_YEAR_COHORT",
        )

    return DualDateProvenanceResult(
        repo_year=repo_year,
        internal_pdf_year=internal_pdf_year,
        year_verified=verified,
        date_conflict_flag=False,
        provenance_status="VERIFIED_PRE_CUTOFF",
        exclusion_reason=None,
    )


# ---------------------------------------------------------------------------
# 5. DPA 2019 Salted SHA-256 Author Pseudonymisation
# ---------------------------------------------------------------------------

def normalize_author_key(raw_name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (raw_name or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def compute_author_pseudonym_id(raw_author_name: Optional[str], doc_id_fallback: str = "0") -> str:
    """Deterministically compute a salted HMAC-SHA256 pseudonym AUTH_<12-hex> from author name,
    or UNKNOWN_<doc_id> when missing."""
    norm = normalize_author_key(raw_author_name or "")
    if not norm or norm in {"unknown", "anonymous", "none", "n a", "na"}:
        safe_fb = re.sub(r"[^A-Za-z0-9_-]", "", str(doc_id_fallback)) or "0"
        return f"UNKNOWN_{safe_fb}"
    secret = get_settings().secret_key.encode("utf-8")
    digest = hmac.new(secret, f"arh_dpa2019_v1:{norm}".encode("utf-8"), hashlib.sha256).hexdigest()[:12].upper()
    return f"AUTH_{digest}"


def get_or_create_author_pseudonym(
    db: Session,
    raw_author_name: Optional[str],
    doc_id_fallback: str = "0",
) -> str:
    """Persist the author_id <-> raw_author_name mapping strictly inside author_pseudonym_keys
    (separate access-controlled table, NEVER exported in research bundles)."""
    norm = normalize_author_key(raw_author_name or "")
    if not norm or norm in {"unknown", "anonymous", "none", "n a", "na"}:
        return compute_author_pseudonym_id(None, doc_id_fallback=doc_id_fallback)

    existing = db.query(AuthorPseudonymKey).filter(AuthorPseudonymKey.normalized_name == norm).first()
    if existing:
        return existing.author_id

    pseudo = compute_author_pseudonym_id(raw_author_name, doc_id_fallback=doc_id_fallback)
    existing_by_id = db.query(AuthorPseudonymKey).filter(AuthorPseudonymKey.author_id == pseudo).first()
    if existing_by_id:
        return existing_by_id.author_id

    rec = AuthorPseudonymKey(
        author_id=pseudo,
        normalized_name=norm,
        raw_author_name=(raw_author_name or "").strip()[:512],
        salt_version="v1",
    )
    db.add(rec)
    db.flush()
    return pseudo
