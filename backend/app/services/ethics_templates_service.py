from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Inches, Pt, RGBColor
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.models.models import ApplicationSetting, DocumentFile, Repository

ETHICS_PROFILE_KEY = "ethics_researcher_profile"

DEFAULT_RESEARCHER_PROFILE: Dict[str, str] = {
    "researcher_name": "[Your Full Name]",
    "student_reg_no": "[Your Student Registration Number, e.g., MSC/CS/0000/2024]",
    "national_id_no": "[Your Kenyan National ID / Passport Number]",
    "email": "[your.email@riarauniversity.ac.ke]",
    "phone": "[+254 7XX XXX XXX]",
    "postal_address": "P.O. Box 49940 – 00100, Nairobi, Kenya",
    "institution": "Riara University",
    "school_department": "School of Computing Sciences",
    "degree_programme": "Master of Science in Computer Science",
    "supervisor_1": "[Primary Supervisor Name & Title, e.g., Dr. ...]",
    "supervisor_2": "[Second Supervisor Name & Title (if applicable)]",
    "thesis_title": "A Linguistic and Stylometric Analysis of False Positives in AI-Generated Text Detection Within Kenyan Academic Writing",
    "study_period": "January 2026 – December 2026",
    "corpus_cutoff_note": "Publicly accessible pre-2021 (2014–2020) open-access Kenyan postgraduate theses and dissertations",
}

CORE_ETHICS_TEMPLATES: List[Dict[str, str]] = [
    {
        "key": "nacosti_pack",
        "title": "NACOSTI Research License Application Package",
        "authority": "National Commission for Science, Technology & Innovation (NACOSTI)",
        "category": "National Regulatory Permit",
        "filename": "01_NACOSTI_Research_License_Application_Package.docx",
        "description": (
            "Complete ready-to-sign NACOSTI license pack: formal Cover Letter to the Director General, "
            "Research Protocol Summary, Secondary Open-Access Corpus Methodology, Workplan & Budget, "
            "and Principal Investigator Declaration."
        ),
    },
    {
        "key": "riara_ierc",
        "title": "Riara University IERC / IREC Ethics Approval & Exemption Application",
        "authority": "Riara University Institutional Scientific & Ethical Review Committee (ISERC/IERC)",
        "category": "Institutional Ethics Review",
        "filename": "02_Riara_University_IERC_Ethics_Application_and_Exemption.docx",
        "description": (
            "Formal institutional ethics review submission requesting Minimal-Risk / Secondary Public Data "
            "Exemption for analysis of publicly archived pre-2021 theses, with risk-mitigation matrix and "
            "Applicant + Supervisor signature blocks."
        ),
    },
    {
        "key": "riara_intro_request",
        "title": "Riara University Postgraduate Introduction Letter Request",
        "authority": "Dean, School of Postgraduate Studies & Research, Riara University",
        "category": "University Authorization",
        "filename": "03_Riara_University_Postgraduate_Introduction_Letter_Request.docx",
        "description": (
            "Formal request to the Dean of Postgraduate Studies requesting an official university "
            "introduction letter addressed to NACOSTI and all Kenyan university libraries participating in your corpus."
        ),
    },
    {
        "key": "kenya_dpa_protocol",
        "title": "Kenya Data Protection Act (2019) & PII Redaction Compliance Protocol",
        "authority": "Office of the Data Protection Commissioner (ODPC) / Institutional Ethics Compliance",
        "category": "Data Governance & Privacy",
        "filename": "04_Kenya_DPA_2019_and_PII_Redaction_Protocol.docx",
        "description": (
            "Detailed legal and technical compliance protocol citing Kenya Data Protection Act No. 24 of 2019 "
            "(Sections 25, 30, 31, 52): salted SHA-256 author pseudonymisation, automated PII redaction, "
            "linkage-key isolation, and data retention schedule."
        ),
    },
    {
        "key": "integrity_undertaking",
        "title": "Academic Integrity, Responsible Harvesting & Non-Commercial Use Undertaking",
        "authority": "Host Universities, NACOSTI & Riara University Senate",
        "category": "Legal & Research Integrity",
        "filename": "05_Academic_Integrity_and_Non_Commercial_Data_Undertaking.docx",
        "description": (
            "Signed formal undertaking guaranteeing compliance with repository robots.txt, polite rate limits, "
            "open-access rights metadata, zero paywall/embargo bypass, zero redistribution of full texts, "
            "and strictly non-commercial academic use."
        ),
    },
]


def _safe_slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", (name or "University").strip()).strip("_")
    return s[:64] or "University"


def get_researcher_profile(db: Session) -> Dict[str, str]:
    row = db.query(ApplicationSetting).filter(ApplicationSetting.key == ETHICS_PROFILE_KEY).first()
    merged = dict(DEFAULT_RESEARCHER_PROFILE)
    if row and isinstance(row.value, dict):
        for k in DEFAULT_RESEARCHER_PROFILE:
            val = row.value.get(k)
            if isinstance(val, str) and val.strip():
                merged[k] = val.strip()
    return merged


def save_researcher_profile(
    db: Session,
    updates: Dict[str, Any],
    *,
    user_id: Optional[int] = None,
) -> Dict[str, str]:
    current = get_researcher_profile(db)
    for k in DEFAULT_RESEARCHER_PROFILE:
        if k in updates and updates[k] is not None:
            current[k] = str(updates[k]).strip() or DEFAULT_RESEARCHER_PROFILE[k]

    row = db.query(ApplicationSetting).filter(ApplicationSetting.key == ETHICS_PROFILE_KEY).first()
    if row is None:
        row = ApplicationSetting(
            key=ETHICS_PROFILE_KEY,
            value=current,
            category="ethics",
            description="Researcher profile used to auto-fill NACOSTI, IERC, and university ethics letters.",
            updated_by_user_id=user_id,
        )
        db.add(row)
    else:
        row.value = current
        row.updated_by_user_id = user_id
    db.commit()
    return current


