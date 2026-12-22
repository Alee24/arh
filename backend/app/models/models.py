from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="researcher")  # admin, researcher, viewer
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Institution(Base):
    __tablename__ = "institutions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    canonical_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    short_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    country: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    website_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    repositories: Mapped[List["Repository"]] = relationship("Repository", back_populates="institution")


class Repository(Base):
    __tablename__ = "repositories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[int] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True)
    institution_canonical: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    base_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    normalized_base_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True, index=True)
    entry_url: Mapped[str] = mapped_column(String(1024), unique=True, nullable=False, index=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, default="repository")  # repository, community, subcommunity, collection, submission, direct_link
    platform_type: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")  # dspace_7_8, dspace_5_6, eprints, invenio_rdm, digital_commons, oai_pmh, custom_web, direct_link
    discovery_strategy: Mapped[str] = mapped_column(String(64), nullable=False, default="rest_api")  # rest_api, oai_pmh, structured_sitemap, html_crawl, browser_automation, direct_link
    oai_pmh_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    api_base_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    robots_policy: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    concurrency_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    rate_limit_rps: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    output_directory: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    allowed_formats: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=lambda: ["pdf"])
    include_supplementary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    respect_robots_txt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_discovered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sync_checkpoint: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    sync_schedule_cron: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    extra_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    institution: Mapped["Institution"] = relationship("Institution", back_populates="repositories")
    communities: Mapped[List["Community"]] = relationship("Community", back_populates="repository", cascade="all, delete-orphan")
    collections: Mapped[List["Collection"]] = relationship("Collection", back_populates="repository", cascade="all, delete-orphan")
    submissions: Mapped[List["AcademicSubmission"]] = relationship("AcademicSubmission", back_populates="repository", cascade="all, delete-orphan")
    harvesting_jobs: Mapped[List["HarvestingJob"]] = relationship("HarvestingJob", back_populates="repository", cascade="all, delete-orphan")


