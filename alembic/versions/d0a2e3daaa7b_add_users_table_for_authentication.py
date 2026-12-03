"""add users table for authentication

Revision ID: d0a2e3daaa7b
Revises: 1434c3370c0b
Create Date: 2026-11-29 11:16:38.807069
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision identifiers used by Alembic.

revision: str = "d0a2e3daaa7b"

down_revision: Union[
    str, Sequence[str], None
] = "1434c3370c0b"

branch_labels: Union[
    str, Sequence[str], None
] = None

depends_on: Union[
    str, Sequence[str], None
] = None


def upgrade() -> None:
    """Create the authentication users table."""

    op.create_table(
        "users",

        sa.Column(
            "id",
            sa.Uuid(),
            nullable=False,
        ),

        sa.Column(
            "email",
            sa.String(length=255),
            nullable=False,
        ),

        sa.Column(
            "password_hash",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "role",
            sa.String(length=20),
            nullable=False,
        ),

        sa.Column(
            "customer_id",
            sa.Uuid(),
            nullable=True,
        ),

        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        # Role validation.

        sa.CheckConstraint(
            "role IN ('customer', 'support', 'admin')",
            name="ck_users_valid_role",
        ),

        # Customer association validation.

        sa.CheckConstraint(
            "("
            "role = 'customer' "
            "AND customer_id IS NOT NULL"
            ") OR ("
            "role IN ('support', 'admin') "
            "AND customer_id IS NULL"
            ")",
            name="ck_users_role_customer_association",
        ),

        # Email normalization.

        sa.CheckConstraint(
            "email = lower(trim(email)) "
            "AND length(email) > 0",
            name="ck_users_normalized_email",
        ),

        # Password hash validation.

        sa.CheckConstraint(
            "length(trim(password_hash)) > 0",
            name="ck_users_nonempty_password_hash",
        ),

        # Customer foreign key.

        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.UniqueConstraint("customer_id"),

        sa.UniqueConstraint("email"),
    )


def downgrade() -> None:
    """Remove the authentication users table."""

    op.drop_table("users")