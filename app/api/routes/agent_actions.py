import json

from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Response,
    status,
)

from app.api.auth_dependencies.permissions import AdminUser

from app.schemas.agent_action import AgentActionResponse

from app.services.agent_action_service import get_agent_action


router = APIRouter(
    prefix="/agent-actions",
    tags=["Agent Actions"],
)


# Expose only explicitly approved audit metadata.
# Never return execution tokens or token hashes.

SAFE_RESULT_FIELDS = frozenset({
    "execution_status",
    "execution_started_at",
    "execution_token_consumed_at",
    "approval_id",
    "approved_by",
    "approver_comment",
    "original_approval_reason",
    "rejected_by",
    "rejection_comment",
})


SAFE_INPUT_FIELDS = frozenset({
    "customer_id",
    "order_id",
    "order_number",
})


def _parse_json_object(value):

    if isinstance(value, dict):
        return value

    if not isinstance(value, str):
        return {}

    try:
        parsed = json.loads(value)

    except (ValueError, TypeError):
        return {}

    if not isinstance(parsed, dict):
        return {}

    return parsed


def _safe_scalar(value):

    return (
        value is None
        or type(value) in (str, int, float, bool)
    )


def _select_safe_fields(data, allowed_fields):

    return {
        key: value
        for key, value in data.items()
        if (
            key in allowed_fields
            and _safe_scalar(value)
        )
    }


def _serialize_action(action) -> AgentActionResponse:

    input_data = _parse_json_object(
        action.input_data
    )

    result_data = _parse_json_object(
        action.result_data
    )

    safe_input = _select_safe_fields(
        input_data,
        SAFE_INPUT_FIELDS,
    )

    safe_result = _select_safe_fields(
        result_data,
        SAFE_RESULT_FIELDS,
    )

    return AgentActionResponse(
        id=action.id,
        conversation_id=action.conversation_id,
        action_type=action.action_type,
        risk_level=action.risk_level,
        status=action.status,
        input_data=safe_input,
        result_data=(
            safe_result
            if action.result_data is not None
            else None
        ),
        created_at=action.created_at,
        completed_at=action.completed_at,
    )


# Agent actions are created internally by the agent service.
# Direct HTTP creation is intentionally not supported.

@router.get(
    "/{action_id}",
    response_model=AgentActionResponse,
)
async def get_agent_action_endpoint(
    action_id: UUID,
    current_user: AdminUser,
    response: Response,
) -> AgentActionResponse:

    response.headers["Cache-Control"] = "no-store"

    action = await get_agent_action(
        action_id=action_id,
    )

    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent action not found.",
        )

    return _serialize_action(action)
