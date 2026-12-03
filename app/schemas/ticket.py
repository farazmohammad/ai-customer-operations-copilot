from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TicketCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    customer_id: UUID
    conversation_id: UUID | None = None

    subject: str = Field(
        min_length=1,
        max_length=200,
    )

    description: str = Field(
        min_length=1,
        max_length=10000,
    )

    priority: Literal[
        "low",
        "normal",
        "high",
        "urgent",
    ] = "normal"


class TicketResponse(BaseModel):

    id: UUID
    customer_id: UUID
    conversation_id: UUID | None
    subject: str
    description: str
    status: str
    priority: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(
        from_attributes=True,
    )
