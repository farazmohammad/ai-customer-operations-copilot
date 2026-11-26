from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ApprovalResponse(BaseModel):
    id: UUID
    agent_action_id: UUID
    status: str
    reason: str | None = None
    approved_by: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class ApprovalActionRequest(BaseModel):
    approved_by: str = Field(min_length=1, max_length=255)
    reason: str | None = None


class ApprovalRejectRequest(BaseModel):
    rejected_by: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=1)