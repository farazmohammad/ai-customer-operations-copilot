from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.schemas.conversation import (
    ConversationCreate,
    ConversationResponse,
)
from app.schemas.message import (
    MessageCreate,
    MessageResponse,
)
from app.services.conversation_service import (
    create_conversation,
    create_message,
    get_conversation,
    get_conversation_messages,
)


router = APIRouter(
    prefix="/conversations",
    tags=["Conversations"],
)


@router.post(
    "",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_endpoint(
    conversation_data: ConversationCreate,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_conversation(
            db=db,
            conversation_data=conversation_data,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_conversation_endpoint(
    conversation_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    conversation = await get_conversation(
        db=db,
        conversation_id=conversation_id,
    )

    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )

    return conversation


@router.post(
    "/{conversation_id}/messages",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_message_endpoint(
    conversation_id: UUID,
    message_data: MessageCreate,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_message(
            db=db,
            conversation_id=conversation_id,
            message_data=message_data,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/{conversation_id}/messages",
    response_model=list[MessageResponse],
)
async def get_conversation_messages_endpoint(
    conversation_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await get_conversation_messages(
            db=db,
            conversation_id=conversation_id,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc