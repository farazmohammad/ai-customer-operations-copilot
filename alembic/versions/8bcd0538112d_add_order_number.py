"""add order number

Revision ID: 8bcd0538112d
Revises: f5bbadb86a67
Create Date: 2026-09-28 17:45:26.651125

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "8bcd0538112d"
down_revision: Union[str, Sequence[str], None] = "f5bbadb86a67"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Add customer-facing order_number safely.

    Existing orders receive sequential numbers starting at 1001.
    A PostgreSQL sequence is then created so future orders can
    automatically receive the next order number.
    """

    # ---------------------------------------------------------------
    # 1. Add the column as nullable first.
    # ---------------------------------------------------------------

    op.add_column(
        "orders",
        sa.Column(
            "order_number",
            sa.Integer(),
            nullable=True,
        ),
    )

    # ---------------------------------------------------------------
    # 2. Populate existing orders.
    #
    # Existing orders get:
    # 1001, 1002, 1003, ...
    #
    # Ordering uses order_date and id so the assignment is
    # deterministic.
    # ---------------------------------------------------------------

    op.execute(
        """
        WITH numbered_orders AS (
            SELECT
                id,
                1000 + ROW_NUMBER() OVER (
                    ORDER BY order_date, id
                ) AS generated_order_number
            FROM orders
        )
        UPDATE orders AS o
        SET order_number = n.generated_order_number
        FROM numbered_orders AS n
        WHERE o.id = n.id
        """
    )

    # ---------------------------------------------------------------
    # 3. Create sequence for future orders.
    # ---------------------------------------------------------------

    op.execute(
        """
        CREATE SEQUENCE IF NOT EXISTS orders_order_number_seq
        """
    )

    # ---------------------------------------------------------------
    # 4. Set the sequence to continue after the highest existing
    #    order number.
    # ---------------------------------------------------------------

    op.execute(
        """
        SELECT setval(
            'orders_order_number_seq',
            COALESCE(
                (SELECT MAX(order_number) FROM orders),
                1000
            ),
            true
        )
        """
    )

    # ---------------------------------------------------------------
    # 5. Make the sequence owned by the column.
    # ---------------------------------------------------------------

    op.execute(
        """
        ALTER SEQUENCE orders_order_number_seq
        OWNED BY orders.order_number
        """
    )

    # ---------------------------------------------------------------
    # 6. Automatically generate order numbers for future rows.
    # ---------------------------------------------------------------

    op.execute(
        """
        ALTER TABLE orders
        ALTER COLUMN order_number
        SET DEFAULT nextval('orders_order_number_seq')
        """
    )

    # ---------------------------------------------------------------
    # 7. Now that every existing row has a value, make it NOT NULL.
    # ---------------------------------------------------------------

    op.alter_column(
        "orders",
        "order_number",
        existing_type=sa.Integer(),
        nullable=False,
    )

    # ---------------------------------------------------------------
    # 8. Add a named UNIQUE constraint.
    #
    # Naming it avoids Alembic's unnamed-constraint warning.
    # ---------------------------------------------------------------

    op.create_unique_constraint(
        "uq_orders_order_number",
        "orders",
        ["order_number"],
    )


def downgrade() -> None:
    """
    Reverse the order_number migration.
    """

    # ---------------------------------------------------------------
    # 1. Remove UNIQUE constraint.
    # ---------------------------------------------------------------

    op.drop_constraint(
        "uq_orders_order_number",
        "orders",
        type_="unique",
    )

    # ---------------------------------------------------------------
    # 2. Remove the default.
    # ---------------------------------------------------------------

    op.execute(
        """
        ALTER TABLE orders
        ALTER COLUMN order_number
        DROP DEFAULT
        """
    )

    # ---------------------------------------------------------------
    # 3. Remove the sequence.
    # ---------------------------------------------------------------

    op.execute(
        """
        DROP SEQUENCE IF EXISTS orders_order_number_seq
        """
    )

    # ---------------------------------------------------------------
    # 4. Remove the column.
    # ---------------------------------------------------------------

    op.drop_column(
        "orders",
        "order_number",
    )