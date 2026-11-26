from uuid import UUID

from sqlalchemy import select

from app.database.models.conversation import Conversation
from app.database.models.customer import Customer
from app.database.models.message import Message
from app.database.session import SessionLocal


async def create_conversation(
    customer_id: UUID,
    channel: str = "chat",
) -> Conversation:
    """
    Create a new conversation for an existing customer.
    """

    async with SessionLocal() as db:

        customer_result = await db.execute(
            select(Customer).where(
                Customer.id == customer_id
            )
        )

        customer = customer_result.scalar_one_or_none()

        if customer is None:
            raise ValueError(
                "Customer was not found."
            )

        conversation = Conversation(
            customer_id=customer_id,
            channel=channel,
            status="active",
        )

        db.add(conversation)

        await db.commit()
        await db.refresh(conversation)

        return conversation


async def get_conversation(
    conversation_id: UUID,
) -> Conversation:
    """
    Retrieve a conversation by ID.
    """

    async with SessionLocal() as db:

        result = await db.execute(
            select(Conversation).where(
                Conversation.id == conversation_id
            )
        )

        conversation = result.scalar_one_or_none()

        if conversation is None:
            raise ValueError(
                "Conversation was not found."
            )

        return conversation


async def get_conversation_messages(
    conversation_id: UUID,
    limit: int | None = None,
) -> list[Message]:
    """
    Retrieve messages belonging to a conversation
    in chronological order.
    """

    async with SessionLocal() as db:

        query = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id
            )
            .order_by(
                Message.created_at.asc()
            )
        )

        if limit is not None and limit > 0:
            query = query.limit(limit)

        result = await db.execute(query)

        return list(result.scalars().all())


async def load_conversation_history(
    conversation_id: UUID,
    limit: int = 8,
) -> list[dict[str, str]]:
    """
    Load recent conversation messages in the compact
    format expected by the LLM.
    """

    if limit <= 0:
        return []

    messages = await get_conversation_messages(
        conversation_id=conversation_id,
        limit=limit,
    )

    return [
        {
            "role": message.role,
            "content": message.content,
        }
        for message in messages
    ]


async def save_message(
    conversation_id: UUID,
    role: str,
    content: str,
) -> Message:
    """
    Save a message to an existing conversation.
    """

    async with SessionLocal() as db:

        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
        )

        db.add(message)

        await db.commit()
        await db.refresh(message)

        return message


async def create_message(
    conversation_id: UUID,
    role: str,
    content: str,
) -> Message:
    """
    Backward-compatible alias for save_message().
    """

    return await save_message(
        conversation_id=conversation_id,
        role=role,
        content=content,
    )