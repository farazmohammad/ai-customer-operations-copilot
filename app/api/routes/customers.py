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

from app.schemas.customer import (
    CustomerCreate,
    CustomerResponse,
)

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
    current_user: AdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    try:

        return await create_customer(
            db=db,
            customer_data=customer_data,
        )

    except IntegrityError as exc:

        await db.rollback()

        if getattr(exc.orig, "sqlstate", None) == "23505":

            raise HTTPException(
                status_code=409,
                detail=(
                    "A customer with these details "
                    "already exists."
                ),
                headers={"Cache-Control": "no-store"},
            ) from None

        raise HTTPException(
            status_code=500,
            detail="Unable to create customer.",
            headers={"Cache-Control": "no-store"},
        ) from None


@router.get(
    "/{customer_id}",
    response_model=CustomerResponse,
)
async def get_customer_endpoint(
    customer_id: UUID,
    current_user: CustomerOrAdminUser,
    response: Response,
    db: AsyncSession = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    # Deny unauthorized customer IDs before lookup.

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

    return customer
