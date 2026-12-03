from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Depends,
    Response,
    status,
)

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import get_db

from app.api.auth_dependencies.permissions import (
    AdminUser,
    CustomerOrAdminUser,
)

from app.api.auth_dependencies.ownership import (
    ensure_customer_resource_access,
    resource_not_found_error,
)

from app.schemas.order import (
    OrderCreate,
    OrderResponse,
)

from app.services.customer_service import get_customer

from app.services.order_service import (
    create_order,
    get_customer_orders,
    get_order,
    get_order_for_customer,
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
    current_user: AdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    try:

        return await create_order(
            db=db,
            order_data=order_data,
        )

    except ValueError:

        await db.rollback()

        raise resource_not_found_error() from None

    except IntegrityError:

        await db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Unable to create order.",
            headers={"Cache-Control": "no-store"},
        ) from None


@router.get(
    "/{order_id}",
    response_model=OrderResponse,
)
async def get_order_endpoint(
    order_id: UUID,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    if current_user.role == "customer":

        # Never obtain customer identity from
        # client-provided order parameters.

        order = await get_order_for_customer(
            db=db,
            order_id=order_id,
            customer_id=current_user.customer_id,
        )

    elif current_user.role == "admin":

        order = await get_order(
            db=db,
            order_id=order_id,
        )

    else:

        raise resource_not_found_error()

    if order is None:
        raise resource_not_found_error()

    # Defense in depth.

    ensure_customer_resource_access(
        current_user,
        order.customer_id,
        allow_admin=True,
    )

    return order


@router.get(
    "/customer/{customer_id}",
    response_model=list[OrderResponse],
)
async def get_customer_orders_endpoint(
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

    return await get_customer_orders(
        db=db,
        customer_id=customer_id,
    )
