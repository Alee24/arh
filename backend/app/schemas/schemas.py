from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: Optional[datetime] = None


class SetupAdminRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_PATTERN)
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_PATTERN)
    password: str
    remember_me: bool = True


class CreateUserRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_PATTERN)
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    role: str = Field(default="researcher", pattern="^(admin|researcher|viewer)$")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: Optional[int] = None
    user: UserOut


class DateFilterConfig(BaseModel):
    date_field: str = Field(default="publication")
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    years: List[int] = Field(default_factory=list)
    published_before: Optional[str] = None
    uploaded_before: Optional[str] = None
    exclude_missing_or_ambiguous: bool = False


class ProbeRepositoryRequest(BaseModel):
    url: str = Field(min_length=4, max_length=2048)
    respect_robots_txt: bool = True
    include_hierarchy: bool = True


class CreateRepositoryRequest(BaseModel):
    entry_url: str = Field(min_length=4, max_length=2048)
    name: Optional[str] = None
    institution_name: Optional[str] = None
    platform_type: Optional[str] = None
    discovery_strategy: Optional[str] = None
    api_base_url: Optional[str] = None
    oai_pmh_url: Optional[str] = None
    robots_policy: Optional[str] = None
    base_url: Optional[str] = None
    scope_type: Optional[str] = None
    concurrency_limit: int = Field(default=8, ge=1, le=32)
    rate_limit_rps: float = Field(default=6.0, gt=0.05, le=50.0)
    output_directory: Optional[str] = None
    allowed_formats: List[str] = Field(default_factory=lambda: ["pdf"])
    include_supplementary: bool = False
    respect_robots_txt: bool = True
    sync_schedule_cron: Optional[str] = None
    run_initial_discovery: bool = True
    discovered_hierarchy: Optional[Dict[str, Any]] = None


class UpdateRepositoryRequest(BaseModel):
    name: Optional[str] = None
    concurrency_limit: Optional[int] = Field(default=None, ge=1, le=32)
    rate_limit_rps: Optional[float] = Field(default=None, gt=0.05, le=50.0)
    output_directory: Optional[str] = None
    allowed_formats: Optional[List[str]] = None
    include_supplementary: Optional[bool] = None
    respect_robots_txt: Optional[bool] = None
    sync_schedule_cron: Optional[str] = None
    status: Optional[str] = None


class PreviewEligibleRequest(BaseModel):
    selected_community_ids: List[int] = Field(default_factory=list)
    selected_collection_ids: List[int] = Field(default_factory=list)
    selected_submission_ids: List[int] = Field(default_factory=list)
    date_filter: DateFilterConfig = Field(default_factory=DateFilterConfig)
    allowed_formats: List[str] = Field(default_factory=lambda: ["pdf"])
    include_supplementary: bool = False
    exclude_incompatible_licenses: bool = False


class CollectionTargetsSchema(BaseModel):
    target_documents: Optional[int] = Field(default=None, ge=1, le=500000)
    target_excerpts: Optional[int] = Field(default=None, ge=1, le=2000000)
    target_words: Optional[int] = Field(default=None, ge=100, le=500000000)
    target_universities: Optional[int] = Field(default=None, ge=1, le=1000)
    target_excerpts_per_university: Optional[int] = Field(default=None, ge=1, le=500000)
    target_excerpts_per_discipline: Optional[int] = Field(default=None, ge=1, le=500000)
    target_excerpts_per_length: Dict[int, int] = Field(default_factory=dict)


class BatchRepositoriesRequest(BaseModel):
    urls: List[str] = Field(min_length=1, max_length=100)
    output_directory: Optional[str] = None
    concurrency_limit: int = Field(default=8, ge=1, le=32)
    rate_limit_rps: float = Field(default=6.0, gt=0.05, le=50.0)
    respect_robots_txt: bool = True
    allowed_formats: List[str] = Field(default_factory=lambda: ["pdf", "docx"])
    auto_harvest: bool = True
    operating_mode: str = Field(default="excerpt_only", pattern="^(excerpt_only|full_download|combined)$")
    date_filter_config: DateFilterConfig = Field(default_factory=DateFilterConfig)
    extraction_config: Dict[str, Any] = Field(default_factory=dict)
    collection_targets: CollectionTargetsSchema = Field(default_factory=CollectionTargetsSchema)
    max_items: Optional[int] = Field(default=None, ge=1, le=500000)


