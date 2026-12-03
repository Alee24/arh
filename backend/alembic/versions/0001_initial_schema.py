"""Initial normalized ARH schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-01 20:15:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="researcher"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "institutions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("short_name", sa.String(length=100), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=True),
        sa.Column("website_url", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_institutions_name", "institutions", ["name"], unique=True)

    op.create_table(
        "repositories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("base_url", sa.String(length=1024), nullable=False),
        sa.Column("entry_url", sa.String(length=1024), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False, server_default="repository"),
        sa.Column("platform_type", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("discovery_strategy", sa.String(length=64), nullable=False, server_default="rest_api"),
        sa.Column("oai_pmh_url", sa.String(length=1024), nullable=True),
        sa.Column("api_base_url", sa.String(length=1024), nullable=True),
        sa.Column("robots_policy", sa.Text(), nullable=True),
        sa.Column("concurrency_limit", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("rate_limit_rps", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("output_directory", sa.String(length=512), nullable=True),
        sa.Column("allowed_formats", sa.JSON(), nullable=False),
        sa.Column("include_supplementary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("respect_robots_txt", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_discovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_checkpoint", sa.JSON(), nullable=True),
        sa.Column("sync_schedule_cron", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("extra_config", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("entry_url"),
    )
    op.create_index("ix_repositories_institution_id", "repositories", ["institution_id"])
    op.create_index("ix_repositories_entry_url", "repositories", ["entry_url"], unique=True)

    op.create_table(
        "communities",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("parent_community_id", sa.Integer(), nullable=True),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("handle", sa.String(length=255), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("path_slug", sa.String(length=255), nullable=True),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["parent_community_id"], ["communities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repository_id", "external_id", name="uq_community_repo_ext"),
    )
    op.create_index("ix_communities_repository_id", "communities", ["repository_id"])
    op.create_index("ix_communities_parent_community_id", "communities", ["parent_community_id"])

    op.create_table(
        "collections",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("community_id", sa.Integer(), nullable=True),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("handle", sa.String(length=255), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["community_id"], ["communities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repository_id", "external_id", name="uq_collection_repo_ext"),
    )
    op.create_index("ix_collections_repository_id", "collections", ["repository_id"])
    op.create_index("ix_collections_community_id", "collections", ["community_id"])

    op.create_table(
        "academic_submissions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("community_id", sa.Integer(), nullable=True),
        sa.Column("collection_id", sa.Integer(), nullable=True),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("persistent_id", sa.String(length=512), nullable=True),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("handle", sa.String(length=255), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("department", sa.String(length=512), nullable=True),
        sa.Column("document_type", sa.String(length=128), nullable=True),
        sa.Column("language", sa.String(length=64), nullable=True),
        sa.Column("submission_url", sa.String(length=1024), nullable=False),
        sa.Column("license_name", sa.String(length=255), nullable=True),
        sa.Column("license_url", sa.String(length=1024), nullable=True),
        sa.Column("rights_statement", sa.Text(), nullable=True),
        sa.Column("rights_compatible_ml", sa.Boolean(), nullable=True),
        sa.Column("raw_metadata", sa.JSON(), nullable=False),
        sa.Column("normalized_metadata", sa.JSON(), nullable=False),
        sa.Column("metadata_checksum", sa.String(length=64), nullable=True),
        sa.Column("first_discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_modified_remote", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["community_id"], ["communities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repository_id", "external_id", name="uq_submission_repo_ext"),
    )
    op.create_index("ix_academic_submissions_repository_id", "academic_submissions", ["repository_id"])
    op.create_index("ix_academic_submissions_community_id", "academic_submissions", ["community_id"])
    op.create_index("ix_academic_submissions_collection_id", "academic_submissions", ["collection_id"])
    op.create_index("ix_submission_doi", "academic_submissions", ["doi"])
    op.create_index("ix_submission_handle", "academic_submissions", ["handle"])

    op.create_table(
        "authors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("full_name", sa.String(length=512), nullable=False),
        sa.Column("normalized_name", sa.String(length=512), nullable=False),
        sa.Column("orcid", sa.String(length=64), nullable=True),
        sa.Column("affiliation", sa.String(length=512), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("normalized_name"),
    )
    op.create_index("ix_authors_normalized_name", "authors", ["normalized_name"], unique=True)
    op.create_index("ix_authors_orcid", "authors", ["orcid"])

    op.create_table(
        "submission_authors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="author"),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["author_id"], ["authors.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submission_id"], ["academic_submissions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("submission_id", "author_id", "role", name="uq_sub_author_role"),
    )
    op.create_index("ix_submission_authors_submission_id", "submission_authors", ["submission_id"])
    op.create_index("ix_submission_authors_author_id", "submission_authors", ["author_id"])

    op.create_table(
        "document_files",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=True),
        sa.Column("original_filename", sa.String(length=512), nullable=False),
        sa.Column("download_url", sa.String(length=1024), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=True),
        sa.Column("detected_format", sa.String(length=32), nullable=True),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=True),
        sa.Column("local_path", sa.String(length=1024), nullable=True),
        sa.Column("is_supplementary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_duplicate", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("duplicate_of_file_id", sa.Integer(), nullable=True),
        sa.Column("download_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("downloaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("validation_status", sa.String(length=32), nullable=False, server_default="unverified"),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("word_count", sa.Integer(), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=True),
        sa.Column("detected_language", sa.String(length=32), nullable=True),
        sa.Column("extracted_text_path", sa.String(length=1024), nullable=True),
        sa.Column("processed_text_path", sa.String(length=1024), nullable=True),
        sa.Column("extraction_quality_score", sa.Float(), nullable=True),
        sa.Column("used_ocr", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("near_dup_signature", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["duplicate_of_file_id"], ["document_files.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submission_id"], ["academic_submissions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("submission_id", "download_url", name="uq_file_sub_url"),
    )
    op.create_index("ix_document_files_submission_id", "document_files", ["submission_id"])
    op.create_index("ix_document_files_repository_id", "document_files", ["repository_id"])
    op.create_index("ix_docfile_sha256", "document_files", ["sha256_checksum"])
    op.create_index("ix_docfile_status", "document_files", ["download_status"])
    op.create_index("ix_document_files_near_dup_signature", "document_files", ["near_dup_signature"])

    op.create_table(
        "date_metadata",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("date_role", sa.String(length=32), nullable=False),
        sa.Column("raw_value", sa.String(length=255), nullable=True),
        sa.Column("normalized_iso", sa.String(length=32), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("month", sa.Integer(), nullable=True),
        sa.Column("day", sa.Integer(), nullable=True),
        sa.Column("precision", sa.String(length=16), nullable=False, server_default="unknown"),
        sa.Column("source_field", sa.String(length=128), nullable=True),
        sa.Column("provenance_note", sa.String(length=512), nullable=True),
        sa.Column("is_ambiguous", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["submission_id"], ["academic_submissions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("submission_id", "date_role", name="uq_date_sub_role"),
    )
    op.create_index("ix_date_metadata_submission_id", "date_metadata", ["submission_id"])
    op.create_index("ix_date_role_year", "date_metadata", ["date_role", "year"])
    op.create_index("ix_date_normalized", "date_metadata", ["normalized_iso"])

    op.create_table(
        "harvesting_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("job_type", sa.String(length=32), nullable=False, server_default="harvest"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("selected_community_ids", sa.JSON(), nullable=False),
        sa.Column("selected_collection_ids", sa.JSON(), nullable=False),
        sa.Column("selected_submission_ids", sa.JSON(), nullable=False),
        sa.Column("date_filter_config", sa.JSON(), nullable=False),
        sa.Column("format_filter_config", sa.JSON(), nullable=False),
        sa.Column("output_directory", sa.String(length=512), nullable=True),
        sa.Column("concurrency", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("rate_limit_rps", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("total_discovered", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_eligible", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("downloads_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("downloads_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicates_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bytes_transferred", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("download_speed_bps", sa.Float(), nullable=False, server_default="0"),
        sa.Column("eta_seconds", sa.Integer(), nullable=True),
        sa.Column("current_stage", sa.String(length=64), nullable=False, server_default="initialized"),
        sa.Column("current_item", sa.String(length=512), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("checkpoint_data", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_harvesting_jobs_repository_id", "harvesting_jobs", ["repository_id"])
    op.create_index("ix_harvesting_jobs_status", "harvesting_jobs", ["status"])

    op.create_table(
        "download_attempts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("document_file_id", sa.Integer(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("bytes_downloaded", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_type", sa.String(length=128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("resumed_from_byte", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["document_file_id"], ["document_files.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["harvesting_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_download_attempts_job_id", "download_attempts", ["job_id"])
    op.create_index("ix_download_attempts_document_file_id", "download_attempts", ["document_file_id"])

    op.create_table(
        "research_datasets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False, server_default="1.0.0"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("filter_config", sa.JSON(), nullable=False),
        sa.Column("text_processing_config", sa.JSON(), nullable=False),
        sa.Column("split_config", sa.JSON(), nullable=False),
        sa.Column("cutoff_date", sa.String(length=32), nullable=True),
        sa.Column("random_seed", sa.Integer(), nullable=False, server_default="42"),
        sa.Column("software_version", sa.String(length=64), nullable=False, server_default="1.0.0"),
        sa.Column("total_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_paragraphs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("export_dir", sa.String(length=1024), nullable=True),
        sa.Column("manifest_path", sa.String(length=1024), nullable=True),
        sa.Column("methodology_path", sa.String(length=1024), nullable=True),
        sa.Column("error_report_path", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", "version", name="uq_dataset_name_version"),
    )
    op.create_index("ix_research_datasets_name", "research_datasets", ["name"])

    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("job_type", sa.String(length=32), nullable=False, server_default="build_dataset"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("total_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("error_report", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["dataset_id"], ["research_datasets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_processing_jobs_dataset_id", "processing_jobs", ["dataset_id"])
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"])

    op.create_table(
        "dataset_labels",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("document_file_id", sa.Integer(), nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False, server_default="unlabelled"),
        sa.Column("provenance_source", sa.String(length=128), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False, server_default="unreviewed"),
        sa.Column("reviewed_by_user_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["research_datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_file_id"], ["document_files.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["submission_id"], ["academic_submissions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "document_file_id", name="uq_dataset_label_doc"),
    )
    op.create_index("ix_dataset_labels_dataset_id", "dataset_labels", ["dataset_id"])
    op.create_index("ix_dataset_labels_document_file_id", "dataset_labels", ["document_file_id"])
    op.create_index("ix_dataset_labels_submission_id", "dataset_labels", ["submission_id"])

    op.create_table(
        "dataset_membership",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("document_file_id", sa.Integer(), nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("split", sa.String(length=32), nullable=False),
        sa.Column("group_key", sa.String(length=255), nullable=False),
        sa.Column("unit_level", sa.String(length=32), nullable=False, server_default="document"),
        sa.Column("unit_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("duplicate_cluster_id", sa.String(length=128), nullable=True),
        sa.Column("included", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("exclusion_reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["research_datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_file_id"], ["document_files.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submission_id"], ["academic_submissions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "document_file_id", "unit_level", name="uq_dataset_member_doc_level"),
    )
    op.create_index("ix_dataset_membership_dataset_id", "dataset_membership", ["dataset_id"])
    op.create_index("ix_dataset_membership_document_file_id", "dataset_membership", ["document_file_id"])
    op.create_index("ix_dataset_membership_submission_id", "dataset_membership", ["submission_id"])
    op.create_index("ix_dataset_membership_group_key", "dataset_membership", ["group_key"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])

    op.create_table(
        "application_settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False, server_default="general"),
        sa.Column("description", sa.String(length=512), nullable=True),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_application_settings_key", "application_settings", ["key"], unique=True)


def downgrade() -> None:
    op.drop_table("application_settings")
    op.drop_table("audit_logs")
    op.drop_table("dataset_membership")
    op.drop_table("dataset_labels")
    op.drop_table("processing_jobs")
    op.drop_table("research_datasets")
    op.drop_table("download_attempts")
    op.drop_table("harvesting_jobs")
    op.drop_table("date_metadata")
    op.drop_table("document_files")
    op.drop_table("submission_authors")
    op.drop_table("authors")
    op.drop_table("academic_submissions")
    op.drop_table("collections")
    op.drop_table("communities")
    op.drop_table("repositories")
    op.drop_table("institutions")
    op.drop_table("users")
