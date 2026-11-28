from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base


class ExecutionReceipt(Base):

    __tablename__ = "execution_receipts"

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
    )

    agent_action_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_actions.id"),
        unique=True,
        nullable=False,
    )

    approval_id: Mapped[UUID] = mapped_column(
        ForeignKey("approvals.id"),
        nullable=False,
    )

    action_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("customers.id"),
        nullable=False,
    )

    resource_id: Mapped[UUID] = mapped_column(
        nullable=False,
    )

    result_data: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )