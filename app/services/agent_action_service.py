import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import select

from app.database.models.agent_action import AgentAction
from app.database.session import SessionLocal


def _serialize_data(
    data: dict | None,
) -> str | None:
    """
    Convert a Python dictionary into JSON text
    for database storage.
    """

    if data is None:
        return None

    return json.dumps(
        data,
        default=str,
    )


def _parse_data(
    data: str | None,
) -> dict | None:
    """
    Convert stored JSON text back into a Python dictionary.
    """

    if data is None:
        return None

    try:
        parsed = json.loads(data)

        if isinstance(parsed, dict):
            return parsed

        return {"value": parsed}

    except (json.JSONDecodeError, TypeError):
        return {"value": data}


def _merge_result_data(
    existing_data: str | None,
    new_data: dict,
    execution_status: str,
) -> str:
    """
    Preserve existing audit metadata while recording
    the latest execution outcome.
    """

    existing = _parse_data(existing_data) or {}

    merged = {
        **existing,
        **new_data,
    }

    protected_fields = (
        "execution_started_at",
        "approval_id",
        "approved_by",
        "approver_comment",
        "original_approval_reason",
    )

    # Preserve trusted audit metadata.
    # Incoming tool results cannot modify or introduce it.
    for field in protected_fields:
        if field in existing:
            merged[field] = existing[field]
        else:
            merged.pop(field, None)

    # The backend controls the final execution status.
    merged["execution_status"] = execution_status

    return json.dumps(
        merged,
        default=str,
    )


async def create_agent_action(
    conversation_id: UUID,
    action_type: str,
    risk_level: str,
    input_data: dict,
) -> AgentAction:
    """
    Create an audit record before an agent action is executed.
    """

    async with SessionLocal() as db:

        action = AgentAction(
            conversation_id=conversation_id,
            action_type=action_type,
            risk_level=risk_level,
            status="pending",
            input_data=_serialize_data(input_data) or "{}",
        )

        db.add(action)

        await db.commit()
        await db.refresh(action)

        return action


async def get_agent_action(
    action_id: UUID,
) -> AgentAction | None:
    """
    Retrieve one agent action by its ID.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(AgentAction).where(
                AgentAction.id == action_id
            )
        )

        return result.scalar_one_or_none()


async def get_conversation_agent_actions(
    conversation_id: UUID,
    limit: int = 20,
) -> list[AgentAction]:
    """
    Retrieve recent agent actions for a conversation.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(AgentAction)
            .where(
                AgentAction.conversation_id
                == conversation_id
            )
            .order_by(
                AgentAction.created_at.desc()
            )
            .limit(limit)
        )

        return list(
            result.scalars().all()
        )


async def complete_agent_action(
    action_id: UUID,
    result_data: dict,
) -> AgentAction:
    """
    Mark an agent action as completed while preserving
    existing execution audit metadata.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(AgentAction).where(
                AgentAction.id == action_id
            )
        )

        action = result.scalar_one_or_none()

        if action is None:
            raise ValueError(
                "Agent action was not found."
            )

        action.status = "completed"

        action.result_data = _merge_result_data(
            existing_data=action.result_data,
            new_data=result_data,
            execution_status="completed",
        )

        action.completed_at = datetime.utcnow()

        await db.commit()
        await db.refresh(action)

        return action


async def fail_agent_action(
    action_id: UUID,
    result_data: dict,
) -> AgentAction:
    """
    Mark an agent action as failed or blocked while
    preserving existing execution audit metadata.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(AgentAction).where(
                AgentAction.id == action_id
            )
        )

        action = result.scalar_one_or_none()

        if action is None:
            raise ValueError(
                "Agent action was not found."
            )

        action.status = "failed"

        action.result_data = _merge_result_data(
            existing_data=action.result_data,
            new_data=result_data,
            execution_status="failed",
        )

        action.completed_at = datetime.utcnow()

        await db.commit()
        await db.refresh(action)

        return action


async def update_agent_action(
    action_id: UUID,
    status: str | None = None,
    result_data: dict | None = None,
) -> AgentAction:
    """
    Update an existing agent action.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(AgentAction).where(
                AgentAction.id == action_id
            )
        )

        action = result.scalar_one_or_none()

        if action is None:
            raise ValueError(
                "Agent action was not found."
            )

        if status is not None:
            action.status = status

        if result_data is not None:
            action.result_data = (
                _serialize_data(result_data)
            )

        if status in {
            "completed",
            "failed",
            "cancelled",
            "rejected",
        }:
            action.completed_at = datetime.utcnow()

        await db.commit()
        await db.refresh(action)

        return action


async def get_interrupted_agent_actions(
    limit: int = 50,
) -> list[AgentAction]:
    """
    Find actions that may have been interrupted during execution.

    This function only reads records. It does not retry tools
    or change business data.
    """

    if limit < 1 or limit > 100:
        raise ValueError(
            "limit must be between 1 and 100."
        )

    async with SessionLocal() as db:

        result = await db.execute(
            select(AgentAction)
            .where(
                AgentAction.status == "executing"
            )
            .order_by(
                AgentAction.created_at.asc()
            )
            .limit(limit)
        )

        return list(result.scalars().all())
