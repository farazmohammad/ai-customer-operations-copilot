import asyncio
import secrets

from uuid import uuid4, UUID

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, delete

from app.main import app
from app.database.models import Customer, Order, User
from app.database.session import SessionLocal, engine
from app.core.jwt_security import create_access_token
from app.core.password_security import hash_password


PREFIX = uuid4().hex
ADMIN_ID = uuid4()

CUSTOMER_EMAIL = f"creation-test-{PREFIX}@example.com"

CUSTOMER_PHONE = (
    "+91"
    + str(6000000000 + secrets.randbelow(4000000000))
)


async def create_admin():

    password_hash = await asyncio.to_thread(
        hash_password,
        secrets.token_urlsafe(32),
    )

    async with SessionLocal() as db:
        async with db.begin():

            db.add(
                User(
                    id=ADMIN_ID,
                    email=f"admin-{PREFIX}@example.com",
                    password_hash=password_hash,
                    role="admin",
                    customer_id=None,
                    is_active=True,
                )
            )


async def run_tests():

    headers = {
        "Authorization": (
            f"Bearer {create_access_token(ADMIN_ID)}"
        )
    }

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as client:

        customer_payload = {
            "name": "Synthetic Creation Test",
            "email": CUSTOMER_EMAIL,
            "phone": CUSTOMER_PHONE,
        }

        # TEST 1
        response = await client.post(
            "/customers",
            json=customer_payload,
        )

        assert response.status_code == 201, response.status_code

        customer = response.json()
        customer_id = customer["id"]

        assert customer["email"] == CUSTOMER_EMAIL

        print("PASS 01: Administrator customer creation")

        # TEST 2
        response = await client.post(
            "/customers",
            json=customer_payload,
        )

        assert response.status_code == 409

        print("PASS 02: Duplicate customer rejected")

        # TEST 3
        response = await client.post(
            "/customers",
            json={
                **customer_payload,
                "name": "   ",
            },
        )

        assert response.status_code == 422

        print("PASS 03: Blank customer name rejected")

        # TEST 4
        response = await client.post(
            "/customers",
            json={
                **customer_payload,
                "phone": "invalid-phone",
            },
        )

        assert response.status_code == 422

        print("PASS 04: Invalid phone rejected")

        order_payload = {
            "customer_id": customer_id,
            "product_name": "Synthetic Test Product",
            "amount": "499.00",
        }

        # TEST 5
        response = await client.post(
            "/orders",
            json=order_payload,
        )

        assert response.status_code == 201, response.status_code

        order = response.json()

        assert type(order["order_number"]) is int
        assert order["order_number"] > 0
        assert order["status"] == "pending"
        assert order["customer_id"] == customer_id

        print("PASS 05: Order number generated automatically")

        # TEST 6
        response = await client.get(
            f"/orders/{order['id']}",
        )

        assert response.status_code == 200

        assert (
            response.json()["order_number"]
            == order["order_number"]
        )

        print("PASS 06: Order number returned by API")

        # TEST 7
        for amount in (
            "0",
            "-100",
            "10.123",
            "100000000.00",
            "NaN",
        ):

            response = await client.post(
                "/orders",
                json={
                    **order_payload,
                    "amount": amount,
                },
            )

            assert response.status_code == 422, amount

        print("PASS 07: Invalid order amounts rejected")

        # TEST 8
        response = await client.post(
            "/orders",
            json={
                **order_payload,
                "product_name": "   ",
            },
        )

        assert response.status_code == 422

        print("PASS 08: Blank product name rejected")

        # TEST 9
        response = await client.post(
            "/orders",
            json={
                **order_payload,
                "order_number": 1234,
            },
        )

        assert response.status_code == 422

        print("PASS 09: Order number injection blocked")

        # TEST 10
        response = await client.post(
            "/orders",
            json={
                **order_payload,
                "status": "confirmed",
            },
        )

        assert response.status_code == 422

        print("PASS 10: Order status injection blocked")

        # TEST 11
        response = await client.post(
            "/orders",
            json={
                **order_payload,
                "customer_id": str(uuid4()),
            },
        )

        assert response.status_code == 404

        print("PASS 11: Missing customer rejected")

        # TEST 12
        async def create_concurrent_order(index):

            response = await client.post(
                "/orders",
                json={
                    **order_payload,
                    "product_name": (
                        f"Concurrent Product {index}"
                    ),
                },
            )

            assert (
                response.status_code == 201
            ), response.status_code

            return response.json()

        results = await asyncio.gather(
            *[
                create_concurrent_order(index)
                for index in range(3)
            ],
            return_exceptions=True,
        )

        for result in results:
            if isinstance(result, BaseException):
                raise result

        numbers = [
            order["order_number"],
            *[
                result["order_number"]
                for result in results
            ],
        ]

        assert len(set(numbers)) == 4

        print("PASS 12: Concurrent order numbers are unique")

        # TEST 13
        async with SessionLocal() as db:

            result = await db.execute(
                select(Order).where(
                    Order.customer_id == UUID(customer_id)
                )
            )

            orders = result.scalars().all()

            assert len(orders) == 4

            assert {
                item.order_number for item in orders
            } == set(numbers)

            assert all(
                item.status == "pending"
                for item in orders
            )

        print("PASS 13: Database integrity verified")


async def cleanup():

    async with SessionLocal() as db:
        async with db.begin():

            customer_ids = select(Customer.id).where(
                Customer.email == CUSTOMER_EMAIL,
                Customer.phone == CUSTOMER_PHONE,
            )

            await db.execute(
                delete(Order).where(
                    Order.customer_id.in_(customer_ids)
                )
            )

            await db.execute(
                delete(Customer).where(
                    Customer.email == CUSTOMER_EMAIL,
                    Customer.phone == CUSTOMER_PHONE,
                )
            )

            await db.execute(
                delete(User).where(
                    User.id == ADMIN_ID
                )
            )

    print("PASS: Synthetic creation fixtures cleaned up")


async def main():

    engine.echo = False

    print(f"Fixture prefix: {PREFIX}")

    try:
        await create_admin()
        await run_tests()

    finally:
        try:
            await cleanup()
        finally:
            await engine.dispose()

    print("\nALL 13 CREATION INTEGRITY TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
