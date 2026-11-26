from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.schemas.customer import CustomerCreate, CustomerResponse
from app.services.customer_service import (
    create_customer,
    get_customer,
)


router = APIRouter(
    prefix="/customers",
    tags=["Customers"],
)


@router.post(
    "",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_customer_endpoint(
    customer_data: CustomerCreate,
    db: AsyncSession = Depends(get_db),
):
    return await create_customer(
        db=db,
        customer_data=customer_data,
    )


@router.get(
    "/{customer_id}",
    response_model=CustomerResponse,
)
async def get_customer_endpoint(
    customer_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    customer = await get_customer(
        db=db,
        customer_id=customer_id,
    )

    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found",
        )

    return customer