import json
import logging
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.security import ActionDecision
from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.session import SessionLocal

from app.schemas.approval import (
    ApprovalActionRequest,
    ApprovalRejectRequest,
    ApprovalResponse,
)

from app.services.agent_action_service import (
    complete_agent_action,
    fail_agent_action,
)

from app.services.approval_service import (
    get_approval,
    get_pending_approvals,
)

from app.services.safety_service import evaluate_action
from app.services.tool_executor import execute_tool
from app.services.tool_registry import get_tool


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/approvals",
    tags=["Approvals"],
)


# -------------------------------------------------------------------
# HELPERS
# -------------------------------------------------------------------

def _parse_input_data(value) -> dict:
    """Decode the persisted AgentAction input."""

    if isinstance(value, dict):
        return value

    if not isinstance(value, str):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saved action parameters are missing.",
        )

    try:
        data = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saved action parameters are invalid.",
        )

    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saved action parameters must be an object.",
        )

    return data


def _approval_payload(approval) -> dict:
    """Return a response-safe approval representation."""

    return {
        "id": str(approval.id),
        "agent_action_id": str(approval.agent_action_id),
        "status": approval.status,
        "reason": approval.reason,
        "approved_by": approval.approved_by,
        "created_at": approval.created_at,
        "resolved_at": approval.resolved_at,
    }


# -------------------------------------------------------------------
# GET PENDING APPROVALS
# -------------------------------------------------------------------

@router.get(
    "/pending",
    response_model=list[ApprovalResponse],
)
async def list_pending_approvals(
    limit: int = 20,
):
    if limit < 1 or limit > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="limit must be between 1 and 100",
        )

    return await get_pending_approvals(limit=limit)


# -------------------------------------------------------------------
# GET ONE APPROVAL
# -------------------------------------------------------------------

@router.get(
    "/{approval_id}",
    response_model=ApprovalResponse,
)
async def get_approval_by_id(
    approval_id: UUID,
):
    approval = await get_approval(approval_id)

    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        )

    return approval


# -------------------------------------------------------------------
# APPROVE AND EXECUTE
# -------------------------------------------------------------------