def list_active_universities(db: Session) -> List[Dict[str, Any]]:
    """Aggregate every unique university repository registered or harvested in ARH."""
    repos = db.query(Repository).order_by(Repository.name.asc()).all()
    doc_counts = dict(
        db.query(DocumentFile.repository_id, func.count(DocumentFile.id))
        .group_by(DocumentFile.repository_id)
        .all()
    )
    dl_counts = dict(
        db.query(DocumentFile.repository_id, func.count(DocumentFile.id))
        .filter(DocumentFile.download_status == "downloaded")
        .group_by(DocumentFile.repository_id)
        .all()
    )

    grouped: Dict[str, Dict[str, Any]] = {}
    for r in repos:
        uni = (r.institution_canonical or r.institution_name or r.name or "Unknown University").strip()
        if not uni or uni.lower() in {"dspace", "local", "manual uploads"}:
            uni = r.name or r.base_url
        key = uni.lower()
        dc = int(doc_counts.get(r.id, 0))
        dlc = int(dl_counts.get(r.id, 0))
        if key not in grouped:
            grouped[key] = {
                "university_name": uni,
                "slug": _safe_slug(uni),
                "repository_url": r.base_url,
                "repository_urls": [r.base_url],
                "repository_ids": [r.id],
                "doc_count": dc,
                "downloaded_count": dlc,
                "country": r.country or "Kenya",
            }
        else:
            if r.base_url not in grouped[key]["repository_urls"]:
                grouped[key]["repository_urls"].append(r.base_url)
            grouped[key]["repository_ids"].append(r.id)
            grouped[key]["doc_count"] += dc
            grouped[key]["downloaded_count"] += dlc

    # Also include any university present only on DocumentFile.institution_canonical (e.g., uploaded docs)
    extra_unis = (
        db.query(DocumentFile.institution_canonical, func.count(DocumentFile.id))
        .filter(DocumentFile.institution_canonical.isnot(None))
        .group_by(DocumentFile.institution_canonical)
        .all()
    )
    for uni_raw, cnt in extra_unis:
        uni = (uni_raw or "").strip()
        if not uni or uni.lower() in {"dspace", "unknown", "unknown university"}:
            continue
        key = uni.lower()
        if key not in grouped:
            grouped[key] = {
                "university_name": uni,
                "slug": _safe_slug(uni),
                "repository_url": "Institutional Digital Repository",
                "repository_urls": ["Institutional Digital Repository"],
                "repository_ids": [],
                "doc_count": int(cnt),
                "downloaded_count": int(cnt),
                "country": "Kenya",
            }

    results = sorted(grouped.values(), key=lambda x: (-x["downloaded_count"], x["university_name"].lower()))
    return results


# ---------------------------------------------------------------------------
# Formal Word (.docx) Formatting Helpers
# ---------------------------------------------------------------------------

def _new_formal_doc(running_header: str) -> Document:
    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.95)
        section.bottom_margin = Inches(0.95)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)
        hdr = section.header.paragraphs[0]
        hdr.text = running_header
        hdr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for run in hdr.runs:
            run.font.name = "Times New Roman"
            run.font.size = Pt(8.5)
            run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
        ftr = section.footer.paragraphs[0]
        ftr.text = "Prepared for Formal Ethics, Regulatory & Institutional Research Approval — Ready to Print & Sign"
        ftr.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for run in ftr.runs:
            run.font.name = "Times New Roman"
            run.font.size = Pt(8.5)
            run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(11.5)
    normal.paragraph_format.line_spacing = 1.25
    normal.paragraph_format.space_after = Pt(5)
    return doc


def _banner_title(doc: Document, org_line: str, doc_title: str, subtitle: str) -> None:
    p1 = doc.add_paragraph()
    p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p1.paragraph_format.space_after = Pt(2)
    r1 = p1.add_run(org_line.upper())
    r1.font.name = "Times New Roman"
    r1.font.size = Pt(13)
    r1.bold = True
    r1.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    p2 = doc.add_paragraph()
    p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p2.paragraph_format.space_after = Pt(2)
    r2 = p2.add_run(doc_title)
    r2.font.name = "Times New Roman"
    r2.font.size = Pt(12)
    r2.bold = True
    r2.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)

    p3 = doc.add_paragraph()
    p3.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p3.paragraph_format.space_after = Pt(10)
    r3 = p3.add_run(subtitle)
    r3.font.name = "Times New Roman"
    r3.font.size = Pt(10)
    r3.italic = True
    r3.font.color.rgb = RGBColor(0x47, 0x55, 0x69)


def _sec_head(doc: Document, title: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(title)
    r.font.name = "Times New Roman"
    r.font.size = Pt(12)
    r.bold = True
    r.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)


def _para(doc: Document, text: str, *, bold: bool = False, italic: bool = False, align: Any = None, space_after: float = 5.5) -> None:
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    p.paragraph_format.line_spacing = 1.25
    p.paragraph_format.space_after = Pt(space_after)
    r = p.add_run(text)
    r.font.name = "Times New Roman"
    r.font.size = Pt(11.5)
    r.bold = bold
    r.italic = italic


def _bullet(doc: Document, lead: str, text: str) -> None:
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.line_spacing = 1.2
    p.paragraph_format.space_after = Pt(3.5)
    r1 = p.add_run(lead)
    r1.font.name = "Times New Roman"
    r1.font.size = Pt(11)
    r1.bold = True
    r2 = p.add_run(text)
    r2.font.name = "Times New Roman"
    r2.font.size = Pt(11)