class Community(Base):
    __tablename__ = "communities"
    __table_args__ = (
        UniqueConstraint("repository_id", "external_id", name="uq_community_repo_ext"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_community_id: Mapped[Optional[int]] = mapped_column(ForeignKey("communities.id", ondelete="SET NULL"), nullable=True, index=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    handle: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    path_slug: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    repository: Mapped["Repository"] = relationship("Repository", back_populates="communities")
    parent: Mapped[Optional["Community"]] = relationship("Community", remote_side=[id], backref="subcommunities")
    collections: Mapped[List["Collection"]] = relationship("Collection", back_populates="community")


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("repository_id", "external_id", name="uq_collection_repo_ext"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    community_id: Mapped[Optional[int]] = mapped_column(ForeignKey("communities.id", ondelete="SET NULL"), nullable=True, index=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    handle: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    repository: Mapped["Repository"] = relationship("Repository", back_populates="collections")
    community: Mapped[Optional["Community"]] = relationship("Community", back_populates="collections")
    submissions: Mapped[List["AcademicSubmission"]] = relationship("AcademicSubmission", back_populates="collection")


class AcademicSubmission(Base):
    __tablename__ = "academic_submissions"
    __table_args__ = (
        UniqueConstraint("repository_id", "external_id", name="uq_submission_repo_ext"),
        Index("ix_submission_doi", "doi"),
        Index("ix_submission_handle", "handle"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    community_id: Mapped[Optional[int]] = mapped_column(ForeignKey("communities.id", ondelete="SET NULL"), nullable=True, index=True)
    collection_id: Mapped[Optional[int]] = mapped_column(ForeignKey("collections.id", ondelete="SET NULL"), nullable=True, index=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    persistent_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    doi: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    handle: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    abstract: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    keywords: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=list)
    faculty: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    department: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    academic_discipline: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    discipline_stratum: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    discipline_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    document_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    doc_type_normalized: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    author_pseudonym_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    repo_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    internal_pdf_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    year_verified: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    date_conflict_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provenance_status: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    is_academic_scholarly: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True, index=True)
    non_academic_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    harvest_timestamp_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    submission_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    license_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    license_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    rights_statement: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    rights_compatible_ml: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    raw_metadata: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    normalized_metadata: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_checksum: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    first_discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_modified_remote: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    repository: Mapped["Repository"] = relationship("Repository", back_populates="submissions")
    community: Mapped[Optional["Community"]] = relationship("Community")
    collection: Mapped[Optional["Collection"]] = relationship("Collection", back_populates="submissions")
    submission_authors: Mapped[List["SubmissionAuthor"]] = relationship(
        "SubmissionAuthor", back_populates="submission", cascade="all, delete-orphan"
    )
    files: Mapped[List["DocumentFile"]] = relationship(
        "DocumentFile", back_populates="submission", cascade="all, delete-orphan"
    )
    dates: Mapped[List["DateMetadata"]] = relationship(
        "DateMetadata", back_populates="submission", cascade="all, delete-orphan"
    )


class Author(Base):
    __tablename__ = "authors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    orcid: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    affiliation: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)


class SubmissionAuthor(Base):
    __tablename__ = "submission_authors"
    __table_args__ = (
        UniqueConstraint("submission_id", "author_id", "role", name="uq_sub_author_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="author")  # author, supervisor
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission", back_populates="submission_authors")
    author: Mapped["Author"] = relationship("Author")


class DocumentFile(Base):
    __tablename__ = "document_files"
    __table_args__ = (
        UniqueConstraint("submission_id", "download_url", name="uq_file_sub_url"),
        Index("ix_docfile_sha256", "sha256_checksum"),
        Index("ix_docfile_status", "download_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    download_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    detected_format: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)  # pdf, docx, doc, txt, etc.
    file_size_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    sha256_checksum: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    local_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    is_supplementary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    duplicate_of_file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("document_files.id", ondelete="SET NULL"), nullable=True)
    download_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")  # pending, queued, downloading, completed, failed, skipped_duplicate, skipped_ineligible, cancelled
    downloaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")  # unverified, valid, invalid_html_error, corrupted, unsupported
    page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    word_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    char_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    detected_language: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    extracted_text_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    processed_text_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    view_a_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    view_a_word_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    view_a_sentence_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    pii_redaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pii_redaction_log: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    body_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    near_dup_cluster_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    eligibility_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)  # INCLUDED, EXCLUDED, NEEDS_REVIEW
    exclusion_reason: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    extraction_quality_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    used_ocr: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    near_dup_signature: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    # Document-level thesis stylometric/linguistic features (v4.0) & imported AI detector scores
    stylometric_features: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    feature_schema_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    features_extracted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    feature_extraction_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    detector_scores_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    # Internal open-source neural ensemble AI scanner results (6-model suite + bidirectional explainability)
    internal_ai_score_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True, index=True)
    internal_ai_band: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    internal_ai_scan_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    internal_ai_scanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    local_shap_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    is_ai_reference: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission", back_populates="files")
    download_attempts: Mapped[List["DownloadAttempt"]] = relationship("DownloadAttempt", back_populates="document_file", cascade="all, delete-orphan")


class DateMetadata(Base):
    __tablename__ = "date_metadata"
    __table_args__ = (
        UniqueConstraint("submission_id", "date_role", name="uq_date_sub_role"),
        Index("ix_date_role_year", "date_role", "year"),
        Index("ix_date_normalized", "normalized_iso"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    date_role: Mapped[str] = mapped_column(String(32), nullable=False)  # publication, submission, accession, availability, modification, download
    raw_value: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    normalized_iso: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)  # YYYY, YYYY-MM, or YYYY-MM-DD (never fabricated!)
    year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    month: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    precision: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")  # day, month, year, unknown
    source_field: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    provenance_note: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_ambiguous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission", back_populates="dates")


class HarvestingJob(Base):
    __tablename__ = "harvesting_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False, default="harvest")  # discovery, harvest, incremental_sync, full_rescan, local_processing
    operating_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="excerpt_only")  # excerpt_only, full_download, combined, local_processing
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)  # queued, running, paused, completed, failed, cancelled
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    selected_community_ids: Mapped[List[int]] = mapped_column(JSON, nullable=False, default=list)
    selected_collection_ids: Mapped[List[int]] = mapped_column(JSON, nullable=False, default=list)
    selected_submission_ids: Mapped[List[int]] = mapped_column(JSON, nullable=False, default=list)
    date_filter_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    format_filter_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    extraction_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    collection_targets: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    shortfall_report: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    output_directory: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    rate_limit_rps: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)

    total_discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_eligible: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    downloads_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    downloads_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excerpts_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excerpts_rejected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    words_collected: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    bytes_transferred: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    download_speed_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    eta_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False, default="initialized")
    current_item: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    error_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    checkpoint_data: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    repository: Mapped["Repository"] = relationship("Repository", back_populates="harvesting_jobs")
    download_attempts: Mapped[List["DownloadAttempt"]] = relationship("DownloadAttempt", back_populates="job", cascade="all, delete-orphan")


class DownloadAttempt(Base):
    __tablename__ = "download_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("harvesting_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    document_file_id: Mapped[int] = mapped_column(ForeignKey("document_files.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # started, succeeded, failed, retrying, skipped, cancelled
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bytes_downloaded: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resumed_from_byte: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped["HarvestingJob"] = relationship("HarvestingJob", back_populates="download_attempts")
    document_file: Mapped["DocumentFile"] = relationship("DocumentFile", back_populates="download_attempts")


class ResearchDataset(Base):
    __tablename__ = "research_datasets"
    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_dataset_name_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0.0")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")  # draft, building, ready, failed
    filter_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    text_processing_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    split_config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    cutoff_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    software_version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0.0")
    total_documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_paragraphs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_excerpts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_words: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    export_dir: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    manifest_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    methodology_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    error_report_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    labels: Mapped[List["DatasetLabel"]] = relationship("DatasetLabel", back_populates="dataset", cascade="all, delete-orphan")
    memberships: Mapped[List["DatasetMembership"]] = relationship("DatasetMembership", back_populates="dataset", cascade="all, delete-orphan")
    processing_jobs: Mapped[List["ProcessingJob"]] = relationship("ProcessingJob", back_populates="dataset", cascade="all, delete-orphan")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("research_datasets.id", ondelete="CASCADE"), nullable=True, index=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False, default="build_dataset")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_report: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset: Mapped[Optional["ResearchDataset"]] = relationship("ResearchDataset", back_populates="processing_jobs")


class DatasetLabel(Base):
    __tablename__ = "dataset_labels"
    __table_args__ = (
        UniqueConstraint("dataset_id", "document_file_id", name="uq_dataset_label_doc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("research_datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    document_file_id: Mapped[int] = mapped_column(ForeignKey("document_files.id", ondelete="CASCADE"), nullable=False, index=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False, default="unlabelled")  # candidate_human, verified_human, uncertain, excluded, unlabelled
    provenance_source: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unreviewed")  # unreviewed, approved, rejected, overridden
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset: Mapped["ResearchDataset"] = relationship("ResearchDataset", back_populates="labels")
    document_file: Mapped["DocumentFile"] = relationship("DocumentFile")
    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission")


class DatasetMembership(Base):
    __tablename__ = "dataset_membership"
    __table_args__ = (
        UniqueConstraint("dataset_id", "document_file_id", "unit_level", name="uq_dataset_member_doc_level"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("research_datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    document_file_id: Mapped[int] = mapped_column(ForeignKey("document_files.id", ondelete="CASCADE"), nullable=False, index=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    split: Mapped[str] = mapped_column(String(32), nullable=False)  # train, validation, test
    group_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    unit_level: Mapped[str] = mapped_column(String(32), nullable=False, default="document")  # document, paragraph
    unit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    duplicate_cluster_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    included: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    exclusion_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    dataset: Mapped["ResearchDataset"] = relationship("ResearchDataset", back_populates="memberships")
    document_file: Mapped["DocumentFile"] = relationship("DocumentFile")
    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    details: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class ApplicationSetting(Base):
    __tablename__ = "application_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    value: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    description: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    updated_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class DocumentSection(Base):
    __tablename__ = "document_sections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_file_id: Mapped[int] = mapped_column(ForeignKey("document_files.id", ondelete="CASCADE"), nullable=False, index=True)
    section_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    section_category: Mapped[str] = mapped_column(String(64), nullable=False)  # front_matter, eligible_body, back_matter
    chapter_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    heading_text: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    start_page: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    end_page: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    start_char: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    end_char: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    is_eligible_body: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    exclusion_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    detection_signals: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    document_file: Mapped["DocumentFile"] = relationship("DocumentFile")


class ExtractedExcerpt(Base):
    __tablename__ = "extracted_excerpts"
    __table_args__ = (
        Index("ix_excerpt_sha256", "text_sha256"),
        Index("ix_excerpt_simhash", "simhash64"),
        Index("ix_excerpt_dup_group", "duplicate_group_id"),
        Index("ix_excerpt_target_wc", "target_word_count"),
        Index("ix_excerpt_val_status", "validation_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sample_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    document_file_id: Mapped[int] = mapped_column(ForeignKey("document_files.id", ondelete="CASCADE"), nullable=False, index=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[Optional[int]] = mapped_column(ForeignKey("repositories.id", ondelete="SET NULL"), nullable=True, index=True)
    harvesting_job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("harvesting_jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    dataset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("research_datasets.id", ondelete="SET NULL"), nullable=True, index=True)

    section_name: Mapped[str] = mapped_column(String(128), nullable=False, default="body_chapter", index=True)
    chapter_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    start_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    end_page: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    start_word_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    end_word_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    target_word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_word_count: Mapped[int] = mapped_column(Integer, nullable=False)

    excerpt_text: Mapped[str] = mapped_column(Text, nullable=False)
    original_excerpt_text: Mapped[str] = mapped_column(Text, nullable=False)
    anonymized_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    language: Mapped[str] = mapped_column(String(32), nullable=False, default="en")
    language_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    extraction_strategy: Mapped[str] = mapped_column(String(64), nullable=False, default="middle_body")  # middle_body, random, section_specific, stratified
    extraction_method: Mapped[str] = mapped_column(String(64), nullable=False, default="exact_word_count")  # exact_word_count, sentence_preserving
    extraction_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    is_nested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_passage_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    overlap_group_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    text_file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    date_flag: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    quality_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="accepted")  # accepted, rejected, needs_review
    rejection_reasons: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=list)
    contamination_flags: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=list)
    quality_metrics: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    ocr_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ocr_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    text_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    simhash64: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    minhash_signature: Mapped[List[int]] = mapped_column(JSON, nullable=False, default=list)
    duplicate_group_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    pii_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pii_types: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=list)

    authorship_label: Mapped[str] = mapped_column(String(64), nullable=False, default="candidate_human")  # candidate_human, verified_human, uncertain, excluded, unlabelled
    label_provenance: Mapped[str] = mapped_column(String(255), nullable=False, default="historical_date_rule")
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unreviewed")  # unreviewed, approved, rejected, edited
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    dataset_split: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)  # train, validation, test
    dataset_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    linguistic_features: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    extraction_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    document_file: Mapped["DocumentFile"] = relationship("DocumentFile")
    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission")
    repository: Mapped[Optional["Repository"]] = relationship("Repository")
    revisions: Mapped[List["ExcerptRevision"]] = relationship(
        "ExcerptRevision", back_populates="excerpt", cascade="all, delete-orphan"
    )
    detector_results: Mapped[List["DetectorResult"]] = relationship(
        "DetectorResult", back_populates="excerpt", cascade="all, delete-orphan"
    )


class DetectorResult(Base):
    """Stores externally supplied AI text detector evaluations linked to extracted excerpts via sample_id.
    Never populated with fabricated/artificial scores."""

    __tablename__ = "detector_results"
    __table_args__ = (
        Index("ix_detector_results_sample_detector", "sample_id", "detector_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    excerpt_id: Mapped[int] = mapped_column(ForeignKey("extracted_excerpts.id", ondelete="CASCADE"), nullable=False, index=True)
    sample_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    detector_name: Mapped[str] = mapped_column(String(128), nullable=False)
    detector_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ai_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    predicted_label: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    classification_threshold: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    detection_date: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    detection_status: Mapped[str] = mapped_column(String(64), nullable=False, default="completed")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    imported_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    excerpt: Mapped["ExtractedExcerpt"] = relationship("ExtractedExcerpt", back_populates="detector_results")


class ExcerptRevision(Base):
    __tablename__ = "excerpt_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    excerpt_id: Mapped[int] = mapped_column(ForeignKey("extracted_excerpts.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)  # approve, reject, edit, re_extract, label_change
    previous_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    new_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    previous_status: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    new_status: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    excerpt: Mapped["ExtractedExcerpt"] = relationship("ExtractedExcerpt", back_populates="revisions")


class AuthorPseudonymKey(Base):
    """DPA 2019 restricted linkage table mapping pseudonymized author_id (AUTH_<12-hex>)
    to raw harvested author names. Stored strictly inside the database, NEVER exported in research bundles."""

    __tablename__ = "author_pseudonym_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    author_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    normalized_name: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    raw_author_name: Mapped[str] = mapped_column(String(512), nullable=False)
    salt_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class HarvestCampaign(Base):
    """Targeted MSc Thesis Harvest Campaign with stratified Discipline x Degree Level quotas,
    institution caps, strict pre-cutoff date window, and live screening funnel tracking."""

    __tablename__ = "harvest_campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft", index=True)  # draft, queued, running, paused, completed, failed, cancelled
    min_year: Mapped[int] = mapped_column(Integer, nullable=False, default=2014)
    max_year: Mapped[int] = mapped_column(Integer, nullable=False, default=2020)
    target_total_docs: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    max_institution_share: Mapped[float] = mapped_column(Float, nullable=False, default=0.40)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    min_body_words: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    min_extraction_quality: Mapped[float] = mapped_column(Float, nullable=False, default=0.75)
    repository_ids: Mapped[List[int]] = mapped_column(JSON, nullable=False, default=list)
    discipline_quotas: Mapped[Dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    doc_type_quotas: Mapped[Dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    institution_caps: Mapped[Dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    progress_snapshot: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    screening_funnel: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    export_bundle_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    quotas: Mapped[List["HarvestQuota"]] = relationship(
        "HarvestQuota", back_populates="campaign", cascade="all, delete-orphan"
    )
    provenance_audits: Mapped[List["ProvenanceAudit"]] = relationship(
        "ProvenanceAudit", back_populates="campaign", cascade="all, delete-orphan"
    )


class HarvestQuota(Base):
    """Per-cell stratified quota tracking (discipline, doc_type, institution, or discipline::doc_type cell)."""

    __tablename__ = "harvest_quotas"
    __table_args__ = (
        UniqueConstraint("campaign_id", "dimension", "bucket_key", name="uq_campaign_dim_bucket"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("harvest_campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    dimension: Mapped[str] = mapped_column(String(64), nullable=False)  # discipline, doc_type, institution, cell
    bucket_key: Mapped[str] = mapped_column(String(255), nullable=False)
    target_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    campaign: Mapped["HarvestCampaign"] = relationship("HarvestCampaign", back_populates="quotas")


class ProvenanceAudit(Base):
    """Dual-date provenance cross-check and manual adjudication record (Chapter 3 Section 3.7)."""

    __tablename__ = "provenance_audits"
    __table_args__ = (
        Index("ix_prov_audit_sub_status", "submission_id", "provenance_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("harvest_campaigns.id", ondelete="SET NULL"), nullable=True, index=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("document_files.id", ondelete="CASCADE"), nullable=True, index=True)
    repo_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    internal_pdf_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    year_verified: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    date_conflict_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provenance_status: Mapped[str] = mapped_column(String(64), nullable=False, default="PENDING", index=True)
    title_page_evidence: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    adjudicated_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    adjudication_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    adjudicated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    campaign: Mapped[Optional["HarvestCampaign"]] = relationship("HarvestCampaign", back_populates="provenance_audits")
    submission: Mapped["AcademicSubmission"] = relationship("AcademicSubmission")
    document_file: Mapped[Optional["DocumentFile"]] = relationship("DocumentFile")


class ThesisAnalyticsRun(Base):
    """Persisted Chapter 4 & Chapter 5 MSc Thesis Empirical Analytics Run
    (Objective 1: Multi-Detector FPR / Wilson CI / Cochran Q / McNemar-Holm;
     Objective 2: Mann-Whitney / Cliff's delta / Welch / Hedges' g / BH-FDR / VIF / Adjusted Logistic & Penalized Regression;
     Objective 3: Grouped CV ML / Out-of-fold TreeSHAP & LinearSHAP / Controlled Feature Ablation & Clustered Bootstrap)."""

    __tablename__ = "thesis_analytics_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Chapter 4 & 5 Empirical Run")
    target_detector: Mapped[str] = mapped_column(String(64), nullable=False, default="internal_ensemble")
    fp_threshold_pct: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)
    approach: Mapped[str] = mapped_column(String(32), nullable=False, default="approach_b")  # approach_b (FP error prediction), approach_a (human vs AI)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed", index=True)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    sample_size_n: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fp_events_k: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scope_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    objective1_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    objective2_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    objective3_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    summary_markdown: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bundle_zip_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
