"""Additive migration: local SHAP / AI reference columns on document_files + thesis_analytics_runs table.

Revision ID: 0007_multi_detector_and_ch4_analytics
Revises: 0006_internal_ai_scanner
Create Date: 2026-12-22 07:05:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0007_multi_detector_and_ch4_analytics"
down_revision = "0006_internal_ai_scanner"
branch_labels = None
depends_on = None


def _has_table(inspector: sa.Inspector, table: str) -> bool:
    return table in inspector.get_table_names()


def _has_column(inspector: sa.Inspector, table: str, column: str) -> bool:
    return any(c["name"] == column for c in inspector.get_columns(table))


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

    _add_col_if_missing(insp, "document_files", sa.Column("local_shap_json", sa.JSON(), nullable=True))
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("is_ai_reference", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        "ix_document_files_is_ai_reference",
    )

    if not _has_table(insp, "thesis_analytics_runs"):
        op.create_table(
            "thesis_analytics_runs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_code", sa.String(length=64), nullable=False, unique=True),
            sa.Column("title", sa.String(length=255), nullable=False, server_default="Chapter 4 & 5 Empirical Run"),
            sa.Column("target_detector", sa.String(length=64), nullable=False, server_default="internal_ensemble"),
            sa.Column("fp_threshold_pct", sa.Float(), nullable=False, server_default="50.0"),
            sa.Column("approach", sa.String(length=32), nullable=False, server_default="approach_b"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
            sa.Column("random_seed", sa.Integer(), nullable=False, server_default="42"),
            sa.Column("sample_size_n", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("fp_events_k", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("scope_json", sa.JSON(), nullable=False),
            sa.Column("objective1_json", sa.JSON(), nullable=False),
            sa.Column("objective2_json", sa.JSON(), nullable=False),
            sa.Column("objective3_json", sa.JSON(), nullable=False),
            sa.Column("summary_markdown", sa.Text(), nullable=True),
            sa.Column("bundle_zip_path", sa.String(length=1024), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_thesis_analytics_runs_run_code", "thesis_analytics_runs", ["run_code"], unique=True)
        op.create_index("ix_thesis_analytics_runs_status", "thesis_analytics_runs", ["status"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _has_table(insp, "thesis_analytics_runs"):
        op.drop_table("thesis_analytics_runs")
    if _has_index(insp, "document_files", "ix_document_files_is_ai_reference"):
        op.drop_index("ix_document_files_is_ai_reference", table_name="document_files")
    for col in ("is_ai_reference", "local_shap_json"):
        if _has_column(insp, "document_files", col):
            op.drop_column("document_files", col)
