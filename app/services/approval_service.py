from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.session import SessionLocal


# -------------------------------------------------------------------
# CREATE APPROVAL
# -------------------------------------------------------------------

async def create_approval(
    agent_action_id: UUID,
    reason: str,
) -> Approval:
    """
    Create a pending approval for an AgentAction.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Approval)
            .where(
                Approval.agent_action_id == agent_action_id,
                Approval.status == "pending",
            )
            .limit(1)
        )

        existing = result.scalar_one_or_none()

        if existing is not None:
            return existing

        approval = Approval(
            agent_action_id=agent_action_id,
            status="pending",
            reason=reason,
        )

        db.add(approval)

        await db.commit()
        await db.refresh(approval)

        return approval


# -------------------------------------------------------------------
# GET APPROVAL
# -------------------------------------------------------------------

async def get_approval(
    approval_id: UUID,
) -> Approval | None:
    """
    Retrieve one approval by ID.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Approval)
            .where(
                Approval.id == approval_id
            )
        )

        return result.scalar_one_or_none()


# -------------------------------------------------------------------
# GET APPROVAL CONTEXT
# -------------------------------------------------------------------

async def get_approval_context(
    approval_id: UUID,
):
    """
    Retrieve:

        Approval
        +
        AgentAction

    for a given approval.
    """

    async with SessionLocal() as db:

        approval_result = await db.execute(
            select(Approval)
            .where(
                Approval.id == approval_id
            )
        )

        approval = approval_result.scalar_one_or_none()

        if approval is None:
            return None

        action_result = await db.execute(
            select(AgentAction)
            .where(
                AgentAction.id
                == approval.agent_action_id
            )
        )

        agent_action = action_result.scalar_one_or_none()

        if agent_action is None:
            return None

        return approval, agent_action
# -------------------------------------------------------------------
# GET LOCKED APPROVAL CONTEXT
# -------------------------------------------------------------------

async def get_locked_approval_context(
    db: AsyncSession,
    approval_id: UUID,
) -> tuple[Approval, AgentAction] | None:
    """
    Retrieve and lock the Approval and AgentAction
    inside the caller's database transaction.

    Locking order:
        1. Approval
        2. AgentAction

    The caller owns the transaction and is responsible
    for committing or rolling back.
    """

    approval_result = await db.execute(
        select(Approval)
        .where(
            Approval.id == approval_id
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    approval = approval_result.scalar_one_or_none()

    if approval is None:
        return None

    action_result = await db.execute(
        select(AgentAction)
        .where(
            AgentAction.id == approval.agent_action_id
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    agent_action = action_result.scalar_one_or_none()

    if agent_action is None:
        return None

    return approval, agent_action

# -------------------------------------------------------------------
# GET LATEST PENDING APPROVAL FOR CONVERSATION
# -------------------------------------------------------------------

async def get_latest_pending_approval_for_conversation(
    conversation_id: UUID,
    action_type: str | None = None,
):
    """
    Retrieve the newest pending approval belonging to
    a specific conversation.

    This is used by /chat after LangGraph creates an approval
    and interrupts the workflow.
    """

    async with SessionLocal() as db:

        query = (
            select(
                Approval,
                AgentAction,
            )
            .join(
                AgentAction,
                Approval.agent_action_id
                == AgentAction.id,
            )
            .where(
                AgentAction.conversation_id
                == conversation_id,
                Approval.status == "pending",
            )
        )

        if action_type is not None:

            query = query.where(
                AgentAction.action_type
                == action_type
            )

        query = (
            query
            .order_by(
                Approval.created_at.desc()
            )
            .limit(1)
        )

        result = await db.execute(query)

        row = result.first()

        if row is None:
            return None

        approval, agent_action = row

        return approval, agent_action


# -------------------------------------------------------------------
# GET PENDING APPROVAL FOR ACTION
# -------------------------------------------------------------------

async def get_pending_approval_for_action(
    agent_action_id: UUID,
) -> Approval | None:
    """
    Retrieve the pending approval belonging to
    an AgentAction.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Approval)
            .where(
                Approval.agent_action_id
                == agent_action_id,
                Approval.status == "pending",
            )
            .limit(1)
        )

        return result.scalar_one_or_none()


# -------------------------------------------------------------------
# APPROVE REQUEST
# -------------------------------------------------------------------

async def approve_request(
    approval_id: UUID,
    approved_by: str,
    reason: str | None = None,
) -> Approval | None:
    """
    Approve a pending approval request.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Approval)
            .where(
                Approval.id == approval_id
            )
        )

        approval = result.scalar_one_or_none()

        if approval is None:
            return None

        if approval.status != "pending":
            return approval

        approval.status = "approved"
        approval.approved_by = approved_by
        approval.resolved_at = datetime.utcnow()

        if reason:
            approval.reason = reason

        await db.commit()
        await db.refresh(approval)

        return approval


# -------------------------------------------------------------------
# REJECT REQUEST
# -------------------------------------------------------------------

async def reject_request(
    approval_id: UUID,
    rejected_by: str,
    reason: str,
) -> Approval | None:
    """
    Reject a pending approval request.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Approval)
            .where(
                Approval.id == approval_id
            )
        )

        approval = result.scalar_one_or_none()

        if approval is None:
            return None

        if approval.status != "pending":
            return approval

        approval.status = "rejected"
        approval.approved_by = rejected_by
        approval.reason = reason
        approval.resolved_at = datetime.utcnow()

        await db.commit()
        await db.refresh(approval)

        return approval


# -------------------------------------------------------------------
# GET PENDING APPROVALS
# -------------------------------------------------------------------

async def get_pending_approvals(
    limit: int = 20,
) -> list[Approval]:
    """
    Return the newest pending approval requests.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Approval)
            .where(
                Approval.status == "pending"
            )
            .order_by(
                Approval.created_at.desc()
            )
            .limit(limit)
        )

        return list(
            result.scalars().all()
        )