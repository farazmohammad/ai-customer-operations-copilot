from pydantic import BaseModel, Field


class ToolCall(BaseModel):
    action: str = Field(
        description="Name of the tool the application should execute."
    )

    order_id: str | None = Field(
        default=None,
        description="Order UUID if required by the tool."
    )