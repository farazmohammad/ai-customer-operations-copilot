from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Response,
    status,
)

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db

from app.api.auth_dependencies.permissions import (
    CustomerUser,
    CustomerOrAdminUser,
)

from app.api.auth_dependencies.ownership import (
    ensure_customer_resource_access,
    resource_not_found_error,
)

from app.database.models import (
    Conversation,
    Message,
)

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
)


router = APIRouter(
    prefix="/conversations",
    tags=["Conversations"],
)


# ---------------------------------------------------------
# Retrieve an authorized conversation
# ---------------------------------------------------------

async def _get_authorized_conversation(
    db,
    conversation_id,
    current_user,
    *,
    lock=False,
):

    statement = select(Conversation).where(
        Conversation.id == conversation_id
    )

    if current_user.role == "customer":

        statement = statement.where(
            Conversation.customer_id
            == current_user.customer_id
        )

    if lock:

        statement = statement.with_for_update()

    result = await db.execute(statement)

    conversation = result.scalar_one_or_none()

    if conversation is None:

        raise resource_not_found_error()

    ensure_customer_resource_access(
        current_user,
        conversation.customer_id,
        allow_admin=True,
    )

    return conversation


# ---------------------------------------------------------
# CREATE CONVERSATION
# ---------------------------------------------------------

@router.post(
    "",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_endpoint(
    conversation_data: ConversationCreate,
    current_user: CustomerOrAdminUser,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    ensure_customer_resource_access(
        current_user,
        conversation_data.customer_id,
        allow_admin=True,
    )

    trusted_customer_id = (
        current_user.customer_id
        if current_user.role == "customer"
        else conversation_data.customer_id
    )

    try:

        return await create_conversation(
            customer_id=trusted_customer_id,
            channel=conversation_data.channel,
        )

    except ValueError:

        raise resource_not_found_error() from None


# ---------------------------------------------------------
# GET CONVERSATION
# ---------------------------------------------------------

@router.get(
    "/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_conversation_endpoint(
    conversation_id: UUID,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    return await _get_authorized_conversation(
        db,
        conversation_id,
        current_user,
    )


# ---------------------------------------------------------
# CREATE CUSTOMER MESSAGE
# ---------------------------------------------------------

@router.post(
    "/{conversation_id}/messages",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_message_endpoint(
    conversation_id: UUID,
    message_data: MessageCreate,
    current_user: CustomerUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    async with db.begin():

        conversation = await _get_authorized_conversation(
            db,
            conversation_id,
            current_user,
            lock=True,
        )

        # The backend determines the message role.
        # Never trust client-supplied privileged roles.

        message = Message(
            conversation_id=conversation.id,
            role="user",
            content=message_data.content,
        )

        db.add(message)

        await db.flush()

        await db.refresh(message)

    return message


# ---------------------------------------------------------
# GET CONVERSATION MESSAGES
# ---------------------------------------------------------

@router.get(
    "/{conversation_id}/messages",
    response_model=list[MessageResponse],
)
async def get_conversation_messages_endpoint(
    conversation_id: UUID,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    await _get_authorized_conversation(
        db,
        conversation_id,
        current_user,
    )

    statement = (
        select(Message)
        .join(
            Conversation,
            Message.conversation_id == Conversation.id,
        )
        .where(
            Message.conversation_id == conversation_id
        )
        .order_by(
            Message.created_at.asc(),
            Message.id.asc(),
        )
    )

    if current_user.role == "customer":

        statement = statement.where(
            Conversation.customer_id
            == current_user.customer_id
        )

    result = await db.execute(statement)

    return list(result.scalars().all())
