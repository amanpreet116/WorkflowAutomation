"""add workflow versioning

Revision ID: 0d4fbf5f2a41
Revises: bea14aecbd96
Create Date: 2026-07-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0d4fbf5f2a41"
down_revision: Union[str, Sequence[str], None] = "bea14aecbd96"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workflow_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workflow_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column(
            "graph_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("published_by", sa.UUID(), nullable=True),
        sa.Column("published_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_workflow_versions_workflow_id"),
        "workflow_versions",
        ["workflow_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_versions_workflow_id_version_number"),
        "workflow_versions",
        ["workflow_id", "version_number"],
        unique=True,
    )
    op.add_column(
        "workflow_runs",
        sa.Column("workflow_version_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        None,
        "workflow_runs",
        "workflow_versions",
        ["workflow_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_workflow_runs_workflow_version_id"),
        "workflow_runs",
        ["workflow_version_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_workflow_runs_workflow_version_id"), table_name="workflow_runs")
    op.drop_constraint("workflow_runs_workflow_version_id_fkey", "workflow_runs", type_="foreignkey")
    op.drop_column("workflow_runs", "workflow_version_id")
    op.drop_index(op.f("ix_workflow_versions_workflow_id_version_number"), table_name="workflow_versions")
    op.drop_index(op.f("ix_workflow_versions_workflow_id"), table_name="workflow_versions")
    op.drop_table("workflow_versions")
