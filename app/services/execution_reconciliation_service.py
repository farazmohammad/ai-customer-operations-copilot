import json
import logging

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    AgentAction,
    Order,
    ExecutionReceipt,
)

from app.services.approval_service import (
    get_locked_approval_context,
)

from app.services.execution_recovery_service import (
    assess_interrupted_action,
)

from app.services.execution_receipt_validation_service import (
    validate_cancel_order_receipt,
)


logger = logging.getLogger(__name__)


# ---------------------------------------------------------
# Utility: Parse stored JSON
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
# Utility: Build unsuccessful reconciliation result
# ---------------------------------------------------------

def _failure(
    classification: str,
    message: str,
) -> dict:

    return {
        "success": False,
        "classification": classification,
        "message": message,
        "business_operation_repeated": False,
    }


# ---------------------------------------------------------
# Reconcile an interrupted execution
# ---------------------------------------------------------

async def reconcile_interrupted_action(
    db: AsyncSession,
    action_id: UUID,
    reconciled_by: str,
    reason: str,
) -> dict:
    """
    Resolve an interrupted action using verified
    execution evidence.

    This service never executes business tools.

    Locking order:
        Approval
        AgentAction
        Order
        ExecutionReceipt

    The service owns its database transaction.
    """

    # 1. Validate reconciliation metadata.

    if (
        not isinstance(reconciled_by, str)
        or not reconciled_by.strip()
        or len(reconciled_by.strip()) > 200
    ):

        return _failure(
            "invalid_reconciler",
            "A valid reconciliation operator is required.",
        )

    if (
        not isinstance(reason, str)
        or not reason.strip()
        or len(reason.strip()) > 2000
    ):

        return _failure(
            "invalid_reconciliation_reason",
            "A valid reconciliation reason is required.",
        )

    reconciled_by = reconciled_by.strip()
    reason = reason.strip()

    # 2. Require a dedicated database session.

    if db.in_transaction():

        return _failure(
            "transaction_already_active",
            "Reconciliation requires a dedicated transaction.",
        )

    commit_attempted = False

    try:

        await db.begin()

        # 3. Locate the action without locking it yet.
        #
        # Approval must be locked before AgentAction
        # to preserve our established locking order.

        action = await db.get(
            AgentAction,
            action_id,
        )

        if action is None:

            return _failure(
                "action_not_found",
                "The agent action was not found.",
            )

        audit = _parse_json(action.result_data)

        if audit is None:

            return _failure(
                "invalid_audit_data",
                "Execution audit data is invalid.",
            )

        approval_id = _parse_uuid(
            audit.get("approval_id")
        )

        if approval_id is None:

            return _failure(
                "invalid_approval_reference",
                "The execution approval reference is invalid.",
            )

        # 4. Acquire Approval and AgentAction locks.

        context = await get_locked_approval_context(
            db=db,
            approval_id=approval_id,
        )

        if context is None:

            return _failure(
                "approval_context_not_found",
                "The associated approval context was not found.",
            )

        approval, action = context

        if action.id != action_id:

            return _failure(
                "approval_action_mismatch",
                "The approval belongs to another action.",
            )

        # 5. Handle an already completed action safely.

        if action.status == "completed":

            return {
                "success": True,
                "classification": "already_completed",
                "action_id": str(action.id),
                "action_status": action.status,
                "reconciled": False,
                "business_operation_repeated": False,
            }

        if action.status != "executing":

            return _failure(
                "not_executing",
                "Only executing actions can be reconciled.",
            )

        # 6. Perform the existing recovery assessment.

        assessment = await assess_interrupted_action(
            db=db,
            action=action,
            now=datetime.now(timezone.utc),
        )

        if (
            assessment["classification"]
            != "receipt_verified"
            or assessment["recommendation"]
            != "eligible_for_reconciliation"
        ):

            return _failure(
                assessment["classification"],
                assessment["reason"],
            )

        # 7. Identify the verified order.

        order_id = _parse_uuid(
            assessment["evidence"].get("order_id")
        )

        if order_id is None:

            return _failure(
                "invalid_order_reference",
                "The recovery order reference is invalid.",
            )

        # 8. Lock the associated order.

        order_result = await db.execute(
            select(Order)
            .where(Order.id == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        order = order_result.scalar_one_or_none()

        if order is None:

            return _failure(
                "order_not_found",
                "The associated order was not found.",
            )

        # 9. Lock the execution receipt.

        receipt_result = await db.execute(
            select(ExecutionReceipt)
            .where(
                ExecutionReceipt.agent_action_id
                == action.id
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        receipt = receipt_result.scalar_one_or_none()

        # 10. Revalidate all execution evidence
        #     while holding the necessary locks.

        validation = validate_cancel_order_receipt(
            action=action,
            approval=approval,
            order=order,
            receipt=receipt,
            now=datetime.now(timezone.utc),
        )

        if validation["valid"] is not True:

            return _failure(
                validation["classification"],
                validation["reason"],
            )

        # 11. Retrieve the original execution audit.

        audit = _parse_json(action.result_data)

        if audit is None:

            return _failure(
                "invalid_audit_data",
                "Execution audit data is invalid.",
            )

        reconciled_at = datetime.now(timezone.utc)

        # 12. Preserve the original execution metadata
        #     and add reconciliation evidence.

        final_audit = {
            **audit,
            "execution_status": "completed",
            "tool_result": validation["result"],
            "reconciliation": {
                "method": "verified_execution_receipt",
                "receipt_id": str(receipt.id),
                "reconciled_by": reconciled_by,
                "reason": reason,
                "reconciled_at": reconciled_at.isoformat(),
                "business_operation_repeated": False,
            },
        }

        # 13. Update only the agent action.
        #
        # The order, approval and receipt must remain
        # unchanged.

        action.status = "completed"
        action.completed_at = reconciled_at

        action.result_data = json.dumps(
            final_audit,
            default=str,
        )

        result = {
            "success": True,
            "classification": "reconciled",
            "action_id": str(action.id),
            "action_status": "completed",
            "approval_id": str(approval.id),
            "receipt_id": str(receipt.id),
            "reconciled": True,
            "reconciled_by": reconciled_by,
            "reconciled_at": reconciled_at.isoformat(),
            "business_operation_repeated": False,
        }

        # 14. Commit the audit reconciliation.

        commit_attempted = True

        await db.commit()

        return result

    except Exception:

        logger.exception(
            "Execution reconciliation failed for action %s.",
            action_id,
        )

        if commit_attempted:

            return _failure(
                "reconciliation_outcome_unknown",
                "The reconciliation outcome requires verification.",
            )

        return _failure(
            "reconciliation_failed",
            "The action could not be reconciled.",
        )

    finally:

        # Release any remaining locks and discard
        # uncommitted modifications.

        if db.in_transaction():

            await db.rollback()