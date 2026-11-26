from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class OrderCreate(BaseModel):
    customer_id: UUID
    product_name: str
    amount: Decimal
    status: str = "pending"
    expected_delivery: datetime | None = None


class OrderResponse(BaseModel):
    id: UUID
    customer_id: UUID
    product_name: str
    amount: Decimal
    status: str
    order_date: datetime
    expected_delivery: datetime | None

    model_config = {
        "from_attributes": True,
    }