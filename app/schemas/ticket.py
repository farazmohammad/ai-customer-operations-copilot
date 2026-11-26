from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class TicketCreate(BaseModel):
    customer_id: UUID
    conversation_id: UUID | None = None
    subject: str
    description: str
    priority: str = "normal"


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

    model_config = {
        "from_attributes": True,
    }