class ExtractionConfigSchema(BaseModel):
    word_lengths: List[int] = Field(default_factory=lambda: [100, 250, 500, 1000])
    excerpts_per_document: int = Field(default=1, ge=1, le=20)
    extraction_strategy: str = Field(
        default="middle_body",
        pattern="^(middle_body|random|section_specific|stratified)$",
    )
    extraction_method: str = Field(
        default="exact_word_count",
        pattern="^(exact_word_count|sentence_preserving)$",
    )
    sentence_tolerance_pct: float = Field(default=15.0, ge=0.0, le=50.0)
    middle_start_pct: float = Field(default=30.0, ge=0.0, le=90.0)
    middle_end_pct: float = Field(default=70.0, ge=10.0, le=100.0)
    eligible_sections: List[str] = Field(default_factory=list)
    excluded_sections: List[str] = Field(default_factory=list)
    include_abstract: bool = False
    nested_mode: bool = False
    allow_overlap: bool = False
    random_seed: int = Field(default=42, ge=0)
    enable_ocr: bool = False
    min_quality_score: float = Field(default=0.55, ge=0.0, le=1.0)
    required_language: Optional[str] = None
    simhash_max_distance: int = Field(default=5, ge=0, le=20)
    minhash_jaccard_threshold: float = Field(default=0.78, ge=0.1, le=1.0)
    cutoff_date: Optional[str] = "2021-01-01"
    retain_original_documents: bool = False
    target_excerpts: Optional[int] = Field(default=None, ge=1, le=500000)
    filename_style: str = Field(default="doc_id", pattern="^(doc_id|with_title)$")
    document_types: List[str] = Field(default_factory=list)
    exclusion_rules: Dict[str, Any] = Field(default_factory=dict)


class CreateHarvestJobRequest(BaseModel):
    repository_id: int
    job_type: str = Field(default="harvest", pattern="^(discovery|harvest|incremental_sync|full_rescan|local_processing)$")
    operating_mode: str = Field(
        default="excerpt_only",
        pattern="^(excerpt_only|full_download|combined|local_processing)$",
    )
    selected_community_ids: List[int] = Field(default_factory=list)
    selected_collection_ids: List[int] = Field(default_factory=list)
    selected_submission_ids: List[int] = Field(default_factory=list)
    date_filter_config: DateFilterConfig = Field(default_factory=DateFilterConfig)
    allowed_formats: List[str] = Field(default_factory=lambda: ["pdf", "docx"])
    include_supplementary: bool = False
    exclude_incompatible_licenses: bool = False
    output_directory: Optional[str] = None
    concurrency: Optional[int] = Field(default=None, ge=1, le=32)
    rate_limit_rps: Optional[float] = Field(default=None, gt=0.05, le=50.0)
    max_items: Optional[int] = Field(default=None, ge=1, le=500000)
    extraction_config: ExtractionConfigSchema = Field(default_factory=ExtractionConfigSchema)
    collection_targets: CollectionTargetsSchema = Field(default_factory=CollectionTargetsSchema)


class EstimateExtractionRequest(BaseModel):
    target_documents: int = Field(default=500, ge=1, le=500000)
    word_lengths: List[int] = Field(default_factory=lambda: [100, 250, 500, 1000])
    excerpts_per_document: int = Field(default=1, ge=1, le=20)
    estimated_yield_rate: float = Field(default=0.85, gt=0.0, le=1.0)


class ReviewExcerptRequest(BaseModel):
    verification_status: str = Field(pattern="^(unreviewed|approved|rejected|edited)$")
    authorship_label: Optional[str] = Field(
        default=None,
        pattern="^(candidate_human|verified_human|uncertain|excluded|unlabelled)$",
    )
    excerpt_text: Optional[str] = None
    review_notes: Optional[str] = None


class ReExtractExcerptRequest(BaseModel):
    target_word_count: int = Field(default=250, ge=20, le=10000)
    extraction_strategy: str = Field(default="middle_body", pattern="^(middle_body|random|section_specific|stratified)$")
    extraction_method: str = Field(default="exact_word_count", pattern="^(exact_word_count|sentence_preserving)$")
    random_seed: int = Field(default=42, ge=0)
    eligible_sections: List[str] = Field(default_factory=list)


class LocalDirectoryProcessRequest(BaseModel):
    directory_path: str = Field(min_length=1, max_length=1024)
    institution_name: str = Field(default="Local Research Corpus", max_length=255)
    academic_discipline: Optional[str] = None
    publication_date: Optional[str] = None
    extraction_config: ExtractionConfigSchema = Field(default_factory=ExtractionConfigSchema)


