from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.conversation import Conversation
from app.database.models.customer import Customer
from app.database.models.ticket import Ticket
from app.schemas.ticket import TicketCreate


async def create_ticket(
    db: AsyncSession,
    ticket_data: TicketCreate,
) -> Ticket:
    customer_result = await db.execute(
        select(Customer).where(
            Customer.id == ticket_data.customer_id
        )
    )

    customer = customer_result.scalar_one_or_none()

    if customer is None:
        raise ValueError("Customer not found")

    if ticket_data.conversation_id is not None:
        conversation_result = await db.execute(
            select(Conversation).where(
                Conversation.id == ticket_data.conversation_id,
                Conversation.customer_id == ticket_data.customer_id,
            )
        )

        conversation = conversation_result.scalar_one_or_none()

        if conversation is None:
            raise ValueError("Conversation not found for customer")

    ticket = Ticket(
        customer_id=ticket_data.customer_id,
        conversation_id=ticket_data.conversation_id,
        subject=ticket_data.subject,
        description=ticket_data.description,
        priority=ticket_data.priority,
        status="open",
    )

    db.add(ticket)

    await db.commit()

    await db.refresh(ticket)

    return ticket


async def get_ticket(
    db: AsyncSession,
    ticket_id: UUID,
) -> Ticket | None:
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id
        )
    )

    return result.scalar_one_or_none()


async def get_customer_tickets(
    db: AsyncSession,
    customer_id: UUID,
) -> list[Ticket]:
    result = await db.execute(
        select(Ticket)
        .where(
            Ticket.customer_id == customer_id
        )
        .order_by(Ticket.created_at.desc())
    )

    return list(result.scalars().all())


async def get_ticket_for_customer(
    db: AsyncSession,
    ticket_id: UUID,
    customer_id: UUID,
) -> Ticket | None:

    if not isinstance(customer_id, UUID):

        raise ValueError("Invalid customer identity.")

    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.customer_id == customer_id,
        )
    )

    return result.scalar_one_or_none()
