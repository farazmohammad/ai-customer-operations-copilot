from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ConversationCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
    )

    customer_id: UUID
    channel: Literal["chat"] = "chat"


class ConversationResponse(BaseModel):

    id: UUID
    customer_id: UUID
    status: str
    channel: str
    started_at: datetime
    ended_at: datetime | None

    model_config = ConfigDict(
        from_attributes=True,
    )
