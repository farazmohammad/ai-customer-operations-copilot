import json

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

from app.database.models import (
    AgentAction,
    Approval,
    Order,
)
from app.services.execution_receipt_service import (
    get_execution_receipt,
)

from app.services.execution_receipt_validation_service import (
    validate_cancel_order_receipt,
)


STALE_AFTER_MINUTES = 15
DEFAULT_RECOVERY_LIMIT = 50


# ---------------------------------------------------------
# Utility: Parse stored JSON
# ---------------------------------------------------------

def _parse_json(value):

    if isinstance(value, dict):
        return value

    if not value:
        return None

    try:
        data = json.loads(value)

        if isinstance(data, dict):
            return data

        return None

    except (json.JSONDecodeError, TypeError):
        return None


# ---------------------------------------------------------
# Utility: Parse UUID
# ---------------------------------------------------------

def _parse_uuid(value):

    try:
        return UUID(str(value))

    except (ValueError, TypeError, AttributeError):
        return None


# ---------------------------------------------------------
# Utility: Parse execution timestamp
# ---------------------------------------------------------

def parse_execution_start(result_data):

    audit = _parse_json(result_data)

    if audit is None:
        return None

    value = audit.get("execution_started_at")

    if not isinstance(value, str):
        return None

    try:
        started_at = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

    except ValueError:
        return None

    if started_at.tzinfo is None:
        started_at = started_at.replace(
            tzinfo=timezone.utc
        )

    return started_at.astimezone(timezone.utc)


# ---------------------------------------------------------
# Utility: Build recovery assessment
# ---------------------------------------------------------

def _assessment(
    action,
    classification,
    recommendation,
    reason,
    evidence=None,
):

    return {
        "action_id": str(action.id),
        "action_type": action.action_type,
        "action_status": action.status,
        "classification": classification,
        "recommendation": recommendation,
        "reason": reason,
        "evidence": evidence or {},
        "automatic_retry_allowed": False,
        "automatic_resolution_allowed": False,
    }


# ---------------------------------------------------------
# Assess interrupted order cancellation
# ---------------------------------------------------------

async def assess_cancel_order(
    db,
    action,
    parameters,
    approval,
    now,
):
    """
    Assess an interrupted cancellation using persisted
    execution evidence.

    This function is strictly read-only.
    """

    # 1. Validate the approved customer.

    customer_id = _parse_uuid(
        parameters.get("customer_id")
    )

    if customer_id is None:

        return _assessment(
            action=action,
            classification="invalid_customer",
            recommendation="manual_review",
            reason="Stored customer ID is invalid.",
        )

    # 2. Resolve the approved order reference.

    order_reference = (
        parameters.get("order_number")
        if parameters.get("order_number") is not None
        else parameters.get("order_id")
    )

    if order_reference is None:

        return _assessment(
            action=action,
            classification="invalid_order_reference",
            recommendation="manual_review",
            reason="Stored order reference is missing.",
        )

    value = str(order_reference).strip()

    if value.startswith("#"):
        value = value[1:].strip()

    # 3. Support customer-facing order numbers.

    if value.isascii() and value.isdigit():

        if len(value) > 10:

            return _assessment(
                action=action,
                classification="invalid_order_reference",
                recommendation="manual_review",
                reason="Order number is outside the valid range.",
            )

        order_number = int(value)

        if not 1 <= order_number <= 2147483647:

            return _assessment(
                action=action,
                classification="invalid_order_reference",
                recommendation="manual_review",
                reason="Order number is outside the valid range.",
            )

        query = select(Order).where(
            Order.order_number == order_number,
            Order.customer_id == customer_id,
        )

    # 4. Support UUID-based order references.

    else:

        order_id = _parse_uuid(value)

        if order_id is None:

            return _assessment(
                action=action,
                classification="invalid_order_reference",
                recommendation="manual_review",
                reason="Stored order reference is invalid.",
            )

        query = select(Order).where(
            Order.id == order_id,
            Order.customer_id == customer_id,
        )

    # 5. Retrieve the approved customer's order.

    result = await db.execute(
        query.execution_options(
            populate_existing=True
        )
    )

    order = result.scalar_one_or_none()

    if order is None:

        return _assessment(
            action=action,
            classification="order_not_found",
            recommendation="manual_review",
            reason=(
                "No matching order was found "
                "for the stored customer."
            ),
        )

    # 6. Collect observed business evidence.

    evidence = {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "customer_id": str(order.customer_id),
        "observed_order_status": order.status,
    }

    # 7. Retrieve persisted execution receipt.

    receipt = await get_execution_receipt(
        db=db,
        agent_action_id=action.id,
    )

    evidence["receipt_found"] = receipt is not None

    if receipt is not None:

        evidence["receipt_id"] = str(receipt.id)

    # 8. Validate execution evidence.

    validation = validate_cancel_order_receipt(
        action=action,
        approval=approval,
        order=order,
        receipt=receipt,
        now=now,
    )

    # 9. Invalid or missing receipt requires manual review.

    if validation["valid"] is not True:

        return _assessment(
            action=action,
            classification=validation["classification"],
            recommendation="manual_review",
            reason=validation["reason"],
            evidence=evidence,
        )

    # 10. Merge verified execution evidence.

    evidence.update(
        validation["evidence"]
    )

    # 11. Recommend controlled reconciliation.
    # No database changes are performed here.

    return _assessment(
        action=action,
        classification="receipt_verified",
        recommendation="eligible_for_reconciliation",
        reason=validation["reason"],
        evidence=evidence,
    )


