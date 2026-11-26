from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.customer import Customer
from app.schemas.customer import CustomerCreate


async def create_customer(
    db: AsyncSession,
    customer_data: CustomerCreate,
) -> Customer:
    customer = Customer(
        name=customer_data.name,
        email=customer_data.email,
        phone=customer_data.phone,
    )

    db.add(customer)

    await db.commit()

    await db.refresh(customer)

    return customer


async def get_customer(
    db: AsyncSession,
    customer_id: UUID,
) -> Customer | None:
    result = await db.execute(
        select(Customer).where(Customer.id == customer_id)
    )

    return result.scalar_one_or_none()