@router.post("/{approval_id}/approve")
async def approve_approval(
    approval_id: UUID,
    request: ApprovalActionRequest,
):
    """
    Atomically claim and authorize a pending action, then
    execute its persisted parameters through execute_tool().

    The original approval reason is preserved.
    The approver's comment is stored with the execution audit.
    """

    # ---------------------------------------------------------------
    # 1. Atomically claim the approval and AgentAction
    # ---------------------------------------------------------------

    async with SessionLocal() as db:

        async with db.begin():

            approval_result = await db.execute(
                select(Approval)
                .where(Approval.id == approval_id)
                .with_for_update()
            )

            approval = approval_result.scalar_one_or_none()

            if approval is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Approval request not found.",
                )

            if approval.status != "pending":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Approval is already resolved: "
                        f"{approval.status}."
                    ),
                )

            action_result = await db.execute(
                select(AgentAction)
                .where(
                    AgentAction.id == approval.agent_action_id
                )
                .with_for_update()
            )

            agent_action = action_result.scalar_one_or_none()

            if agent_action is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The associated agent action was not found.",
                )

            if agent_action.status != "pending":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "The associated action has already been "
                        "claimed or resolved."
                    ),
                )

            # Read persisted parameters, never replacement parameters
            # supplied by the approval request.

            action = agent_action.action_type

            input_data = _parse_input_data(
                agent_action.input_data
            )

            customer_id = input_data.get("customer_id")

            order_number = input_data.get("order_number")
            saved_order_id = input_data.get("order_id")

            order_reference = (
                str(order_number)
                if order_number is not None
                else saved_order_id
            )

            tool = get_tool(action)

            if tool is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The approved action is not registered.",
                )

            if not customer_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The approved action has no customer ID.",
                )

            missing = [
                parameter
                for parameter in tool.required_parameters
                if (
                    parameter == "customer_id"
                    and not customer_id
                ) or (
                    parameter == "order_id"
                    and (
                        order_reference is None
                        or order_reference == ""
                    )
                )
            ]

            if missing:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "message": (
                            "The saved action is missing "
                            "required parameters."
                        ),
                        "missing_parameters": missing,
                    },
                )

            # -------------------------------------------------------
            # Re-evaluate safety while holding the claim transaction
            # -------------------------------------------------------

            safety = evaluate_action(action)

            if safety.decision == ActionDecision.DENY:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Current safety policy denies this action."
                    ),
                )

            if (
                safety.decision
                != ActionDecision.REQUIRE_APPROVAL
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "The action's safety classification changed. "
                        "Review it before execution."
                    ),
                )

            # Preserve the original approval reason.
            original_reason = approval.reason

            # Mark the human authorization.
            approval.status = "approved"
            approval.approved_by = request.approved_by
            approval.resolved_at = datetime.utcnow()

            agent_action.status = "executing"
            agent_action.execution_started_at = datetime.utcnow()

            agent_action.result_data = json.dumps(
                {
                    "execution_status": "claimed",
                    "execution_started_at": datetime.utcnow().isoformat() + "Z",
                    "approval_id": str(approval.id),
                    "approved_by": request.approved_by,
                    "approver_comment": request.reason,
                    "original_approval_reason": original_reason,
                },
                default=str,
            )

            # Capture IDs and response data before leaving the session.
            action_id = agent_action.id
            action_type = agent_action.action_type

            approval_data = _approval_payload(approval)

        # The transaction commits here. Both row locks are released.
        # A concurrent request can no longer claim this pending action.

    # ---------------------------------------------------------------
    # 2. Execute through the controlled tool executor
    # ---------------------------------------------------------------

    try:
        async with SessionLocal() as db:
            tool_result = await execute_tool(
                db=db,
                action=action_type,
                order_id=order_reference,
                customer_id=str(customer_id),
                approval_id=str(approval_id),
            )

    except Exception:
        logger.exception(
            "Approval execution failed unexpectedly: %s",
            approval_id,
        )

        tool_result = {
            "success": False,
            "error": "execution_error",
            "message": (
                "The approved operation could not be completed."
            ),
        }

    # ---------------------------------------------------------------
    # 3. Persist the actual execution outcome
    # ---------------------------------------------------------------

    audit_result = {
        "approval_id": str(approval_id),
        "approved_by": request.approved_by,
        "approver_comment": request.reason,
        "original_approval_reason": original_reason,
        "tool_result": tool_result,
    }

    if tool_result.get("success") is True:

        await complete_agent_action(
            action_id=action_id,
            result_data=audit_result,
        )

        execution_status = "completed"

    else:

        await fail_agent_action(
            action_id=action_id,
            result_data=audit_result,
        )

        execution_status = "failed"

    # ---------------------------------------------------------------
    # 4. Return authorization and execution as distinct results
    # ---------------------------------------------------------------

    return {
        "success": tool_result.get("success") is True,
        "approval": {
            **approval_data,
            "approver_comment": request.reason,
        },
        "agent_action": {
            "id": str(action_id),
            "action_type": action_type,
            "status": execution_status,
        },
        "tool_result": tool_result,
    }


# -------------------------------------------------------------------
# REJECT
# -------------------------------------------------------------------

@router.post("/{approval_id}/reject")
async def reject_approval(
    approval_id: UUID,
    request: ApprovalRejectRequest,
):
    """
    Atomically reject a pending approval and its AgentAction.

    No business tool is executed.
    The original approval reason remains unchanged.
    """

    async with SessionLocal() as db:

        async with db.begin():

            approval_result = await db.execute(
                select(Approval)
                .where(Approval.id == approval_id)
                .with_for_update()
            )

            approval = approval_result.scalar_one_or_none()

            if approval is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Approval request not found.",
                )

            if approval.status != "pending":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Approval is already resolved: "
                        f"{approval.status}."
                    ),
                )

            action_result = await db.execute(
                select(AgentAction)
                .where(
                    AgentAction.id == approval.agent_action_id
                )
                .with_for_update()
            )

            agent_action = action_result.scalar_one_or_none()

            if agent_action is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The associated agent action was not found.",
                )

            if agent_action.status != "pending":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "The associated action has already been "
                        "claimed or resolved."
                    ),
                )

            # Preserve approval.reason: it describes the original request.
            approval.status = "rejected"

            # Compatibility with the existing schema, which has
            # approved_by but does not have a rejected_by field.
            approval.approved_by = request.rejected_by
            approval.resolved_at = datetime.utcnow()

            agent_action.status = "rejected"
            agent_action.completed_at = datetime.utcnow()

            agent_action.result_data = json.dumps(
                {
                    "execution_status": "rejected",
                    "rejected_by": request.rejected_by,
                    "rejection_comment": request.reason,
                    "original_approval_reason": approval.reason,
                },
                default=str,
            )

            response = _approval_payload(approval)
            response["rejection_comment"] = request.reason

        return response