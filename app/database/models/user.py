from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    false,
    func,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base


class User(Base):

    __tablename__ = "users"

    __table_args__ = (

        # Only supported roles are permitted.

        CheckConstraint(
            "role IN ('customer', 'support', 'admin')",
            name="ck_users_valid_role",
        ),

        # Customer accounts must reference a customer.
        # Staff accounts must not reference a customer.

        CheckConstraint(
            "("
            "role = 'customer' "
            "AND customer_id IS NOT NULL"
            ") OR ("
            "role IN ('support', 'admin') "
            "AND customer_id IS NULL"
            ")",
            name="ck_users_role_customer_association",
        ),

        # Store canonical lowercase login emails.

        CheckConstraint(
            "email = lower(trim(email)) "
            "AND length(email) > 0",
            name="ck_users_normalized_email",
        ),

        # Prevent empty password hashes.

        CheckConstraint(
            "length(trim(password_hash)) > 0",
            name="ck_users_nonempty_password_hash",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        primary_key=True,
        default=uuid4,
    )

    email: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        unique=True,
    )

    password_hash: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    customer_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "customers.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        unique=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )