from uuid import UUID

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# -------------------------------------------------------------------
# CHAT REQUEST
# -------------------------------------------------------------------

class ChatRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    message: str = Field(
        min_length=1,
        max_length=10000,
    )

    conversation_id: UUID | None = None

    channel: Literal["chat"] = "chat"


# -------------------------------------------------------------------
# CHAT RESPONSE
# -------------------------------------------------------------------

class ChatResponse(BaseModel):
    success: bool

    conversation_id: UUID | None = None

    customer_id: UUID | None = None

    route: str | None = None

    intent: str | None = None

    action: str | None = None

    order_id: str | None = None

    response: str

    tool_result: dict | None = None

    # ---------------------------------------------------------------
    # Human approval workflow
    # ---------------------------------------------------------------

    approval_required: bool = False

    approval_id: UUID | None = None

    agent_action_id: UUID | None = None