class ExtractFromDocumentsRequest(BaseModel):
    document_ids: Optional[List[int]] = None
    repository_id: Optional[int] = None
    extraction_config: ExtractionConfigSchema = Field(default_factory=ExtractionConfigSchema)


class ExportExcerptsRequest(BaseModel):
    format: str = Field(
        default="zip",
        pattern="^(csv|jsonl|parquet|zip|features_csv|document_summary_csv|research_csv|detector_csv|txt_zip|research_bundle_zip)$",
    )
    dataset_name: str = Field(default="academic_corpus", max_length=128)
    dataset_version: str = Field(default="1.0.0", max_length=64)
    excerpt_ids: Optional[List[int]] = None
    repository_id: Optional[int] = None
    repository_ids: Optional[List[int]] = None
    auto_extract_missing: bool = False
    word_lengths: List[int] = Field(default_factory=lambda: [100, 250, 500, 1000])
    harvesting_job_id: Optional[int] = None
    dataset_id: Optional[int] = None
    target_word_count: Optional[int] = None
    section_name: Optional[str] = None
    validation_status: Optional[str] = "accepted"
    verification_status: Optional[str] = None
    anonymize: bool = False
    anonymize_filenames: bool = False
    filename_style: str = Field(default="doc_id", pattern="^(doc_id|with_title)$")
    txt_group_by: str = Field(default="word_count", pattern="^(default|word_count|university|publication_year|year)$")
    historical_cutoff_date: Optional[str] = "2021-01-01"
    include_linguistic_features: bool = True
    retain_original_documents: bool = False
    group_by_export: Optional[str] = None
    train_ratio: float = Field(default=0.70, gt=0.0, lt=1.0)
    val_ratio: float = Field(default=0.15, ge=0.0, lt=1.0)
    test_ratio: float = Field(default=0.15, ge=0.0, lt=1.0)
    split_group_by: str = Field(default="document", pattern="^(document|author|institution)$")
    holdout_institutions: List[str] = Field(default_factory=list)
    random_seed: int = Field(default=42, ge=0)


class BulkExportRequest(BaseModel):
    format: str = Field(default="csv", pattern="^(csv|json|jsonl)$")
    document_ids: Optional[List[int]] = None
    repository_id: Optional[int] = None


class BulkDownloadFilesRequest(BaseModel):
    document_ids: Optional[List[int]] = None
    download_all_matching: bool = False
    repository_id: Optional[int] = None
    repository_ids: Optional[List[int]] = None
    institution_id: Optional[int] = None
    detected_format: Optional[str] = None
    year: Optional[int] = None
    search: Optional[str] = None
    ml_compatible_only: bool = False
    preserve_folders: bool = True


class CreateDatasetRequest(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    version: str = Field(default="1.0.0", max_length=64)
    description: Optional[str] = None
    cutoff_date: Optional[str] = "2021-01-01"
    random_seed: int = Field(default=42, ge=0)
    filter_config: Dict[str, Any] = Field(default_factory=dict)
    text_processing_config: Dict[str, Any] = Field(
        default_factory=lambda: {
            "word_lengths": [100, 250, 500, 1000],
            "excerpts_per_document": 1,
            "extraction_strategy": "middle_body",
            "extraction_method": "exact_word_count",
            "sentence_tolerance_pct": 15.0,
            "nested_mode": False,
            "enable_ocr": False,
            "remove_references": True,
            "remove_appendices": True,
            "remove_repetitive_headers": True,
            "min_quality_score": 0.55,
            "min_word_count": 20,
            "paragraph_min_words": 25,
            "deduplication": "near",
            "drop_duplicates": True,
            "export_paragraphs": True,
            "include_linguistic_features": True,
            "anonymize": False,
            "retain_original_documents": False,
            "group_by_export": None,
        }
    )
    split_config: Dict[str, Any] = Field(
        default_factory=lambda: {
            "group_by": "document",
            "train_ratio": 0.70,
            "val_ratio": 0.15,
            "test_ratio": 0.15,
            "holdout_institutions": [],
        }
    )
    auto_build: bool = True


class ReviewLabelRequest(BaseModel):
    label: str = Field(pattern="^(candidate_human|verified_human|uncertain|excluded|unlabelled)$")
    review_status: str = Field(pattern="^(approved|rejected|overridden|unreviewed)$")
    review_notes: Optional[str] = None


class UpdateSettingsRequest(BaseModel):
    settings: Dict[str, Dict[str, Any]]
