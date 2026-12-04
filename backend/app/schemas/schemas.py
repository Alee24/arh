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


class CreateUserRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_PATTERN)
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    role: str = Field(default="researcher", pattern="^(admin|researcher|viewer)$")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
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
    concurrency_limit: int = Field(default=2, ge=1, le=16)
    rate_limit_rps: float = Field(default=0.5, gt=0.05, le=20.0)
    output_directory: Optional[str] = None
    allowed_formats: List[str] = Field(default_factory=lambda: ["pdf"])
    include_supplementary: bool = False
    respect_robots_txt: bool = True
    sync_schedule_cron: Optional[str] = None
    run_initial_discovery: bool = True
    discovered_hierarchy: Optional[Dict[str, Any]] = None


class UpdateRepositoryRequest(BaseModel):
    name: Optional[str] = None
    concurrency_limit: Optional[int] = Field(default=None, ge=1, le=16)
    rate_limit_rps: Optional[float] = Field(default=None, gt=0.05, le=20.0)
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


class CreateHarvestJobRequest(BaseModel):
    repository_id: int
    job_type: str = Field(default="harvest", pattern="^(discovery|harvest|incremental_sync|full_rescan)$")
    selected_community_ids: List[int] = Field(default_factory=list)
    selected_collection_ids: List[int] = Field(default_factory=list)
    selected_submission_ids: List[int] = Field(default_factory=list)
    date_filter_config: DateFilterConfig = Field(default_factory=DateFilterConfig)
    allowed_formats: List[str] = Field(default_factory=lambda: ["pdf"])
    include_supplementary: bool = False
    exclude_incompatible_licenses: bool = False
    output_directory: Optional[str] = None
    concurrency: Optional[int] = Field(default=None, ge=1, le=16)
    rate_limit_rps: Optional[float] = Field(default=None, gt=0.05, le=20.0)
    max_items: Optional[int] = Field(default=None, ge=1, le=100000)


class BulkExportRequest(BaseModel):
    format: str = Field(default="csv", pattern="^(csv|json|jsonl)$")
    document_ids: Optional[List[int]] = None
    repository_id: Optional[int] = None


class BulkDownloadFilesRequest(BaseModel):
    document_ids: Optional[List[int]] = None
    download_all_matching: bool = False
    repository_id: Optional[int] = None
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
            "enable_ocr": False,
            "remove_references": True,
            "remove_appendices": True,
            "remove_repetitive_headers": True,
            "min_quality_score": 0.15,
            "min_word_count": 20,
            "paragraph_min_words": 25,
            "deduplication": "near",
            "drop_duplicates": True,
            "export_paragraphs": True,
        }
    )
    split_config: Dict[str, Any] = Field(
        default_factory=lambda: {
            "group_by": "document",
            "train_ratio": 0.8,
            "val_ratio": 0.1,
            "test_ratio": 0.1,
        }
    )
    auto_build: bool = True


class ReviewLabelRequest(BaseModel):
    label: str = Field(pattern="^(candidate_human|verified_human|uncertain|excluded|unlabelled)$")
    review_status: str = Field(pattern="^(approved|rejected|overridden|unreviewed)$")
    review_notes: Optional[str] = None


class UpdateSettingsRequest(BaseModel):
    settings: Dict[str, Dict[str, Any]]
