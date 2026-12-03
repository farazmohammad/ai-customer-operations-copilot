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
    CustomerOrAdminUser,
    authorization_error,
)

from app.api.auth_dependencies.ownership import (
    ensure_customer_resource_access,
    resource_not_found_error,
)

from app.database.models import Conversation

from app.schemas.ticket import (
    TicketCreate,
    TicketResponse,
)

from app.services.customer_service import get_customer

from app.services.ticket_service import (
    create_ticket,
    get_ticket,
    get_ticket_for_customer,
    get_customer_tickets,
)


router = APIRouter(
    prefix="/tickets",
    tags=["Tickets"],
)


async def _valid_ticket_relationship(db, ticket):

    if ticket.conversation_id is None:

        return True

    result = await db.execute(
        select(Conversation.id).where(
            Conversation.id == ticket.conversation_id,
            Conversation.customer_id == ticket.customer_id,
        )
    )

    return result.scalar_one_or_none() is not None


# ---------------------------------------------------------
# CREATE TICKET
# ---------------------------------------------------------

@router.post(
    "",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_ticket_endpoint(
    ticket_data: TicketCreate,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    ensure_customer_resource_access(
        current_user,
        ticket_data.customer_id,
        allow_admin=True,
    )

    if current_user.role == "customer":

        # Customers cannot assign internal escalation priority.

        if ticket_data.priority != "normal":

            raise authorization_error()

        ticket_data = ticket_data.model_copy(
            update={
                "customer_id": current_user.customer_id,
            }
        )

    try:

        return await create_ticket(
            db=db,
            ticket_data=ticket_data,
        )

    except ValueError:

        raise resource_not_found_error() from None


# ---------------------------------------------------------
# GET TICKET
# ---------------------------------------------------------

@router.get(
    "/{ticket_id}",
    response_model=TicketResponse,
)
async def get_ticket_endpoint(
    ticket_id: UUID,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    if current_user.role == "customer":

        ticket = await get_ticket_for_customer(
            db=db,
            ticket_id=ticket_id,
            customer_id=current_user.customer_id,
        )

    else:

        ticket = await get_ticket(
            db=db,
            ticket_id=ticket_id,
        )

    if ticket is None:

        raise resource_not_found_error()

    ensure_customer_resource_access(
        current_user,
        ticket.customer_id,
        allow_admin=True,
    )

    # Hide inconsistent historical ticket relationships.

    if not await _valid_ticket_relationship(db, ticket):

        raise resource_not_found_error()

    return ticket


# ---------------------------------------------------------
# GET CUSTOMER TICKET COLLECTION
# ---------------------------------------------------------

@router.get(
    "/customer/{customer_id}",
    response_model=list[TicketResponse],
)
async def get_customer_tickets_endpoint(
    customer_id: UUID,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    ensure_customer_resource_access(
        current_user,
        customer_id,
        allow_admin=True,
    )

    customer = await get_customer(
        db=db,
        customer_id=customer_id,
    )

    if customer is None:

        raise resource_not_found_error()

    tickets = await get_customer_tickets(
        db=db,
        customer_id=customer_id,
    )

    authorized_tickets = []

    for ticket in tickets:

        ensure_customer_resource_access(
            current_user,
            ticket.customer_id,
            allow_admin=True,
        )

        if await _valid_ticket_relationship(db, ticket):

            authorized_tickets.append(ticket)

    return authorized_tickets
