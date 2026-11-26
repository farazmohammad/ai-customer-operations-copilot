from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.schemas.order import OrderCreate, OrderResponse
from app.services.order_service import (
    create_order,
    get_customer_orders,
    get_order,
)


router = APIRouter(
    prefix="/orders",
    tags=["Orders"],
)


@router.post(
    "",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_order_endpoint(
    order_data: OrderCreate,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await create_order(
            db=db,
            order_data=order_data,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/{order_id}",
    response_model=OrderResponse,
)
async def get_order_endpoint(
    order_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    order = await get_order(
        db=db,
        order_id=order_id,
    )

    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found",
        )

    return order


@router.get(
    "/customer/{customer_id}",
    response_model=list[OrderResponse],
)
async def get_customer_orders_endpoint(
    customer_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    return await get_customer_orders(
        db=db,
        customer_id=customer_id,
    )