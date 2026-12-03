from datetime import datetime
from decimal import Decimal
from uuid import UUID
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)


class OrderCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    customer_id: UUID

    product_name: str = Field(
        min_length=1,
        max_length=200,
    )

    amount: Decimal = Field(
        gt=0,
        max_digits=10,
        decimal_places=2,
        allow_inf_nan=False,
    )

    status: Literal["pending"] = "pending"

    expected_delivery: datetime | None = None


class OrderResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
    )

    id: UUID

    order_number: int

    customer_id: UUID

    product_name: str

    amount: Decimal

    status: str

    order_date: datetime

    expected_delivery: datetime | None