def _kv_table(doc: Document, rows: List[Tuple[str, str]]) -> None:
    tbl = doc.add_table(rows=len(rows), cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.style = "Table Grid"
    for i, (k, v) in enumerate(rows):
        c0, c1 = tbl.rows[i].cells
        shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="F1F5F9"/>')
        c0._tc.get_or_add_tcPr().append(shd)
        p0 = c0.paragraphs[0]
        p0.paragraph_format.space_after = Pt(2)
        r0 = p0.add_run(k)
        r0.font.name = "Times New Roman"
        r0.font.size = Pt(10.5)
        r0.bold = True

        p1 = c1.paragraphs[0]
        p1.paragraph_format.space_after = Pt(2)
        r1 = p1.add_run(v)
        r1.font.name = "Times New Roman"
        r1.font.size = Pt(10.5)
    doc.add_paragraph().paragraph_format.space_after = Pt(4)


def _grid_table(doc: Document, headers: List[str], rows: List[List[str]]) -> None:
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.style = "Table Grid"
    for c_idx, h in enumerate(headers):
        cell = tbl.rows[0].cells[c_idx]
        shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="1E293B"/>')
        cell._tc.get_or_add_tcPr().append(shd)
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(2)
        r = p.add_run(h)
        r.font.name = "Times New Roman"
        r.font.size = Pt(10)
        r.bold = True
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    for r_idx, row in enumerate(rows):
        bg = "F8FAFC" if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row):
            cell = tbl.rows[r_idx + 1].cells[c_idx]
            shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{bg}"/>')
            cell._tc.get_or_add_tcPr().append(shd)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(str(val))
            r.font.name = "Times New Roman"
            r.font.size = Pt(10)
    doc.add_paragraph().paragraph_format.space_after = Pt(4)


