import json
import logging
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import ActionDecision
from app.services.approval_service import get_approval_context
from app.services.safety_service import evaluate_action
from app.services.tool_registry import get_tool


logger = logging.getLogger(__name__)


def _parse_input_data(value: Any) -> dict | None:
    """Decode AgentAction.input_data safely."""

    if isinstance(value, dict):
        return value

    if not isinstance(value, str):
        return None

    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None

    return parsed if isinstance(parsed, dict) else None


def _normalize_uuid(value: Any) -> UUID | None:
    """Normalize a UUID string or UUID object."""

    if value is None:
        return None

    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _normalize_order_reference(value: Any) -> tuple | None:
    """
    Normalize customer-facing order numbers and internal UUIDs.

    Examples:
        1001       -> ("order_number", 1001)
        "#1001"    -> ("order_number", 1001)
        UUID       -> ("uuid", UUID(...))
    """

    if value is None:
        return None

    text = str(value).strip()

    if text.startswith("#"):
        text = text[1:].strip()

    if text.isdigit():
        return ("order_number", int(text))

    normalized_uuid = _normalize_uuid(text)

    if normalized_uuid is not None:
        return ("uuid", normalized_uuid)

    return None


async def execute_tool(
    db: AsyncSession,
    action: str,
    order_id: str | None = None,
    customer_id: str | None = None,
    approval_id: str | None = None,
) -> dict[str, Any]:
    """
    Execute a registered tool through the safety boundary.

    High-risk actions require a persisted, approved Approval
    and exact agreement between the approved input parameters
    and the actual execution parameters.
    """

    # 1. Resolve the registered tool.

    tool = get_tool(action)

    if tool is None:
        return {
            "success": False,
            "error": "unknown_action",
            "message": f"Action '{action}' is not registered.",
        }

    # 2. Evaluate the safety policy again.

    safety = evaluate_action(action)

    if safety.decision == ActionDecision.DENY:
        return {
            "success": False,
            "error": "action_denied",
            "risk_level": safety.risk_level.value,
            "message": safety.reason,
        }

    # 3. Verify approval for actions that require it.

    if safety.decision == ActionDecision.REQUIRE_APPROVAL:

        if not approval_id:
            return {
                "success": False,
                "error": "approval_required",
                "message": (
                    "This action requires an approved "
                    "human authorization."
                ),
            }

        approval_uuid = _normalize_uuid(approval_id)

        if approval_uuid is None:
            return {
                "success": False,
                "error": "invalid_approval_id",
                "message": "The approval ID is invalid.",
            }

        context = await get_approval_context(approval_uuid)

        if context is None:
            return {
                "success": False,
                "error": "approval_not_found",
                "message": "The approval record was not found.",
            }

        approval, agent_action = context

        if approval.status != "approved":
            return {
                "success": False,
                "error": "approval_not_granted",
                "message": "The action has not been approved.",
            }

        if agent_action.action_type != action:
            return {
                "success": False,
                "error": "approval_action_mismatch",
                "message": (
                    "The approval does not authorize "
                    "this action."
                ),
            }
            
        if str(approval.agent_action_id) != str(agent_action.id):
             return {
                  "success": False,
                  "error": "approval_action_mismatch",
                  "message": (
                        "The approval is not associated with "
                        "the expected agent action."
                    ),
             }    
        # The approval endpoint must claim the action before execution.
# This blocks repeat calls after the action is completed or failed.

                # The approval endpoint must claim the action before execution.
        # This blocks repeat calls after the action is completed or failed.
        if agent_action.status != "executing":
            return {
                "success": False,
                "error": "action_not_claimed",
                "message": (
                    "The action has not been claimed for execution "
                    "or has already been resolved."
                ),
            }
        # 4. Verify parameters against the persisted approval.

        approved_input = _parse_input_data(
            agent_action.input_data
        )

        if approved_input is None:
            return {
                "success": False,
                "error": "invalid_approved_input",
                "message": (
                    "The saved approval parameters are invalid."
                ),
            }

        approved_customer = _normalize_uuid(
            approved_input.get("customer_id")
        )

        supplied_customer = _normalize_uuid(customer_id)

        if (
            approved_customer is None
            or supplied_customer is None
            or approved_customer != supplied_customer
        ):
            return {
                "success": False,
                "error": "approval_customer_mismatch",
                "message": (
                    "The customer does not match the "
                    "approved operation."
                ),
            }

        # The graph stores the customer-facing order number
        # separately from the internal UUID.
        approved_order_reference = (
            approved_input.get("order_number")
            if approved_input.get("order_number") is not None
            else approved_input.get("order_id")
        )

        approved_order = _normalize_order_reference(
            approved_order_reference
        )

        supplied_order = _normalize_order_reference(
            order_id
        )

        if (
            approved_order is None
            or supplied_order is None
            or approved_order != supplied_order
        ):
            return {
                "success": False,
                "error": "approval_order_mismatch",
                "message": (
                    "The order does not match the "
                    "approved operation."
                ),
            }

    # 5. Validate required tool parameters.

    parameters = {
        "order_id": order_id,
        "customer_id": customer_id,
    }

    missing = [
        parameter
        for parameter in tool.required_parameters
        if parameters.get(parameter) is None
        or parameters.get(parameter) == ""
    ]

    if missing:
        return {
            "success": False,
            "error": "missing_parameters",
            "missing_parameters": missing,
            "message": "Required parameters are missing.",
        }

    # 6. Execute the registered handler.

    try:
        result = await tool.handler(
            db=db,
            order_id=order_id,
            customer_id=customer_id,
        )

        if not isinstance(result, dict):
            logger.error(
                "Tool %s returned an unexpected result type.",
                action,
            )
            return {
                "success": False,
                "error": "invalid_tool_result",
                "message": (
                    "The business operation returned "
                    "an invalid result."
                ),
            }

        return result

    except Exception:
        logger.exception(
            "Tool execution failed for action %s.",
            action,
        )

        return {
            "success": False,
            "error": "tool_execution_failed",
            "message": (
                "The business operation could not be completed."
            ),
        }