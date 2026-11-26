import asyncio
from uuid import UUID

from app.database.session import SessionLocal
from app.services.order_tool_service import get_order_status


async def main():

    order_id = input(
        "Enter order UUID: "
    ).strip()

    customer_id = input(
        "Enter customer UUID: "
    ).strip()

    try:
        UUID(order_id)
        UUID(customer_id)
    except ValueError:
        print("\nInvalid UUID.")
        return

    async with SessionLocal() as db:

        result = await get_order_status(
            db=db,
            order_id=order_id,
            customer_id=customer_id,
        )

    print("\nTool Result:")
    print(result)


if __name__ == "__main__":
    asyncio.run(main())