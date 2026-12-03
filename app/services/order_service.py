from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.customer import Customer
from app.database.models.order import Order
from app.schemas.order import OrderCreate


async def create_order(
    db: AsyncSession,
    order_data: OrderCreate,
) -> Order:
    customer_result = await db.execute(
        select(Customer).where(
            Customer.id == order_data.customer_id
        )
    )

    customer = customer_result.scalar_one_or_none()

    if customer is None:
        raise ValueError("Customer not found")

    order = Order(
        customer_id=order_data.customer_id,
        product_name=order_data.product_name,
        amount=order_data.amount,
        status=order_data.status,
        expected_delivery=order_data.expected_delivery,
    )

    db.add(order)

    await db.commit()

    await db.refresh(order)

    return order


async def get_order(
    db: AsyncSession,
    order_id: UUID,
) -> Order | None:
    result = await db.execute(
        select(Order).where(Order.id == order_id)
    )

    return result.scalar_one_or_none()


async def get_customer_orders(
    db: AsyncSession,
    customer_id: UUID,
) -> list[Order]:
    result = await db.execute(
        select(Order)
        .where(Order.customer_id == customer_id)
        .order_by(Order.order_date.desc())
    )

    return list(result.scalars().all())


async def get_order_for_customer(
    db: AsyncSession,
    order_id: UUID,
    customer_id: UUID,
) -> Order | None:
    """
    Retrieve an order only when it belongs to
    the supplied trusted customer identity.
    """

    if not isinstance(customer_id, UUID):
        raise ValueError("Invalid customer identity.")

    result = await db.execute(
        select(Order).where(
            Order.id == order_id,
            Order.customer_id == customer_id,
        )
    )

    return result.scalar_one_or_none()
