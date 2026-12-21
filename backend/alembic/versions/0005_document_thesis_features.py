"""Additive migration: document-level thesis stylometric/linguistic features (v4.0)
and external AI detector prediction scores (Drillbit, Turnitin, GPTZero, QuillBot, Copyleaks).

Revision ID: 0005_document_thesis_features
Revises: 0004_thesis_campaign_provenance
Create Date: 2026-12-21 22:45:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005_document_thesis_features"
down_revision = "0004_thesis_campaign_provenance"
branch_labels = None
depends_on = None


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

    _add_col_if_missing(insp, "document_files", sa.Column("stylometric_features", sa.JSON(), nullable=True))
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("feature_schema_version", sa.String(length=32), nullable=True),
        "ix_document_files_feature_schema_version",
    )
    _add_col_if_missing(insp, "document_files", sa.Column("features_extracted_at", sa.DateTime(timezone=True), nullable=True))
    _add_col_if_missing(insp, "document_files", sa.Column("feature_extraction_error", sa.Text(), nullable=True))
    _add_col_if_missing(insp, "document_files", sa.Column("detector_scores_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _has_index(insp, "document_files", "ix_document_files_feature_schema_version"):
        op.drop_index("ix_document_files_feature_schema_version", table_name="document_files")
    for col in (
        "detector_scores_json",
        "feature_extraction_error",
        "features_extracted_at",
        "feature_schema_version",
        "stylometric_features",
    ):
        if _has_column(insp, "document_files", col):
            op.drop_column("document_files", col)
