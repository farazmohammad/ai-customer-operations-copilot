from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.schemas.agent_action import (
    AgentActionCreate,
    AgentActionResponse,
)
from app.services.agent_action_service import (
    create_agent_action,
    get_agent_action,
)


router = APIRouter(
    prefix="/agent-actions",
    tags=["Agent Actions"],
)


@router.post(
    "",
    response_model=AgentActionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_agent_action_endpoint(
    action_data: AgentActionCreate,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_agent_action(
            db=db,
            action_data=action_data,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/{action_id}",
    response_model=AgentActionResponse,
)
async def get_agent_action_endpoint(
    action_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    action = await get_agent_action(
        db=db,
        action_id=action_id,
    )

    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent action not found",
        )

    return action