# ---------------------------------------------------------
# Assess an individual interrupted action
# ---------------------------------------------------------

async def assess_interrupted_action(
    db,
    action,
    now=None,
):

    if now is None:
        now = datetime.now(timezone.utc)

    elif now.tzinfo is None:
        raise ValueError(
            "Recovery assessment requires a timezone-aware datetime."
        )

    now = now.astimezone(timezone.utc)

    # Only executing actions are recovery candidates.

    if action.status != "executing":

        return _assessment(
            action=action,
            classification="not_executing",
            recommendation="no_action",
            reason="Action is not currently executing.",
        )

    # Validate stored audit data.

    audit = _parse_json(action.result_data)

    if audit is None:

        return _assessment(
            action=action,
            classification="invalid_audit_data",
            recommendation="manual_review",
            reason="Execution audit data is missing or invalid.",
        )

    # Validate execution timestamp.

    started_at = parse_execution_start(audit)

    if started_at is None:

        return _assessment(
            action=action,
            classification="invalid_execution_timestamp",
            recommendation="manual_review",
            reason="Execution timestamp is missing or invalid.",
        )

    age_minutes = (
        now - started_at
    ).total_seconds() / 60

    # Future timestamps require investigation.

    if age_minutes < 0:

        return _assessment(
            action=action,
            classification="future_execution_timestamp",
            recommendation="manual_review",
            reason="Execution timestamp is in the future.",
            evidence={
                "execution_started_at": started_at.isoformat(),
                "age_minutes": round(age_minutes, 2),
            },
        )

    # Do not interfere with recent executions.

    if age_minutes < STALE_AFTER_MINUTES:

        return _assessment(
            action=action,
            classification="recent_execution",
            recommendation="leave_unchanged",
            reason="Action may still be executing normally.",
            evidence={
                "execution_started_at": started_at.isoformat(),
                "age_minutes": round(age_minutes, 2),
            },
        )

    # Validate execution claim.

    if (
        audit.get("execution_status") != "claimed"
        or action.completed_at is not None
    ):

        return _assessment(
            action=action,
            classification="invalid_execution_claim",
            recommendation="manual_review",
            reason="Execution claim metadata is inconsistent.",
        )

    # Validate approval ID.

    approval_id = _parse_uuid(
        audit.get("approval_id")
    )

    if approval_id is None:

        return _assessment(
            action=action,
            classification="invalid_approval_reference",
            recommendation="manual_review",
            reason="Stored approval ID is missing or invalid.",
        )

    # Retrieve approval record.

    approval = await db.get(
        Approval,
        approval_id,
    )

    if approval is None:

        return _assessment(
            action=action,
            classification="approval_not_found",
            recommendation="manual_review",
            reason="Associated approval record was not found.",
        )

    # Verify approval belongs to this action.

    if approval.agent_action_id != action.id:

        return _assessment(
            action=action,
            classification="approval_action_mismatch",
            recommendation="manual_review",
            reason="Approval belongs to a different agent action.",
        )

    # Verify human authorization.

    if approval.status != "approved":

        return _assessment(
            action=action,
            classification="approval_not_granted",
            recommendation="manual_review",
            reason="Associated approval is not approved.",
        )

    if (
        not approval.approved_by
        or approval.resolved_at is None
        or audit.get("approved_by") != approval.approved_by
        or audit.get("original_approval_reason") != approval.reason
    ):

        return _assessment(
            action=action,
            classification="approval_metadata_mismatch",
            recommendation="manual_review",
            reason="Stored authorization metadata is inconsistent.",
        )

    # Parse original action parameters.

    parameters = _parse_json(
        action.input_data
    )

    if parameters is None:

        return _assessment(
            action=action,
            classification="invalid_action_parameters",
            recommendation="manual_review",
            reason="Stored action parameters are missing or invalid.",
        )

    # Dispatch to action-specific assessment logic.

    if action.action_type == "cancel_order":

        assessment = await assess_cancel_order(
            db=db,
            action=action,
            parameters=parameters,
            approval=approval,
            now=now,
        )

    else:

        assessment = _assessment(
            action=action,
            classification="unsupported_action",
            recommendation="manual_review",
            reason=(
                "No recovery assessment is implemented "
                "for this action type."
            ),
        )

    # Attach common recovery evidence.

    assessment["evidence"].update({
        "approval_id": str(approval.id),
        "approval_status": approval.status,
        "execution_started_at": started_at.isoformat(),
        "age_minutes": round(age_minutes, 2),
    })

    return assessment


# ---------------------------------------------------------
# Retrieve and assess recovery candidates
# ---------------------------------------------------------

async def get_recovery_candidates(
    db,
    limit=DEFAULT_RECOVERY_LIMIT,
    now=None,
):

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or not 1 <= limit <= 500
    ):
        raise ValueError(
            "Recovery limit must be between 1 and 500."
        )

    if now is None:
        now = datetime.now(timezone.utc)

    result = await db.execute(
        select(AgentAction)
        .where(
            AgentAction.status == "executing"
        )
        .order_by(
            AgentAction.created_at.asc(),
            AgentAction.id.asc(),
        )
        .limit(limit)
    )

    actions = list(
        result.scalars().all()
    )

    assessments = []

    for action in actions:

        assessment = await assess_interrupted_action(
            db=db,
            action=action,
            now=now,
        )

        assessments.append(assessment)

    return assessments