def _signature_block(doc: Document, parties: List[Tuple[str, str]]) -> None:
    _sec_head(doc, "SIGNATURES AND FORMAL ENDORSEMENT")
    tbl = doc.add_table(rows=len(parties), cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.style = "Table Grid"
    for i, (role_label, name_val) in enumerate(parties):
        c0, c1 = tbl.rows[i].cells
        p0 = c0.paragraphs[0]
        p0.paragraph_format.space_after = Pt(3)
        r0 = p0.add_run(f"{role_label}\n")
        r0.font.name = "Times New Roman"
        r0.font.size = Pt(10.5)
        r0.bold = True
        r0b = p0.add_run(f"Name: {name_val}")
        r0b.font.name = "Times New Roman"
        r0b.font.size = Pt(10.5)

        p1 = c1.paragraphs[0]
        p1.paragraph_format.space_after = Pt(3)
        r1 = p1.add_run("Signature: ______________________________\n\nDate: ___________________________________")
        r1.font.name = "Times New Roman"
        r1.font.size = Pt(10.5)


def _docx_to_bytes(doc: Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Template Generators
# ---------------------------------------------------------------------------

def build_nacosti_pack_docx(profile: Dict[str, str], universities: List[Dict[str, Any]]) -> bytes:
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    doc = _new_formal_doc("NACOSTI Research License Application Package — Ready to Sign")
    _banner_title(
        doc,
        "NATIONAL COMMISSION FOR SCIENCE, TECHNOLOGY AND INNOVATION (NACOSTI)",
        "APPLICATION FOR RESEARCH LICENSE (SCIENCE, TECHNOLOGY AND INNOVATION ACT, 2013)",
        f"Prepared by {profile['researcher_name']} · {profile['institution']} · {today}",
    )

    _para(doc, f"{profile['researcher_name']}\n{profile['school_department']}, {profile['institution']}\n{profile['postal_address']}\nEmail: {profile['email']} | Tel: {profile['phone']}\nDate: {today}", space_after=8)

    _para(doc, "The Director General,\nNational Commission for Science, Technology and Innovation (NACOSTI),\nOff Waiyaki Way, Upper Kabete,\nP.O. Box 30623 – 00100,\nNairobi, Kenya.", bold=True, space_after=8)

    _para(doc, "Dear Sir/Madam,", space_after=6)
    _para(doc, f"RE: APPLICATION FOR RESEARCH LICENSE — \"{profile['thesis_title'].upper()}\"", bold=True, space_after=6)

    _para(
        doc,
        f"I am a postgraduate student pursuing a {profile['degree_programme']} in the {profile['school_department']} at "
        f"{profile['institution']} (Registration No.: {profile['student_reg_no']}). I respectfully apply for a NACOSTI "
        f"Research License pursuant to the Science, Technology and Innovation Act (No. 28 of 2013) to conduct empirical "
        f"computational linguistics and machine learning research titled \"{profile['thesis_title']}\".",
    )
    _para(
        doc,
        "This study investigates why contemporary automated AI-generated text detectors falsely flag authentic Kenyan "
        "academic prose as AI-generated. To guarantee an unambiguous human-authored ground truth prior to the public "
        "release of ChatGPT (November 2022) and modern large language models, the study analyses exclusively publicly "
        "accessible, open-access postgraduate theses and dissertations archived in Kenyan university digital institutional "
        "repositories between 2014 and 2020 (strictly prior to 1 January 2021). No human participants will be recruited, "
        "interviewed, surveyed, or subjected to any physical or psychological intervention.",
    )

    _sec_head(doc, "1. APPLICANT & STUDY IDENTIFICATION SUMMARY")
    _kv_table(
        doc,
        [
            ("Principal Investigator (Applicant)", profile["researcher_name"]),
            ("Student Registration Number", profile["student_reg_no"]),
            ("National ID / Passport Number", profile["national_id_no"]),
            ("Host Academic Institution", f"{profile['institution']} — {profile['school_department']}"),
            ("Degree Programme", profile["degree_programme"]),
            ("Academic Supervisor(s)", f"{profile['supervisor_1']}; {profile['supervisor_2']}"),
            ("Research Title", profile["thesis_title"]),
            ("Proposed Study Period", profile["study_period"]),
            ("Data Classification", "Secondary Open-Access Institutional Repository Documents (Pre-2021, Zero Human Subjects)"),
            ("Ethical & Statutory Compliance", "Kenya Data Protection Act (No. 24 of 2019); Riara University ISERC/IERC"),
        ],
    )

    _sec_head(doc, "2. TARGET KENYAN UNIVERSITY OPEN-ACCESS REPOSITORIES")
    uni_rows = [
        [str(i + 1), u["university_name"], u["repository_url"], str(u["downloaded_count"] or u["doc_count"] or "Pending")]
        for i, u in enumerate(universities)
    ] or [["1", "University of Nairobi", "https://erepository.uonbi.ac.ke", "Open-Access DSpace"]]
    _grid_table(doc, ["#", "Institution", "Institutional Repository URL", "Corpus Docs"], uni_rows)

    _sec_head(doc, "3. BRIEF METHODOLOGY, PRIVACY SAFEGUARDS & EXPECTED PUBLIC BENEFIT")
    _bullet(doc, "Objective 1 (Benchmarking): ", "Quantify empirical false-positive rates (with 95% Wilson confidence intervals, Cochran's Q, and Holm-adjusted McNemar tests) of open-source and commercial AI detectors on verified pre-2021 Kenyan academic prose.")
    _bullet(doc, "Objective 2 (Stylometric Profiling): ", "Identify statistically significant lexical, syntactic, burstiness, perplexity, and Kenyan academic discourse features associated with false positives using Mann–Whitney U, Cliff's delta, Benjamini–Hochberg FDR, VIF, and confounder-adjusted regression.")
    _bullet(doc, "Objective 3 (Explainable Modeling & Policy): ", "Train leakage-free author-grouped cross-validation models with out-of-fold TreeSHAP and controlled Leave-One-Group-Out feature ablation to inform fair academic integrity policies across Kenyan universities.")
    _bullet(doc, "Kenya DPA 2019 Safeguards: ", "All student names, supervisor names, admission numbers, emails, and telephone numbers are automatically scrubbed before analysis. Author names are irreversibly replaced with salted SHA-256 pseudonymous keys (AUTH_*), and full PDFs are never redistributed.")

    _sec_head(doc, "4. WORKPLAN & ESTIMATED BUDGET (SELF-SPONSORED)")
    _grid_table(
        doc,
        ["Phase", "Key Activities", "Duration", "Est. Cost (KES)"],
        [
            ["Phase 1: Approvals", "Riara University IERC approval, NACOSTI license & library notifications", "Month 1", "5,000"],
            ["Phase 2: Harvesting", "Polite OAI-PMH/DSpace API harvesting of pre-2021 open-access theses", "Months 2–3", "4,000"],
            ["Phase 3: Extraction", "Automated PII scrubbing, 140-feature extraction & neural detector scoring", "Months 4–5", "6,000"],
            ["Phase 4: Analysis", "Statistical testing, grouped-CV ML, SHAP & controlled ablation experiments", "Months 6–7", "5,000"],
            ["Phase 5: Dissemination", "Thesis defense, repository feedback reports & policy brief to CUE/universities", "Months 8–9", "10,000"],
            ["TOTAL", "Self-sponsored MSc academic research (no commercial funding)", "9 Months", "30,000"],
        ],
    )

    _sec_head(doc, "5. NACOSTI PORTAL SUBMISSION CHECKLIST")
    _bullet(doc, "[  ] ", "Completed NACOSTI online application form (https://research-portal.nacosti.go.ke).")
    _bullet(doc, "[  ] ", "Signed Riara University Postgraduate Introduction Letter.")
    _bullet(doc, "[  ] ", "Approved MSc Research Proposal (Chapters 1–3) & Riara University ISERC/IERC Clearance Letter.")
    _bullet(doc, "[  ] ", "Copy of Kenyan National ID / Passport & passport-size photograph.")
    _bullet(doc, "[  ] ", "NACOSTI application fee payment receipt (M-Pesa / eCitizen).")

    _para(doc, "I declare that the information provided in this application is true, complete, and strictly for non-commercial academic research. Upon completion, a copy of the final thesis will be deposited with NACOSTI and participating university libraries.", space_after=8)

    _signature_block(
        doc,
        [
            ("Principal Investigator (Applicant)", f"{profile['researcher_name']} ({profile['student_reg_no']})"),
            ("Academic Supervisor Endorsement", profile["supervisor_1"]),
        ],
    )
    return _docx_to_bytes(doc)


def build_riara_ierc_docx(profile: Dict[str, str], universities: List[Dict[str, Any]]) -> bytes:
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    doc = _new_formal_doc(f"{profile['institution']} ISERC/IERC Ethics Application — Ready to Sign")
    _banner_title(
        doc,
        f"{profile['institution']} — INSTITUTIONAL SCIENTIFIC AND ETHICAL REVIEW COMMITTEE (ISERC / IERC)",
        "APPLICATION FOR ETHICAL CLEARANCE & MINIMAL-RISK SECONDARY DATA EXEMPTION",
        f"Prepared by {profile['researcher_name']} · {profile['school_department']} · {today}",
    )

    _sec_head(doc, "SECTION A: PROTOCOL & INVESTIGATOR DETAILS")
    _kv_table(
        doc,
        [
            ("Protocol Title", profile["thesis_title"]),
            ("Principal Investigator", profile["researcher_name"]),
            ("Student Reg. No.", profile["student_reg_no"]),
            ("School / Department", profile["school_department"]),
            ("Degree Level", profile["degree_programme"]),
            ("Email / Telephone", f"{profile['email']} | {profile['phone']}"),
            ("Academic Supervisor(s)", f"{profile['supervisor_1']}; {profile['supervisor_2']}"),
            ("Review Category Requested", "Expedited Review / Minimal-Risk Exemption (Secondary Publicly Accessible Archival Text)"),
            ("Proposed Study Period", profile["study_period"]),
        ],
    )

    _sec_head(doc, "SECTION B: JUSTIFICATION FOR MINIMAL-RISK / SECONDARY PUBLIC DATA EXEMPTION")
    _para(
        doc,
        "This study requests expedited minimal-risk clearance on the following grounds aligned with national bioethics "
        "guidelines (NACOSTI Guidelines for Ethical Conduct of Biomedical & Social Research) and the Kenya Data "
        "Protection Act (No. 24 of 2019):",
    )
    _bullet(doc, "1. No Direct Human Subject Involvement: ", "No living individuals are recruited, contacted, observed, interviewed, or exposed to experimental interventions.")
    _bullet(doc, "2. Exclusively Public Open-Access Scholarly Works: ", f"The corpus comprises exclusively publicly archived pre-2021 (2014–2020) postgraduate theses and dissertations voluntarily deposited in open-access Kenyan university digital repositories ({len(universities)} institution(s) identified). Access controls, paywalls, and embargoes are strictly respected and never bypassed.")
    _bullet(doc, "3. Proactive De-Identification Beyond Repository Defaults: ", "Although theses are public records with named authors, this study deliberately strips all author names, supervisor names, registration numbers, emails, and phone numbers prior to computational analysis and replaces author identities with salted SHA-256 pseudonymous codes (AUTH_XXXXXXXXXXXX). No individual student or thesis is ever singled out or accused of misconduct.")
    _bullet(doc, "4. High Positive Societal & Academic Benefit: ", "By empirically quantifying false-positive bias in AI text detectors against Kenyan academic English, this research protects university students across Kenya from unjust academic misconduct accusations.")

    _sec_head(doc, "SECTION C: ETHICAL RISK & MITIGATION MATRIX")
    _grid_table(
        doc,
        ["Potential Risk", "Severity", "Technical & Procedural Mitigation Implemented in ARH"],
        [
            ["Re-identification of thesis authors in exported datasets", "Low", "Automated regex + metadata PII scrubbing; salted SHA-256 AUTH_* pseudonymisation; linkage key isolated outside export folders."],
            ["Excessive load on university repository servers", "Low", "Official OAI-PMH / DSpace REST APIs prioritized; robots.txt respected; polite rate-limiting (1.5–3s delay); strictly bounded pre-2021 date filters."],
            ["Copyright infringement or redistribution of full theses", "Low", "Full PDFs retained only locally in access-controlled workspace for feature computation; only aggregate statistics & anonymised excerpts appear in thesis."],
            ["Misinterpretation of pre-2021 AI detector flags", "Low", "Pre-2021 cutoff proves documents are human-authored; high detector scores are explicitly reported as detector FALSE POSITIVES, never student misconduct."],
        ],
    )

    _sec_head(doc, "SECTION D: RESEARCHER ETHICAL DECLARATION")
    _para(
        doc,
        "I hereby undertake to conduct this study strictly in accordance with the approved protocol, the ethical standards "
        f"of {profile['institution']}, the Kenya Data Protection Act (2019), and NACOSTI regulations. I will immediately "
        "notify the ISERC/IERC of any material protocol modifications and will store all research artifacts securely.",
        space_after=8,
    )

    _signature_block(
        doc,
        [
            ("Principal Investigator", f"{profile['researcher_name']} ({profile['student_reg_no']})"),
            ("Primary Academic Supervisor", profile["supervisor_1"]),
            ("Head of Department / Dean, School", f"Dean, {profile['school_department']}, {profile['institution']}"),
        ],
    )
    return _docx_to_bytes(doc)


def build_riara_intro_request_docx(profile: Dict[str, str], universities: List[Dict[str, Any]]) -> bytes:
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    doc = _new_formal_doc(f"{profile['institution']} Introduction Letter Request — Ready to Sign")
    _banner_title(
        doc,
        f"{profile['institution']}",
        "REQUEST FOR POSTGRADUATE RESEARCH INTRODUCTION LETTER (NACOSTI & UNIVERSITY LIBRARIES)",
        f"{profile['school_department']} · {today}",
    )

    _para(doc, f"{profile['researcher_name']}\nReg. No.: {profile['student_reg_no']}\n{profile['degree_programme']}\n{profile['school_department']}, {profile['institution']}\nEmail: {profile['email']} | Tel: {profile['phone']}\nDate: {today}", space_after=8)

    _para(doc, f"The Dean,\nSchool of Postgraduate Studies and Research,\n{profile['institution']},\n{profile['postal_address']}.", bold=True, space_after=8)
    _para(doc, f"Through:\nThe Dean, {profile['school_department']} & Primary Supervisor ({profile['supervisor_1']}).", italic=True, space_after=8)

    _para(doc, "Dear Professor/Dr.,", space_after=6)
    _para(doc, f"RE: REQUEST FOR OFFICIAL UNIVERSITY INTRODUCTION LETTER FOR NACOSTI LICENSE AND INSTITUTIONAL REPOSITORY RESEARCH", bold=True, space_after=6)

    _para(
        doc,
        f"I am a registered {profile['degree_programme']} candidate (Reg. No.: {profile['student_reg_no']}) in the "
        f"{profile['school_department']}. Having successfully developed my MSc thesis proposal titled "
        f"\"{profile['thesis_title']}\", I kindly request an official institutional introduction letter from the School "
        f"of Postgraduate Studies to support my research license application at the National Commission for Science, "
        f"Technology and Innovation (NACOSTI) and formal courtesy notifications to participating Kenyan university libraries.",
    )
    _para(
        doc,
        "The empirical phase of my study examines publicly accessible, open-access pre-2021 (2014–2020) postgraduate theses "
        "archived in institutional digital repositories across Kenya to identify linguistic and stylometric drivers of false "
        "positives in automated AI-generated text detectors. The target repositories are listed below:",
    )
    for u in universities:
        _bullet(doc, f"{u['university_name']}: ", f"{u['repository_url']}")
    if not universities:
        _bullet(doc, "Kenyan Public & Private University Repositories: ", "University of Nairobi, Kenyatta University, JKUAT, Strathmore University, Egerton University, Moi University, Maseno University, and Rongo University.")

    _para(
        doc,
        "Attached please find my approved proposal summary, supervisor endorsement, and Data Protection Act (2019) compliance "
        "protocol. I am grateful for your continued academic guidance and support.",
        space_after=8,
    )
    _para(doc, "Yours faithfully,", space_after=10)

    _signature_block(
        doc,
        [
            ("Applicant (MSc Candidate)", f"{profile['researcher_name']} ({profile['student_reg_no']})"),
            ("Supervisor Verification", profile["supervisor_1"]),
            ("Dean, School of Computing Sciences", "Recommendation & Stamp"),
        ],
    )
    return _docx_to_bytes(doc)


def build_kenya_dpa_protocol_docx(profile: Dict[str, str], universities: List[Dict[str, Any]]) -> bytes:
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    doc = _new_formal_doc("Kenya Data Protection Act (2019) & PII Redaction Protocol — Ready to Sign")
    _banner_title(
        doc,
        "DATA PROTECTION, PRIVACY & PII REDACTION COMPLIANCE PROTOCOL",
        "ALIGNED WITH THE KENYA DATA PROTECTION ACT (NO. 24 OF 2019)",
        f"Thesis Study: {profile['thesis_title']} · {today}",
    )

    _sec_head(doc, "1. STATUTORY BASIS & SCOPE")
    _para(
        doc,
        f"This protocol governs all data collection, processing, de-identification, storage, and archival operations conducted "
        f"by {profile['researcher_name']} ({profile['student_reg_no']}, {profile['institution']}) for the MSc thesis study "
        f"\"{profile['thesis_title']}\". Although the underlying source texts are publicly accessible open-access academic "
        f"theses deposited in university repositories prior to 1 January 2021, this study enforces strict statutory safeguards "
        f"in full compliance with the Kenya Data Protection Act, 2019 (No. 24 of 2019):",
    )
    _bullet(doc, "Section 25 (Principles of Data Protection): ", "Lawfulness, fairness, transparency, purpose limitation (strictly academic research), data minimisation (removing cover pages & personal identifiers), accuracy, and storage limitation.")
    _bullet(doc, "Section 30 & Section 52 (Historical, Statistical or Scientific Research): ", "Processing of publicly available scholarly records solely for scientific and statistical research with appropriate technical and organisational safeguards (pseudonymisation & non-redistribution).")
    _bullet(doc, "Section 31 (Data Protection by Design and by Default): ", "Automated PII scrubbing and salted cryptographic pseudonymisation are embedded directly inside the Academic Repository Harvester (ARH) software pipeline prior to any feature extraction or detector evaluation.")

    _sec_head(doc, "2. TECHNICAL DE-IDENTIFICATION & PII SCRUBBING SPECIFICATION")
    _grid_table(
        doc,
        ["Personal Data Element", "Risk in Raw Thesis PDF", "Automated ARH Technical Control"],
        [
            ["Student Full Name", "Cover page, declaration, headers", "Matched dynamically against Dublin Core dc.contributor.author and redacted to [AUTHOR_REDACTED] in View A prose; replaced by salted SHA-256 AUTH_<12-hex> ID in CSVs."],
            ["Supervisor Names", "Declaration & approval pages", "Front-matter stripping removes title/declaration/acknowledgement pages before prose extraction; regex catches residual supervisor lines."],
            ["Registration / Admission No.", "Title & declaration pages", "Pattern-matched and redacted (e.g., [REG_NO_REDACTED]) before detector scoring."],
            ["Email & Phone Numbers", "Cover page, CV, questionnaires", "Automated regex strips email addresses and Kenyan phone numbers (+254..., 07..., 01...) to [EMAIL_REDACTED] / [PHONE_REDACTED]."],
            ["Linkage Key (author_id <-> name)", "Potential re-identification", "Stored exclusively inside access-controlled authenticated PostgreSQL database; NEVER written to any exported CSV, ZIP, or thesis appendix."],
        ],
    )

    _sec_head(doc, "3. SECURITY, ACCESS CONTROL & DATA RETENTION SCHEDULE")
    _bullet(doc, "Access Control: ", "All harvested files reside on a password-protected, role-authenticated research server accessible solely to the Principal Investigator and authorized academic supervisors.")
    _bullet(doc, "No Commercial Sharing: ", "De-identified numerical feature tables (140 stylometric/linguistic metrics and aggregate detector scores) are used exclusively for thesis analysis and peer-reviewed scholarly publication. Full copyrighted thesis PDFs are never uploaded to public datasets or redistributed.")
    _bullet(doc, "Retention & Disposal: ", "Raw PDFs retained only through thesis examination and mandatory university audit period (maximum 24 months post-graduation), after which local PDF copies will be securely purged while retaining only fully anonymised reproducible statistical manifests and SHA-256 checksums.")

    _signature_block(
        doc,
        [
            ("Data Controller / Principal Investigator", f"{profile['researcher_name']} ({profile['student_reg_no']})"),
            ("Academic Supervisor Review", profile["supervisor_1"]),
        ],
    )
    return _docx_to_bytes(doc)


def build_integrity_undertaking_docx(profile: Dict[str, str], universities: List[Dict[str, Any]]) -> bytes:
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    doc = _new_formal_doc("Researcher Academic Integrity & Non-Commercial Data Undertaking")
    _banner_title(
        doc,
        "RESEARCHER ACADEMIC INTEGRITY, RESPONSIBLE HARVESTING & NON-COMMERCIAL DATA USE UNDERTAKING",
        f"{profile['institution']} — {profile['school_department']}",
        f"Principal Investigator: {profile['researcher_name']} · Date: {today}",
    )

    _para(
        doc,
        f"I, {profile['researcher_name']} (Registration No.: {profile['student_reg_no']}, National ID/Passport: "
        f"{profile['national_id_no']}), a postgraduate student at {profile['institution']}, solemnly declare and undertake "
        f"that in carrying out my MSc research study titled \"{profile['thesis_title']}\", I shall strictly observe the "
        f"following legal, technical, and ethical obligations:",
    )
    obligations = [
        ("1. Strictly Public Open-Access Scope: ", "I shall collect documents solely from publicly accessible open-access sections of institutional digital repositories. I shall never attempt to bypass authentication gates, institutional logins, paywalls, embargoes, or CAPTCHA challenges."),
        ("2. Polite & Responsible API Harvesting: ", "I shall prioritize official OAI-PMH and DSpace REST metadata endpoints, honour robots.txt directives, enforce polite inter-request delays (1.5–3.0 seconds), and limit downloads strictly to pre-2021 eligible academic theses."),
        ("3. Respect for Copyright & Institutional Attribution: ", "Copyright in all harvested theses remains entirely with the respective authors and host universities. I shall not republish, resell, or redistribute full original thesis documents in any public repository or commercial service."),
        ("4. Protection of Author Reputation: ", "Because all sampled theses were published before January 2021 (prior to generative LLM ubiquity), any automated AI detector flag is treated strictly as a detector false positive. No student, supervisor, or university shall be accused of academic misconduct or named negatively in any report."),
        ("5. Transparency & Research Reproducibility: ", "I shall preserve exact audit logs, SHA-256 manifests, and reproducible statistical code without fabricating, altering, or selectively hiding empirical results."),
        ("6. Benefit Sharing: ", "Upon successful thesis defense, I undertake to share an executive summary of empirical findings and policy recommendations with participating Kenyan university libraries and directorates of postgraduate studies."),
    ]
    for lead, body in obligations:
        _bullet(doc, lead, body)

    _para(doc, f"This undertaking covers data obtained from {len(universities)} institutional repository source(s) registered for this study and remains binding throughout and after completion of my degree.", space_after=8)

    _signature_block(
        doc,
        [
            ("Principal Investigator (Undertaking Signatory)", f"{profile['researcher_name']} ({profile['student_reg_no']})"),
            ("Witness / Academic Supervisor", profile["supervisor_1"]),
        ],
    )
    return _docx_to_bytes(doc)


def build_university_permission_docx(
    profile: Dict[str, str],
    *,
    university_name: str,
    repository_url: str,
    doc_count: int = 0,
) -> bytes:
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    doc = _new_formal_doc(f"Repository Research Permission Letter — {university_name}")
    _banner_title(
        doc,
        f"{profile['institution']} — {profile['school_department']}",
        "REQUEST FOR INSTITUTIONAL REPOSITORY RESEARCH PERMISSION & COURTESY NOTIFICATION",
        f"Host Institution: {university_name} · Date: {today}",
    )

    _para(
        doc,
        f"{profile['researcher_name']}\n"
        f"{profile['degree_programme']} Candidate (Reg. No.: {profile['student_reg_no']})\n"
        f"{profile['school_department']}, {profile['institution']}\n"
        f"{profile['postal_address']}\n"
        f"Email: {profile['email']} | Tel: {profile['phone']}\n"
        f"Date: {today}",
        space_after=8,
    )

    _para(
        doc,
        f"The University Librarian / Director, Directorate of Research & Postgraduate Studies,\n"
        f"{university_name},\n"
        f"Kenya.",
        bold=True,
        space_after=8,
    )

    _para(doc, "Dear Sir/Madam,", space_after=6)
    _para(
        doc,
        f"RE: REQUEST FOR PERMISSION TO ANALYSE PUBLICLY ACCESSIBLE PRE-2021 OPEN-ACCESS THESES FROM THE {university_name.upper()} DIGITAL REPOSITORY FOR MSc ACADEMIC RESEARCH",
        bold=True,
        space_after=6,
    )

    _para(
        doc,
        f"I am a Master of Science candidate in the {profile['school_department']} at {profile['institution']} "
        f"(Registration No.: {profile['student_reg_no']}), conducting my thesis research under the supervision of "
        f"{profile['supervisor_1']}. My research is titled: \"{profile['thesis_title']}\".",
    )
    _para(
        doc,
        f"I respectfully write to request formal permission and record institutional notification to include publicly "
        f"accessible, open-access postgraduate theses and dissertations archived prior to 1 January 2021 (2014–2020) "
        f"in the {university_name} Institutional Digital Repository ({repository_url}) within my multi-university Kenyan "
        f"academic research corpus.",
    )

    _sec_head(doc, "1. RESEARCH PURPOSE & VALUE TO KENYAN HIGHER EDUCATION")
    _para(
        doc,
        "Universities worldwide increasingly deploy automated AI-generated text detection tools (such as Turnitin AI, "
        "DrillBit, GPTZero, and Copyleaks) to safeguard academic integrity. However, emerging international evidence "
        "indicates that formal, structured, or second-language (L2) academic writing is disproportionately susceptible to "
        "false-positive flags. By benchmarking AI detectors exclusively on authentic pre-2021 Kenyan postgraduate writing "
        "(authored prior to the release of ChatGPT), this study empirically identifies which linguistic and stylometric "
        "features trigger false positives and formulates evidence-based academic integrity safeguards for Kenyan universities.",
    )

    _sec_head(doc, "2. INSTITUTIONAL SAFEGUARDS, TECHNICAL RESPECT & PRIVACY COMMITMENTS")
    _kv_table(
        doc,
        [
            ("Target Institutional Repository", f"{university_name} ({repository_url})"),
            ("Document Scope & Date Cutoff", "Publicly open-access theses/dissertations published 2014–2020 (strictly pre-2021)"),
            ("Current Harvested / Planned Records", f"{doc_count} open-access record(s) identified" if doc_count > 0 else "Stratified sample of publicly accessible pre-2021 open-access theses"),
            ("Server Etiquette & Access Controls", "Uses standard OAI-PMH / DSpace open endpoints with polite rate limits (1.5–3s delay); strictly honours robots.txt; zero bypassing of logins, paywalls, or embargoes."),
            ("Kenya DPA (2019) De-Identification", "All author names, supervisor names, registration numbers, emails, and telephone numbers are automatically scrubbed; authors are pseudonymised using salted SHA-256 codes (AUTH_*)."),
            ("Copyright & Non-Redistribution", "Full thesis documents are NEVER republished, shared commercially, or redistributed. Only anonymised aggregate statistics and linguistic metrics appear in the thesis."),
            ("Institutional Recognition", f"{university_name} is properly acknowledged as a scholarly contributor; no individual author or department is ever negatively identified."),
        ],
    )

    _sec_head(doc, "3. RECIPROCITY & DISSEMINATION")
    _para(
        doc,
        f"Upon completion of the study, I shall gladly provide the {university_name} Library and Directorate of Postgraduate "
        f"Studies with a complimentary copy of the final thesis and an executive policy brief summarising practical "
        f"guidelines for interpreting AI-detector reports fairly within Kenyan postgraduate assessment.",
    )
    _para(
        doc,
        "Attached for your verification are copies of my Riara University Introduction Letter, ISERC/IERC Ethics Clearance, "
        "NACOSTI Research License (or active application receipt), and Data Protection Act (2019) Compliance Protocol. "
        "Thank you sincerely for your kind consideration and support of Kenyan postgraduate scholarship.",
        space_after=8,
    )
    _para(doc, "Yours faithfully,", space_after=8)

    _signature_block(
        doc,
        [
            ("Principal Investigator (Applicant)", f"{profile['researcher_name']} ({profile['student_reg_no']})"),
            ("Academic Supervisor Endorsement", profile["supervisor_1"]),
            (f"Host Institution Approval ({university_name})", "University Librarian / Director of Research (Name, Signature & Official Stamp)"),
        ],
    )
    return _docx_to_bytes(doc)


def generate_ethics_document(
    db: Session,
    doc_key: str,
    *,
    university_name: Optional[str] = None,
    repository_url: Optional[str] = None,
    doc_count: int = 0,
) -> Tuple[bytes, str, str]:
    """Generate a ready-to-sign Word (.docx) or all-in-one ZIP archive.
    Returns (file_bytes, filename, media_type)."""
    profile = get_researcher_profile(db)
    universities = list_active_universities(db)

    if doc_key == "nacosti_pack":
        return (
            build_nacosti_pack_docx(profile, universities),
            "01_NACOSTI_Research_License_Application_Package.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if doc_key == "riara_ierc":
        return (
            build_riara_ierc_docx(profile, universities),
            "02_Riara_University_IERC_Ethics_Application_and_Exemption.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if doc_key == "riara_intro_request":
        return (
            build_riara_intro_request_docx(profile, universities),
            "03_Riara_University_Postgraduate_Introduction_Letter_Request.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if doc_key == "kenya_dpa_protocol":
        return (
            build_kenya_dpa_protocol_docx(profile, universities),
            "04_Kenya_DPA_2019_and_PII_Redaction_Protocol.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if doc_key == "integrity_undertaking":
        return (
            build_integrity_undertaking_docx(profile, universities),
            "05_Academic_Integrity_and_Non_Commercial_Data_Undertaking.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if doc_key == "university_letter":
        uni = (university_name or "Host University").strip()
        repo_u = (repository_url or "").strip()
        cnt = int(doc_count or 0)
        if not repo_u:
            matched = next((u for u in universities if u["university_name"].lower() == uni.lower()), None)
            if matched:
                repo_u = matched["repository_url"]
                cnt = matched["downloaded_count"] or matched["doc_count"]
            else:
                repo_u = "Institutional Digital Repository"
        fname = f"Permission_Letter_{_safe_slug(uni)}.docx"
        return (
            build_university_permission_docx(profile, university_name=uni, repository_url=repo_u, doc_count=cnt),
            fname,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if doc_key == "all_zip":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for tmpl in CORE_ETHICS_TEMPLATES:
                data, fname, _ = generate_ethics_document(db, tmpl["key"])
                zf.writestr(f"01_National_and_Riara_Approvals/{fname}", data)
            for idx, u in enumerate(universities, start=1):
                letter_bytes = build_university_permission_docx(
                    profile,
                    university_name=u["university_name"],
                    repository_url=u["repository_url"],
                    doc_count=u["downloaded_count"] or u["doc_count"],
                )
                zf.writestr(
                    f"02_University_Repository_Letters/{idx:02d}_Permission_Letter_{u['slug']}.docx",
                    letter_bytes,
                )
        ts = datetime.now(timezone.utc).strftime("%Y%m%d")
        return (
            buf.getvalue(),
            f"ARH_Ethics_NACOSTI_and_University_Approvals_Pack_{ts}.zip",
            "application/zip",
        )

    raise ValueError(f"Unknown ethics template key: {doc_key}")
