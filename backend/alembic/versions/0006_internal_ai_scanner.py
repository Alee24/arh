"""Additive migration: internal open-source neural ensemble AI scanner columns on document_files.

Revision ID: 0006_internal_ai_scanner
Revises: 0005_document_thesis_features
Create Date: 2026-12-21 23:25:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0006_internal_ai_scanner"
down_revision = "0005_document_thesis_features"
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

    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("internal_ai_score_pct", sa.Float(), nullable=True),
        "ix_document_files_internal_ai_score_pct",
    )
    _add_col_if_missing(
        insp,
        "document_files",
        sa.Column("internal_ai_band", sa.String(length=32), nullable=True),
        "ix_document_files_internal_ai_band",
    )
    _add_col_if_missing(insp, "document_files", sa.Column("internal_ai_scan_json", sa.JSON(), nullable=True))
    _add_col_if_missing(insp, "document_files", sa.Column("internal_ai_scanned_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for idx in ("ix_document_files_internal_ai_score_pct", "ix_document_files_internal_ai_band"):
        if _has_index(insp, "document_files", idx):
            op.drop_index(idx, table_name="document_files")
    for col in ("internal_ai_scanned_at", "internal_ai_scan_json", "internal_ai_band", "internal_ai_score_pct"):
        if _has_column(insp, "document_files", col):
            op.drop_column("document_files", col)
