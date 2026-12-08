"""Add excerpt extraction, document segmentation, and revision tables

Revision ID: 0002_excerpt_corpus_engine
Revises: 0001_initial_schema
Create Date: 2026-12-08 11:35:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_excerpt_corpus_engine"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _has_column(inspector: sa.Inspector, table: str, column: str) -> bool:
    return any(c["name"] == column for c in inspector.get_columns(table))


def _has_table(inspector: sa.Inspector, table: str) -> bool:
    return table in inspector.get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # AcademicSubmission new columns
    if not _has_column(insp, "academic_submissions", "faculty"):
        op.add_column("academic_submissions", sa.Column("faculty", sa.String(length=512), nullable=True))
    if not _has_column(insp, "academic_submissions", "academic_discipline"):
        op.add_column("academic_submissions", sa.Column("academic_discipline", sa.String(length=255), nullable=True))
        op.create_index("ix_academic_submissions_academic_discipline", "academic_submissions", ["academic_discipline"])

    # HarvestingJob new columns
    if not _has_column(insp, "harvesting_jobs", "operating_mode"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("operating_mode", sa.String(length=32), nullable=False, server_default="excerpt_only"),
        )
    if not _has_column(insp, "harvesting_jobs", "extraction_config"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("extraction_config", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        )
    if not _has_column(insp, "harvesting_jobs", "excerpts_extracted"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("excerpts_extracted", sa.Integer(), nullable=False, server_default="0"),
        )
    if not _has_column(insp, "harvesting_jobs", "excerpts_rejected"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("excerpts_rejected", sa.Integer(), nullable=False, server_default="0"),
        )
    if not _has_column(insp, "harvesting_jobs", "words_collected"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("words_collected", sa.BigInteger(), nullable=False, server_default="0"),
        )

    # ResearchDataset new columns
    if not _has_column(insp, "research_datasets", "total_excerpts"):
        op.add_column(
            "research_datasets",
            sa.Column("total_excerpts", sa.Integer(), nullable=False, server_default="0"),
        )
    if not _has_column(insp, "research_datasets", "total_words"):
        op.add_column(
            "research_datasets",
            sa.Column("total_words", sa.BigInteger(), nullable=False, server_default="0"),
        )

    # document_sections table
    if not _has_table(insp, "document_sections"):
        op.create_table(
            "document_sections",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("document_file_id", sa.Integer(), nullable=False),
            sa.Column("section_name", sa.String(length=128), nullable=False),
            sa.Column("section_category", sa.String(length=64), nullable=False),
            sa.Column("chapter_name", sa.String(length=512), nullable=True),
            sa.Column("heading_text", sa.String(length=512), nullable=True),
            sa.Column("start_page", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("end_page", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("start_char", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("end_char", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("confidence_score", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("is_eligible_body", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("exclusion_reason", sa.String(length=255), nullable=True),
            sa.Column("detection_signals", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["document_file_id"], ["document_files.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_document_sections_document_file_id", "document_sections", ["document_file_id"])
        op.create_index("ix_document_sections_section_name", "document_sections", ["section_name"])

    # extracted_excerpts table
    if not _has_table(insp, "extracted_excerpts"):
        op.create_table(
            "extracted_excerpts",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("sample_id", sa.String(length=64), nullable=False),
            sa.Column("document_file_id", sa.Integer(), nullable=False),
            sa.Column("submission_id", sa.Integer(), nullable=False),
            sa.Column("repository_id", sa.Integer(), nullable=True),
            sa.Column("harvesting_job_id", sa.Integer(), nullable=True),
            sa.Column("dataset_id", sa.Integer(), nullable=True),
            sa.Column("section_name", sa.String(length=128), nullable=False, server_default="body_chapter"),
            sa.Column("chapter_name", sa.String(length=512), nullable=True),
            sa.Column("start_page", sa.Integer(), nullable=True),
            sa.Column("end_page", sa.Integer(), nullable=True),
            sa.Column("start_word_offset", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("end_word_offset", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("target_word_count", sa.Integer(), nullable=False),
            sa.Column("actual_word_count", sa.Integer(), nullable=False),
            sa.Column("excerpt_text", sa.Text(), nullable=False),
            sa.Column("original_excerpt_text", sa.Text(), nullable=False),
            sa.Column("anonymized_text", sa.Text(), nullable=True),
            sa.Column("language", sa.String(length=32), nullable=False, server_default="en"),
            sa.Column("language_confidence", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("extraction_strategy", sa.String(length=64), nullable=False, server_default="middle_body"),
            sa.Column("extraction_method", sa.String(length=64), nullable=False, server_default="exact_word_count"),
            sa.Column("extraction_seed", sa.Integer(), nullable=False, server_default="42"),
            sa.Column("is_nested", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("overlap_group_id", sa.String(length=64), nullable=True),
            sa.Column("quality_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("validation_status", sa.String(length=32), nullable=False, server_default="accepted"),
            sa.Column("rejection_reasons", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("contamination_flags", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("quality_metrics", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("ocr_used", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("ocr_confidence", sa.Float(), nullable=True),
            sa.Column("text_sha256", sa.String(length=64), nullable=False),
            sa.Column("simhash64", sa.String(length=32), nullable=True),
            sa.Column("minhash_signature", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("duplicate_group_id", sa.String(length=64), nullable=True),
            sa.Column("is_duplicate", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("pii_detected", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("pii_types", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("authorship_label", sa.String(length=64), nullable=False, server_default="candidate_human"),
            sa.Column("label_provenance", sa.String(length=255), nullable=False, server_default="historical_date_rule"),
            sa.Column("verification_status", sa.String(length=32), nullable=False, server_default="unreviewed"),
            sa.Column("reviewed_by_user_id", sa.Integer(), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("review_notes", sa.Text(), nullable=True),
            sa.Column("dataset_split", sa.String(length=32), nullable=True),
            sa.Column("dataset_version", sa.String(length=64), nullable=True),
            sa.Column("linguistic_features", sa.JSON(), nullable=True),
            sa.Column("extraction_date", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["document_file_id"], ["document_files.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["submission_id"], ["academic_submissions.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["harvesting_job_id"], ["harvesting_jobs.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["dataset_id"], ["research_datasets.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("sample_id"),
        )
        op.create_index("ix_extracted_excerpts_sample_id", "extracted_excerpts", ["sample_id"])
        op.create_index("ix_extracted_excerpts_document_file_id", "extracted_excerpts", ["document_file_id"])
        op.create_index("ix_extracted_excerpts_submission_id", "extracted_excerpts", ["submission_id"])
        op.create_index("ix_extracted_excerpts_repository_id", "extracted_excerpts", ["repository_id"])
        op.create_index("ix_extracted_excerpts_harvesting_job_id", "extracted_excerpts", ["harvesting_job_id"])
        op.create_index("ix_extracted_excerpts_dataset_id", "extracted_excerpts", ["dataset_id"])
        op.create_index("ix_extracted_excerpts_section_name", "extracted_excerpts", ["section_name"])
        op.create_index("ix_extracted_excerpts_overlap_group_id", "extracted_excerpts", ["overlap_group_id"])
        op.create_index("ix_extracted_excerpts_dataset_split", "extracted_excerpts", ["dataset_split"])
        op.create_index("ix_excerpt_sha256", "extracted_excerpts", ["text_sha256"])
        op.create_index("ix_excerpt_simhash", "extracted_excerpts", ["simhash64"])
        op.create_index("ix_excerpt_dup_group", "extracted_excerpts", ["duplicate_group_id"])
        op.create_index("ix_excerpt_target_wc", "extracted_excerpts", ["target_word_count"])
        op.create_index("ix_excerpt_val_status", "extracted_excerpts", ["validation_status"])

    # excerpt_revisions table
    if not _has_table(insp, "excerpt_revisions"):
        op.create_table(
            "excerpt_revisions",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("excerpt_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("action", sa.String(length=64), nullable=False),
            sa.Column("previous_text", sa.Text(), nullable=True),
            sa.Column("new_text", sa.Text(), nullable=True),
            sa.Column("previous_status", sa.String(length=64), nullable=True),
            sa.Column("new_status", sa.String(length=64), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["excerpt_id"], ["extracted_excerpts.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_excerpt_revisions_excerpt_id", "excerpt_revisions", ["excerpt_id"])


def downgrade() -> None:
    op.drop_table("excerpt_revisions")
    op.drop_table("extracted_excerpts")
    op.drop_table("document_sections")
    op.drop_column("research_datasets", "total_words")
    op.drop_column("research_datasets", "total_excerpts")
    op.drop_column("harvesting_jobs", "words_collected")
    op.drop_column("harvesting_jobs", "excerpts_rejected")
    op.drop_column("harvesting_jobs", "excerpts_extracted")
    op.drop_column("harvesting_jobs", "extraction_config")
    op.drop_column("harvesting_jobs", "operating_mode")
    op.drop_index("ix_academic_submissions_academic_discipline", table_name="academic_submissions")
    op.drop_column("academic_submissions", "academic_discipline")
    op.drop_column("academic_submissions", "faculty")
