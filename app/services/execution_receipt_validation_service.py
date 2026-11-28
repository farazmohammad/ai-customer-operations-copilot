import json

from datetime import datetime, timezone
from uuid import UUID

from app.database.models import (
    AgentAction,
    Approval,
    Order,
    ExecutionReceipt,
)


CANCELLABLE_STATUSES = (
    "pending",
    "confirmed",
    "processing",
)


# ---------------------------------------------------------
# Utility: Parse JSON object
# ---------------------------------------------------------

def _parse_json(value) -> dict | None:

    if isinstance(value, dict):
        return value

    if not isinstance(value, str):
        return None

    try:
        data = json.loads(value)

    except (json.JSONDecodeError, TypeError):
        return None

    return data if isinstance(data, dict) else None


# ---------------------------------------------------------
# Utility: Parse UUID
# ---------------------------------------------------------

def _parse_uuid(value) -> UUID | None:

    try:
        return UUID(str(value))

    except (ValueError, TypeError, AttributeError):
        return None


# ---------------------------------------------------------
# Utility: Parse UTC timestamp
# ---------------------------------------------------------

def _parse_timestamp(value) -> datetime | None:

    if isinstance(value, str):

        try:
            value = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

        except ValueError:
            return None

    if not isinstance(value, datetime):
        return None

    if value.tzinfo is None:
        return None

    return value.astimezone(timezone.utc)


# ---------------------------------------------------------
# Utility: Build validation failure
# ---------------------------------------------------------

def _invalid(
    classification: str,
    reason: str,
) -> dict:

    return {
        "valid": False,
        "classification": classification,
        "reason": reason,
        "result": None,
    }


# ---------------------------------------------------------
# Validate cancellation execution receipt
# ---------------------------------------------------------

def validate_cancel_order_receipt(
    action: AgentAction,
    approval: Approval,
    order: Order,
    receipt: ExecutionReceipt | None,
    now: datetime | None = None,
) -> dict:
    """
    Validate persisted evidence of a committed cancellation.

    This function performs no database queries,
    mutations, commits or business operations.

    Callers are responsible for retrieving records
    and acquiring locks when necessary.
    """

    # 1. Establish validation time.

    if now is None:
        now = datetime.now(timezone.utc)

    elif now.tzinfo is None:
        raise ValueError(
            "Receipt validation requires a timezone-aware datetime."
        )

    now = now.astimezone(timezone.utc)

    # 2. Verify receipt existence.

    if receipt is None:

        return _invalid(
            "receipt_missing",
            "No execution receipt was found.",
        )

    # 3. Verify execution context.

    if (
        action.action_type != "cancel_order"
        or action.status != "executing"
        or action.completed_at is not None
        or approval.status != "approved"
        or approval.agent_action_id != action.id
        or not approval.approved_by
        or approval.resolved_at is None
    ):

        return _invalid(
            "invalid_execution_context",
            "The approval or execution context is inconsistent.",
        )

    # 4. Validate original execution claim.

    audit = _parse_json(action.result_data)

    if (
        audit is None
        or audit.get("execution_status") != "claimed"
        or _parse_uuid(audit.get("approval_id")) != approval.id
        or audit.get("approved_by") != approval.approved_by
        or audit.get("original_approval_reason") != approval.reason
    ):

        return _invalid(
            "invalid_execution_claim",
            "The original execution claim is inconsistent.",
        )

    # 5. Validate original approved parameters.

    parameters = _parse_json(action.input_data)

    if parameters is None:

        return _invalid(
            "invalid_action_parameters",
            "Stored action parameters are invalid.",
        )

    approved_customer = _parse_uuid(
        parameters.get("customer_id")
    )

    if (
        approved_customer is None
        or approved_customer != order.customer_id
    ):

        return _invalid(
            "receipt_context_mismatch",
            "The order does not belong to the approved customer.",
        )

    # 6. Verify the original order reference.

    order_reference = (
        parameters.get("order_number")
        if parameters.get("order_number") is not None
        else parameters.get("order_id")
    )

    value = str(order_reference).strip()

    if value.startswith("#"):
        value = value[1:].strip()

    if value.isascii() and value.isdigit():

        reference_matches = (
            len(value) <= 10
            and int(value) == order.order_number
            and 1 <= int(value) <= 2147483647
        )

    else:

        reference_matches = (
            _parse_uuid(value) == order.id
        )

    if not reference_matches:

        return _invalid(
            "receipt_context_mismatch",
            "The order does not match the approved reference.",
        )

    # 7. Validate receipt identifiers.

    if (
        receipt.agent_action_id != action.id
        or receipt.approval_id != approval.id
        or receipt.action_type != action.action_type
        or receipt.customer_id != approved_customer
        or receipt.resource_id != order.id
    ):

        return _invalid(
            "receipt_context_mismatch",
            "Execution receipt identifiers do not match "
            "the approved operation.",
        )

    # 8. Validate token consumption.

    consumed_at = _parse_timestamp(
        audit.get("execution_token_consumed_at")
    )

    if (
        consumed_at is None
        or "execution_token_hash" in audit
        or "execution_token" in audit
    ):

        return _invalid(
            "invalid_token_state",
            "Execution token consumption could not be verified.",
        )

    # 9. Validate timestamp consistency.

    started_at = _parse_timestamp(
        audit.get("execution_started_at")
    )

    receipt_created_at = _parse_timestamp(
        receipt.created_at
    )

    approved_at = _parse_timestamp(
        approval.resolved_at
    )

    if (
        started_at is None
        or receipt_created_at is None
        or approved_at is None
    ):

        return _invalid(
            "invalid_receipt_timestamp",
            "Execution evidence contains invalid timestamps.",
        )

    if not (
        approved_at
        <= started_at
        <= consumed_at
        <= receipt_created_at
        <= now
    ):

        return _invalid(
            "invalid_receipt_timestamp",
            "Execution timestamps are not in the expected order.",
        )

    # 10. Validate stored execution result.

    result = _parse_json(
        receipt.result_data
    )

    if (
        result is None
        or result.get("success") is not True
        or result.get("order_id") != str(order.id)
        or type(result.get("order_number")) is not int
        or result.get("order_number") != order.order_number
        or result.get("status") != "cancelled"
        or result.get("previous_status")
        not in CANCELLABLE_STATUSES
    ):

        return _invalid(
            "invalid_receipt_result",
            "The stored receipt result is invalid "
            "or inconsistent with the operation.",
        )

    # 11. Validate current business state.

    if order.status != "cancelled":

        return _invalid(
            "receipt_business_state_mismatch",
            "The receipt records a cancellation, but the "
            "current order status is inconsistent.",
        )

    # 12. All required checks passed.

    return {
        "valid": True,
        "classification": "receipt_verified",
        "reason": (
            "The execution receipt matches the approved "
            "operation and committed business evidence."
        ),
        "result": result,
        "evidence": {
            "receipt_id": str(receipt.id),
            "agent_action_id": str(action.id),
            "approval_id": str(approval.id),
            "customer_id": str(approved_customer),
            "order_id": str(order.id),
            "order_number": order.order_number,
            "receipt_created_at": receipt_created_at.isoformat(),
            "execution_token_consumed_at": consumed_at.isoformat(),
            "observed_order_status": order.status,
        },
    }