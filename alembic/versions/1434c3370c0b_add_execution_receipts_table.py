"""add execution receipts table

Revision ID: 1434c3370c0b
Revises: 8bcd0538112d
Create Date: 2026-11-28 13:22:48.163199

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision identifiers used by Alembic.

revision: str = "1434c3370c0b"

down_revision: Union[str, Sequence[str], None] = (
    "8bcd0538112d"
)

branch_labels: Union[str, Sequence[str], None] = None

depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create execution receipts table."""

    op.create_table(
        "execution_receipts",

        sa.Column(
            "id",
            sa.Uuid(),
            nullable=False,
        ),

        sa.Column(
            "agent_action_id",
            sa.Uuid(),
            nullable=False,
        ),

        sa.Column(
            "approval_id",
            sa.Uuid(),
            nullable=False,
        ),

        sa.Column(
            "action_type",
            sa.String(length=100),
            nullable=False,
        ),

        sa.Column(
            "customer_id",
            sa.Uuid(),
            nullable=False,
        ),

        sa.Column(
            "resource_id",
            sa.Uuid(),
            nullable=False,
        ),

        sa.Column(
            "result_data",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.ForeignKeyConstraint(
            ["agent_action_id"],
            ["agent_actions.id"],
        ),

        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
        ),

        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.UniqueConstraint("agent_action_id"),
    )


def downgrade() -> None:
    """Remove execution receipts table."""

    op.drop_table("execution_receipts")