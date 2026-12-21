"""Additive MSc Thesis Corpus Upgrade: canonical institutions, thesis covariates,
dual-date provenance, View A + PII logs, pseudonym linkage, harvest campaigns & quotas.

Revision ID: 0004_thesis_campaign_provenance
Revises: 0003_research_corpus_upgrade
Create Date: 2026-12-21 15:40:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_thesis_campaign_provenance"
down_revision = "0003_research_corpus_upgrade"
branch_labels = None
depends_on = None


def _has_column(inspector: sa.Inspector, table: str, column: str) -> bool:
    return any(c["name"] == column for c in inspector.get_columns(table))


def _has_table(inspector: sa.Inspector, table: str) -> bool:
    return table in inspector.get_table_names()


def _has_index(inspector: sa.Inspector, table: str, index_name: str) -> bool:
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table))


def _add_col_if_missing(insp: sa.Inspector, table: str, column: sa.Column, index_name: str | None = None) -> None:
    if not _has_column(insp, table, column.name):
        op.add_column(table, column)
    if index_name and not _has_index(insp, table, index_name):
        op.create_index(index_name, table, [column.name])


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # 1. Institution canonical name
    _add_col_if_missing(
        insp,
        "institutions",
        sa.Column("canonical_name", sa.String(length=255), nullable=True),
        "ix_institutions_canonical_name",
    )

    # 2. Repository canonical institution & normalized base_url for deduplication
    _add_col_if_missing(
        insp,
        "repositories",
        sa.Column("institution_canonical", sa.String(length=255), nullable=True),
        "ix_repositories_institution_canonical",
    )
    _add_col_if_missing(
        insp,
        "repositories",
        sa.Column("normalized_base_url", sa.String(length=1024), nullable=True),
        "ix_repositories_normalized_base_url",
    )

    # 3. AcademicSubmission covariates, dual-date provenance & academic filter fields
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("discipline_stratum", sa.String(length=128), nullable=True),
        "ix_academic_submissions_discipline_stratum",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("discipline_confidence", sa.Float(), nullable=True),
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("doc_type_normalized", sa.String(length=64), nullable=True),
        "ix_academic_submissions_doc_type_normalized",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("author_pseudonym_id", sa.String(length=64), nullable=True),
        "ix_academic_submissions_author_pseudonym_id",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("repo_year", sa.Integer(), nullable=True),
        "ix_academic_submissions_repo_year",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("internal_pdf_year", sa.Integer(), nullable=True),
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("year_verified", sa.Integer(), nullable=True),
        "ix_academic_submissions_year_verified",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("date_conflict_flag", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("provenance_status", sa.String(length=64), nullable=True),
        "ix_academic_submissions_provenance_status",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("is_academic_scholarly", sa.Boolean(), nullable=True),
        "ix_academic_submissions_is_academic_scholarly",
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("non_academic_reason", sa.String(length=255), nullable=True),
    )
    _add_col_if_missing(
        insp,
        "academic_submissions",
        sa.Column("harvest_timestamp_utc", sa.DateTime(timezone=True), nullable=True),
    )

    # 4. DocumentFile View A, PII redaction log, two-tier dedup & screening funnel status
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("view_a_path", sa.String(length=1024), nullable=True),
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("view_a_word_count", sa.Integer(), nullable=True),
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("view_a_sentence_count", sa.Integer(), nullable=True),
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("pii_redaction_count", sa.Integer(), nullable=False, server_default="0"),
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("pii_redaction_log", sa.JSON(), nullable=False, server_default="{}"),
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("body_sha256", sa.String(length=64), nullable=True),
        "ix_document_files_body_sha256",
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("near_dup_cluster_id", sa.String(length=64), nullable=True),
        "ix_document_files_near_dup_cluster_id",
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("eligibility_status", sa.String(length=32), nullable=True),
        "ix_document_files_eligibility_status",
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("exclusion_reason", sa.String(length=128), nullable=True),
        "ix_document_files_exclusion_reason",
    )

    # 5. DPA 2019 restricted author pseudonym linkage table
    if not _has_table(insp, "author_pseudonym_keys"):
        op.create_table(
            "author_pseudonym_keys",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("author_id", sa.String(length=64), nullable=False, unique=True),
            sa.Column("normalized_name", sa.String(length=512), nullable=False, unique=True),
            sa.Column("raw_author_name", sa.String(length=512), nullable=False),
            sa.Column("salt_version", sa.String(length=32), nullable=False, server_default="v1"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_author_pseudonym_keys_author_id", "author_pseudonym_keys", ["author_id"])
        op.create_index("ix_author_pseudonym_keys_normalized_name", "author_pseudonym_keys", ["normalized_name"])

    # 6. Targeted Harvest Campaigns
    if not _has_table(insp, "harvest_campaigns"):
        op.create_table(
            "harvest_campaigns",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
            sa.Column("min_year", sa.Integer(), nullable=False, server_default="2014"),
            sa.Column("max_year", sa.Integer(), nullable=False, server_default="2020"),
            sa.Column("target_total_docs", sa.Integer(), nullable=False, server_default="200"),
            sa.Column("max_institution_share", sa.Float(), nullable=False, server_default="0.4"),
            sa.Column("language", sa.String(length=16), nullable=False, server_default="en"),
            sa.Column("min_body_words", sa.Integer(), nullable=False, server_default="500"),
            sa.Column("min_extraction_quality", sa.Float(), nullable=False, server_default="0.75"),
            sa.Column("repository_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("discipline_quotas", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("doc_type_quotas", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("institution_caps", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("progress_snapshot", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("screening_funnel", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("export_bundle_path", sa.String(length=1024), nullable=True),
            sa.Column("celery_task_id", sa.String(length=255), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_harvest_campaigns_name", "harvest_campaigns", ["name"])
        op.create_index("ix_harvest_campaigns_status", "harvest_campaigns", ["status"])

    # 7. Stratified Quotas per Campaign
    if not _has_table(insp, "harvest_quotas"):
        op.create_table(
            "harvest_quotas",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("harvest_campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("dimension", sa.String(length=64), nullable=False),
            sa.Column("bucket_key", sa.String(length=255), nullable=False),
            sa.Column("target_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("current_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("campaign_id", "dimension", "bucket_key", name="uq_campaign_dim_bucket"),
        )
        op.create_index("ix_harvest_quotas_campaign_id", "harvest_quotas", ["campaign_id"])

    # 8. Dual-Date Provenance Audits
    if not _has_table(insp, "provenance_audits"):
        op.create_table(
            "provenance_audits",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("harvest_campaigns.id", ondelete="SET NULL"), nullable=True),
            sa.Column("submission_id", sa.Integer(), sa.ForeignKey("academic_submissions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("document_file_id", sa.Integer(), sa.ForeignKey("document_files.id", ondelete="CASCADE"), nullable=True),
            sa.Column("repo_year", sa.Integer(), nullable=True),
            sa.Column("internal_pdf_year", sa.Integer(), nullable=True),
            sa.Column("year_verified", sa.Integer(), nullable=True),
            sa.Column("date_conflict_flag", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("provenance_status", sa.String(length=64), nullable=False, server_default="PENDING"),
            sa.Column("title_page_evidence", sa.Text(), nullable=True),
            sa.Column("adjudicated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("adjudication_notes", sa.Text(), nullable=True),
            sa.Column("adjudicated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_provenance_audits_campaign_id", "provenance_audits", ["campaign_id"])
        op.create_index("ix_provenance_audits_submission_id", "provenance_audits", ["submission_id"])
        op.create_index("ix_provenance_audits_document_file_id", "provenance_audits", ["document_file_id"])
        op.create_index("ix_provenance_audits_provenance_status", "provenance_audits", ["provenance_status"])
        op.create_index("ix_prov_audit_sub_status", "provenance_audits", ["submission_id", "provenance_status"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in ("provenance_audits", "harvest_quotas", "harvest_campaigns", "author_pseudonym_keys"):
        if _has_table(insp, tbl):
            op.drop_table(tbl)
    for col in (
        "exclusion_reason", "eligibility_status", "near_dup_cluster_id", "body_sha256",
        "pii_redaction_log", "pii_redaction_count", "view_a_sentence_count", "view_a_word_count", "view_a_path",
    ):
        if _has_column(insp, "document_files", col):
            op.drop_column("document_files", col)
    for col in (
        "harvest_timestamp_utc", "non_academic_reason", "is_academic_scholarly", "provenance_status",
        "date_conflict_flag", "year_verified", "internal_pdf_year", "repo_year", "author_pseudonym_id",
        "doc_type_normalized", "discipline_confidence", "discipline_stratum",
    ):
        if _has_column(insp, "academic_submissions", col):
            op.drop_column("academic_submissions", col)
    for col in ("normalized_base_url", "institution_canonical"):
        if _has_column(insp, "repositories", col):
            op.drop_column("repositories", col)
    if _has_column(insp, "institutions", "canonical_name"):
        op.drop_column("institutions", "canonical_name")
