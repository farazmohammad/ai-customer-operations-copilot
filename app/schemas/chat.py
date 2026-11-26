from uuid import UUID

from pydantic import BaseModel, Field


# -------------------------------------------------------------------
# CHAT REQUEST
# -------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str = Field(
        min_length=1,
    )

    conversation_id: UUID | None = None

    customer_id: UUID | None = None

    channel: str = "chat"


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