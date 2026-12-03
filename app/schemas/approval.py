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

    model_config = ConfigDict(
        from_attributes=True,
    )


class ApprovalActionRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
    )

    reason: str | None = Field(
        default=None,
        max_length=2000,
    )


class ApprovalRejectRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    reason: str = Field(
        min_length=1,
        max_length=2000,
    )
