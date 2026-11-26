from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AgentActionBase(BaseModel):
    """
    Shared fields for agent action API schemas.
    """

    conversation_id: UUID | None = None

    action_type: str

    risk_level: str

    status: str = "pending"

    input_data: dict


class AgentActionCreate(AgentActionBase):
    """
    Data required to create an agent action.
    """

    pass


class AgentActionUpdate(BaseModel):
    """
    Fields that can be updated after an action is created.
    """

    status: str | None = None

    result_data: dict | None = None

    completed_at: datetime | None = None


class AgentActionResponse(AgentActionBase):
    """
    Agent action returned by the API.
    """

    id: UUID

    result_data: dict | None = None

    created_at: datetime

    completed_at: datetime | None = None

    model_config = ConfigDict(
        from_attributes=True
    )


class AgentActionRead(AgentActionResponse):
    """
    Read-only representation of an agent action.
    """

    pass


# Backward-compatible name.
#
# If an existing route imports AgentAction,
# it now refers to the Pydantic response schema
# rather than creating another SQLAlchemy table.
AgentAction = AgentActionResponse