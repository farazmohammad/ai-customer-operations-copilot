from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.models.base import Base


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4
    )

    order_number: Mapped[int] = mapped_column(
        Integer,
        unique=True,
        nullable=False,
        server_default=text(
            "nextval('orders_order_number_seq'::regclass)"
        ),
    )

    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("customers.id"),
        nullable=False
    )

    product_name: Mapped[str] = mapped_column(
        String(200),
        nullable=False
    )

    amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="pending"
    )

    order_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow
    )

    expected_delivery: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    customer: Mapped["Customer"] = relationship(
        back_populates="orders"
    )