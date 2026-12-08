"""Add individual TXT file paths, parent_passage_id, collection_targets, shortfall_report, and detector_results

Revision ID: 0003_research_corpus_upgrade
Revises: 0002_excerpt_corpus_engine
Create Date: 2026-12-08 20:45:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_research_corpus_upgrade"
down_revision = "0002_excerpt_corpus_engine"
branch_labels = None
depends_on = None


def _has_column(inspector: sa.Inspector, table: str, column: str) -> bool:
    return any(c["name"] == column for c in inspector.get_columns(table))


def _has_table(inspector: sa.Inspector, table: str) -> bool:
    return table in inspector.get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # HarvestingJob collection targets & shortfall reporting
    if not _has_column(insp, "harvesting_jobs", "collection_targets"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("collection_targets", sa.JSON(), nullable=False, server_default="{}"),
        )
    if not _has_column(insp, "harvesting_jobs", "shortfall_report"):
        op.add_column(
            "harvesting_jobs",
            sa.Column("shortfall_report", sa.JSON(), nullable=False, server_default="{}"),
        )

    # ExtractedExcerpt individual TXT file path, parent passage ID, and date uncertainty flag
    if not _has_column(insp, "extracted_excerpts", "parent_passage_id"):
        op.add_column(
            "extracted_excerpts",
            sa.Column("parent_passage_id", sa.String(length=64), nullable=True),
        )
        op.create_index("ix_extracted_excerpts_parent_passage_id", "extracted_excerpts", ["parent_passage_id"])
    if not _has_column(insp, "extracted_excerpts", "text_file_path"):
        op.add_column(
            "extracted_excerpts",
            sa.Column("text_file_path", sa.String(length=1024), nullable=True),
        )
    if not _has_column(insp, "extracted_excerpts", "date_flag"):
        op.add_column(
            "extracted_excerpts",
            sa.Column("date_flag", sa.String(length=64), nullable=True),
        )

    # External AI detector results import table (Section 12)
    if not _has_table(insp, "detector_results"):
        op.create_table(
            "detector_results",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "excerpt_id",
                sa.Integer(),
                sa.ForeignKey("extracted_excerpts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("sample_id", sa.String(length=64), nullable=False),
            sa.Column("detector_name", sa.String(length=128), nullable=False),
            sa.Column("detector_version", sa.String(length=64), nullable=True),
            sa.Column("ai_score", sa.Float(), nullable=True),
            sa.Column("predicted_label", sa.String(length=64), nullable=True),
            sa.Column("classification_threshold", sa.Float(), nullable=True),
            sa.Column("detection_date", sa.String(length=64), nullable=True),
            sa.Column("detection_status", sa.String(length=64), nullable=False, server_default="completed"),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column(
                "imported_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_detector_results_excerpt_id", "detector_results", ["excerpt_id"])
        op.create_index("ix_detector_results_sample_id", "detector_results", ["sample_id"])
        op.create_index(
            "ix_detector_results_sample_detector",
            "detector_results",
            ["sample_id", "detector_name"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _has_table(insp, "detector_results"):
        op.drop_table("detector_results")
    for col in ("date_flag", "text_file_path", "parent_passage_id"):
        if _has_column(insp, "extracted_excerpts", col):
            op.drop_column("extracted_excerpts", col)
    for col in ("shortfall_report", "collection_targets"):
        if _has_column(insp, "harvesting_jobs", col):
            op.drop_column("harvesting_jobs", col)
