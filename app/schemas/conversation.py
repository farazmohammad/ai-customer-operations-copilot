from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class ConversationCreate(BaseModel):
    customer_id: UUID
    channel: str = "chat"


class ConversationResponse(BaseModel):
    id: UUID
    customer_id: UUID
    status: str
    channel: str
    started_at: datetime
    ended_at: datetime | None

    model_config = {
        "from_attributes": True,
    }