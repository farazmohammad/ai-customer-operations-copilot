from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.schemas.ticket import TicketCreate, TicketResponse
from app.services.ticket_service import (
    create_ticket,
    get_customer_tickets,
    get_ticket,
)


router = APIRouter(
    prefix="/tickets",
    tags=["Tickets"],
)


@router.post(
    "",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_ticket_endpoint(
    ticket_data: TicketCreate,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_ticket(
            db=db,
            ticket_data=ticket_data,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/{ticket_id}",
    response_model=TicketResponse,
)
async def get_ticket_endpoint(
    ticket_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket(
        db=db,
        ticket_id=ticket_id,
    )

    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )

    return ticket


@router.get(
    "/customer/{customer_id}",
    response_model=list[TicketResponse],
)
async def get_customer_tickets_endpoint(
    customer_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    return await get_customer_tickets(
        db=db,
        customer_id=customer_id,
    )