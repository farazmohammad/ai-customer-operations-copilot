from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.services.cancel_order_tool_service import cancel_order
from app.services.order_tool_service import get_order_status


ToolHandler = Callable[
    ...,
    Awaitable[dict[str, Any]],
]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    handler: ToolHandler
    required_parameters: tuple[str, ...]


TOOL_REGISTRY = {

    # ---------------------------------------------------------------
    # LOW-RISK: READ ORDER STATUS
    # ---------------------------------------------------------------

    "get_order_status": ToolDefinition(
        name="get_order_status",
        description=(
            "Retrieve the status of an order belonging "
            "to the authenticated customer."
        ),
        handler=get_order_status,
        required_parameters=(
            "order_id",
            "customer_id",
        ),
    ),

    # ---------------------------------------------------------------
    # HIGH-RISK: CANCEL ORDER
    # ---------------------------------------------------------------

    "cancel_order": ToolDefinition(
        name="cancel_order",
        description=(
            "Cancel an order belonging to the authenticated "
            "customer. This is a high-risk operation and "
            "requires human approval."
        ),
        handler=cancel_order,
        required_parameters=(
            "order_id",
            "customer_id",
        ),
    ),
}


def get_tool(
    action: str,
) -> ToolDefinition | None:
    """
    Return the registered tool for an action.
    """

    return TOOL_REGISTRY.get(
        action
    )


def list_tools() -> list[ToolDefinition]:
    """
    Return all registered tools.
    """

    return list(
        TOOL_REGISTRY.values()
    )