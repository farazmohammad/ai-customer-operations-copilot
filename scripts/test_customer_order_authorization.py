import asyncio
import logging

from decimal import Decimal
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from sqlalchemy import delete, update, select

from app.main import app

from app.database.models import (
    Customer,
    Order,
    User,
)

from app.database.session import (
    SessionLocal,
    engine,
)

from app.core.jwt_security import create_access_token
from app.core.password_security import hash_password


# =========================================================
# ISOLATED TEST IDENTIFIERS
# =========================================================

PREFIX = uuid4().hex

CUSTOMER_A_ID = uuid4()
CUSTOMER_B_ID = uuid4()

USER_A_ID = uuid4()
USER_B_ID = uuid4()

ADMIN_ID = uuid4()
SUPPORT_ID = uuid4()

ORDER_A1_ID = uuid4()
ORDER_A2_ID = uuid4()

ORDER_B1_ID = uuid4()
ORDER_B2_ID = uuid4()

MISSING_ID = uuid4()

CUSTOMER_IDS = [
    CUSTOMER_A_ID,
    CUSTOMER_B_ID,
]

USER_IDS = [
    USER_A_ID,
    USER_B_ID,
    ADMIN_ID,
    SUPPORT_ID,
]

ORDER_IDS = [
    ORDER_A1_ID,
    ORDER_A2_ID,
    ORDER_B1_ID,
    ORDER_B2_ID,
]

EXPECTED_OWNERS = {
    ORDER_A1_ID: CUSTOMER_A_ID,
    ORDER_A2_ID: CUSTOMER_A_ID,
    ORDER_B1_ID: CUSTOMER_B_ID,
    ORDER_B2_ID: CUSTOMER_B_ID,
}


# =========================================================
# CREATE SYNTHETIC FIXTURES
# =========================================================

async def create_fixtures():

    password_hash = await asyncio.to_thread(
        hash_password,
        "SyntheticOwnershipPassword123!",
    )

    async with SessionLocal() as db:

        async with db.begin():

            db.add_all([
                Customer(
                    id=CUSTOMER_A_ID,
                    name="Ownership Test Customer A",
                    email=f"{PREFIX}-a@example.com",
                    phone=CUSTOMER_A_ID.hex[:20],
                ),
                Customer(
                    id=CUSTOMER_B_ID,
                    name="Ownership Test Customer B",
                    email=f"{PREFIX}-b@example.com",
                    phone=CUSTOMER_B_ID.hex[:20],
                ),
            ])

            await db.flush()

            db.add_all([
                User(
                    id=USER_A_ID,
                    email=f"{PREFIX}-a@example.com",
                    password_hash=password_hash,
                    role="customer",
                    customer_id=CUSTOMER_A_ID,
                    is_active=True,
                ),
                User(
                    id=USER_B_ID,
                    email=f"{PREFIX}-b@example.com",
                    password_hash=password_hash,
                    role="customer",
                    customer_id=CUSTOMER_B_ID,
                    is_active=True,
                ),
                User(
                    id=ADMIN_ID,
                    email=f"{PREFIX}-admin@example.com",
                    password_hash=password_hash,
                    role="admin",
                    customer_id=None,
                    is_active=True,
                ),
                User(
                    id=SUPPORT_ID,
                    email=f"{PREFIX}-support@example.com",
                    password_hash=password_hash,
                    role="support",
                    customer_id=None,
                    is_active=True,
                ),
            ])

            orders = []

            for index, (order_id, owner_id) in enumerate(
                EXPECTED_OWNERS.items(),
                start=1,
            ):

                orders.append(
                    Order(
                        id=order_id,
                        customer_id=owner_id,
                        order_number=(
                            100000000
                            + uuid4().int % 900000000
                        ),
                        product_name=f"Ownership Product {index}",
                        amount=Decimal("500.00"),
                        status="pending",
                    )
                )

            db.add_all(orders)

    print("PASS: Two customers created")
    print("PASS: Four isolated orders created")
    print("PASS: Four synthetic user accounts created")


# =========================================================
# HTTP TEST HELPER
# =========================================================

async def expect_status(
    client,
    method,
    path,
    expected,
    *,
    token=None,
    payload=None,
):

    headers = {}

    if token is not None:

        headers["Authorization"] = f"Bearer {token}"

    kwargs = {
        "headers": headers,
    }

    if payload is not None:

        kwargs["json"] = payload

    response = await client.request(
        method,
        path,
        **kwargs,
    )

    assert response.status_code == expected, (
        f"{method} {path}: "
        f"expected HTTP {expected}, "
        f"received HTTP {response.status_code}"
    )

    if expected == 401:

        assert (
            response.headers.get("WWW-Authenticate")
            == "Bearer"
        )

    if expected == 404:

        assert response.json() == {
            "detail": "Resource not found."
        }

    return response


# =========================================================
# ACCOUNT ACTIVATION HELPER
# =========================================================

async def set_active(user_id, active):

    async with SessionLocal() as db:

        async with db.begin():

            result = await db.execute(
                update(User)
                .where(User.id == user_id)
                .values(is_active=active)
            )

            assert result.rowcount == 1


# =========================================================
# AUTHORIZATION INTEGRATION TESTS
# =========================================================

async def run_tests():

    token_a = create_access_token(USER_A_ID)
    token_b = create_access_token(USER_B_ID)

    admin_token = create_access_token(ADMIN_ID)
    support_token = create_access_token(SUPPORT_ID)

    customer_path_a = f"/customers/{CUSTOMER_A_ID}"
    customer_path_b = f"/customers/{CUSTOMER_B_ID}"

    order_path_a = f"/orders/{ORDER_A1_ID}"
    order_path_b = f"/orders/{ORDER_B1_ID}"

    collection_a = f"/orders/customer/{CUSTOMER_A_ID}"
    collection_b = f"/orders/customer/{CUSTOMER_B_ID}"

    customer_payload = {
        "name": "Unauthorized Creation Test",
        "email": f"{PREFIX}-unauthorized@example.com",
        "phone": uuid4().hex[:20],
    }

    order_payload = {
        "customer_id": str(CUSTOMER_A_ID),
        "product_name": "Unauthorized Order Test",
        "amount": "100.00",
    }

    safety_payload = {
        "action_type": "cancel_order",
    }

    protected_endpoints = [
        ("GET", customer_path_a, None),
        ("GET", order_path_a, None),
        ("GET", collection_a, None),
        ("POST", "/customers", customer_payload),
        ("POST", "/orders", order_payload),
        ("POST", "/safety/check", safety_payload),
    ]

    transport = ASGITransport(
        app=app,
        raise_app_exceptions=True,
    )

    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
        timeout=30,
    ) as client:


        # TEST 1: Authentication required.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                401,
                payload=payload,
            )

        print("PASS 01: All six endpoints require authentication")


        # TEST 2: Invalid JWT.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                401,
                token="invalid-test-token",
                payload=payload,
            )

        print("PASS 02: Invalid JWT rejected")


        # TEST 3: Customer A accesses own profile.

        response = await expect_status(
            client, "GET", customer_path_a, 200,
            token=token_a,
        )

        assert response.json()["id"] == str(CUSTOMER_A_ID)

        print("PASS 03: Customer A accesses own profile")


        # TEST 4: Customer B accesses own profile.

        response = await expect_status(
            client, "GET", customer_path_b, 200,
            token=token_b,
        )

        assert response.json()["id"] == str(CUSTOMER_B_ID)

        print("PASS 04: Customer B accesses own profile")


        # TEST 5: A cannot access B's profile.

        await expect_status(
            client, "GET", customer_path_b, 404,
            token=token_a,
        )

        print("PASS 05: Cross-customer profile access blocked")


        # TEST 6: B cannot access A's profile.

        await expect_status(
            client, "GET", customer_path_a, 404,
            token=token_b,
        )

        print("PASS 06: Reverse profile isolation verified")


        # TEST 7: Customer A accesses own orders.

        for order_id in (ORDER_A1_ID, ORDER_A2_ID):

            response = await expect_status(
                client, "GET", f"/orders/{order_id}", 200,
                token=token_a,
            )

            assert response.json()["id"] == str(order_id)

            assert (
                response.json()["customer_id"]
                == str(CUSTOMER_A_ID)
            )

        print("PASS 07: Customer A accesses own orders")


        # TEST 8: Customer B accesses own orders.

        for order_id in (ORDER_B1_ID, ORDER_B2_ID):

            response = await expect_status(
                client, "GET", f"/orders/{order_id}", 200,
                token=token_b,
            )

            assert response.json()["id"] == str(order_id)

            assert (
                response.json()["customer_id"]
                == str(CUSTOMER_B_ID)
            )

        print("PASS 08: Customer B accesses own orders")


        # TEST 9: A cannot retrieve B's orders.

        for order_id in (ORDER_B1_ID, ORDER_B2_ID):

            await expect_status(
                client, "GET", f"/orders/{order_id}", 404,
                token=token_a,
            )

        print("PASS 09: Cross-customer order access blocked")


        # TEST 10: B cannot retrieve A's orders.

        for order_id in (ORDER_A1_ID, ORDER_A2_ID):

            await expect_status(
                client, "GET", f"/orders/{order_id}", 404,
                token=token_b,
            )

        print("PASS 10: Reverse order isolation verified")


        # TEST 11: Customer A's order collection.

        response = await expect_status(
            client, "GET", collection_a, 200,
            token=token_a,
        )

        rows = response.json()

        assert len(rows) == 2

        assert {row["id"] for row in rows} == {
            str(ORDER_A1_ID),
            str(ORDER_A2_ID),
        }

        assert all(
            row["customer_id"] == str(CUSTOMER_A_ID)
            for row in rows
        )

        print("PASS 11: Customer A collection isolated")


        # TEST 12: Customer B's order collection.

        response = await expect_status(
            client, "GET", collection_b, 200,
            token=token_b,
        )

        rows = response.json()

        assert len(rows) == 2

        assert {row["id"] for row in rows} == {
            str(ORDER_B1_ID),
            str(ORDER_B2_ID),
        }

        assert all(
            row["customer_id"] == str(CUSTOMER_B_ID)
            for row in rows
        )

        print("PASS 12: Customer B collection isolated")


        # TEST 13: Foreign order collection.

        await expect_status(
            client, "GET", collection_b, 404,
            token=token_a,
        )

        await expect_status(
            client, "GET", collection_a, 404,
            token=token_b,
        )

        print("PASS 13: Cross-customer collections denied")


        # TEST 14: Administrator reads both profiles.

        for customer_id in CUSTOMER_IDS:

            response = await expect_status(
                client,
                "GET",
                f"/customers/{customer_id}",
                200,
                token=admin_token,
            )

            assert response.json()["id"] == str(customer_id)

        print("PASS 14: Administrator profile access allowed")


        # TEST 15: Administrator reads all synthetic orders.

        for order_id in ORDER_IDS:

            response = await expect_status(
                client,
                "GET",
                f"/orders/{order_id}",
                200,
                token=admin_token,
            )

            assert response.json()["id"] == str(order_id)

            assert (
                response.json()["customer_id"]
                == str(EXPECTED_OWNERS[order_id])
            )

        print("PASS 15: Administrator order access allowed")


        # TEST 16: Administrator reads both collections.

        for path, owner_id in (
            (collection_a, CUSTOMER_A_ID),
            (collection_b, CUSTOMER_B_ID),
        ):

            response = await expect_status(
                client, "GET", path, 200,
                token=admin_token,
            )

            rows = response.json()

            assert len(rows) == 2

            assert {
                row["id"] for row in rows
            } == {
                str(order_id)
                for order_id, customer_id
                in EXPECTED_OWNERS.items()
                if customer_id == owner_id
            }

        print("PASS 16: Administrator collection access allowed")


        # TEST 17: Support cannot access restricted resources.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                403,
                token=support_token,
                payload=payload,
            )

        print("PASS 17: Unassigned support access denied")


        # TEST 18: Customer cannot create another customer.

        for token in (token_a, token_b):

            await expect_status(
                client, "POST", "/customers", 403,
                token=token,
                payload=customer_payload,
            )

        print("PASS 18: Unauthorized customer creation blocked")


        # TEST 19: Customer cannot create orders.

        for token in (token_a, token_b):

            await expect_status(
                client, "POST", "/orders", 403,
                token=token,
                payload=order_payload,
            )

        print("PASS 19: Unauthorized order creation blocked")


        # TEST 20: Customer cannot inspect internal safety policy.

        for token in (token_a, token_b):

            await expect_status(
                client, "POST", "/safety/check", 403,
                token=token,
                payload=safety_payload,
            )

        print("PASS 20: Customer safety policy access denied")


        # TEST 21: Administrator safety policy access.

        response = await expect_status(
            client, "POST", "/safety/check", 200,
            token=admin_token,
            payload=safety_payload,
        )

        assert (
            response.json()["decision"]
            == "require_approval"
        )

        print("PASS 21: Administrator safety policy access allowed")


        # TEST 22: Invalid initial order status.

        for invalid_status in (
            "cancelled",
            "delivered",
            "completed",
            "invalid",
        ):

            await expect_status(
                client, "POST", "/orders", 422,
                token=admin_token,
                payload={
                    **order_payload,
                    "status": invalid_status,
                },
            )

        print("PASS 22: Invalid order status injection blocked")


        # TEST 23: Missing resources.

        for path in (
            f"/customers/{MISSING_ID}",
            f"/orders/{MISSING_ID}",
            f"/orders/customer/{MISSING_ID}",
        ):

            await expect_status(
                client, "GET", path, 404,
                token=admin_token,
            )

        print("PASS 23: Missing resources return generic 404")


        # TEST 24: Missing and inaccessible order responses match.

        foreign = await expect_status(
            client, "GET", order_path_b, 404,
            token=token_a,
        )

        missing = await expect_status(
            client, "GET", f"/orders/{MISSING_ID}", 404,
            token=token_a,
        )

        assert foreign.json() == missing.json()

        assert (
            foreign.headers.get("Cache-Control")
            == missing.headers.get("Cache-Control")
            == "no-store"
        )

        print("PASS 24: Resource existence disclosure reduced")


        # TEST 25: Query parameter cannot override ownership.

        await expect_status(
            client,
            "GET",
            f"{order_path_b}?customer_id={CUSTOMER_B_ID}",
            404,
            token=token_a,
        )

        print("PASS 25: Customer identity override blocked")


        # TEST 26: Successful responses disable caching.

        for path in (
            customer_path_a,
            order_path_a,
            collection_a,
        ):

            response = await expect_status(
                client, "GET", path, 200,
                token=token_a,
            )

            assert (
                response.headers.get("Cache-Control")
                == "no-store"
            )

        print("PASS 26: Private resource caching disabled")


        # TEST 27: Deactivated account denied.

        await set_active(USER_A_ID, False)

        for path in (
            customer_path_a,
            order_path_a,
            collection_a,
        ):

            await expect_status(
                client, "GET", path, 401,
                token=token_a,
            )

        print("PASS 27: Deactivated customer JWT denied")


        # TEST 28: Current activation state enforced.

        await set_active(USER_A_ID, True)

        await expect_status(
            client, "GET", customer_path_a, 200,
            token=token_a,
        )

        await expect_status(
            client, "GET", customer_path_b, 404,
            token=token_a,
        )

        print("PASS 28: Reactivation preserves ownership restrictions")


    # TEST 29: Verify database state remained unchanged.

    async with SessionLocal() as db:

        result = await db.execute(
            select(Order).where(
                Order.customer_id.in_(CUSTOMER_IDS)
            )
        )

        orders = result.scalars().all()

        assert len(orders) == 4

        assert {order.id for order in orders} == set(ORDER_IDS)

        for order in orders:

            assert order.customer_id == EXPECTED_OWNERS[order.id]

            assert order.status == "pending"

            assert order.amount == Decimal("500.00")

        result = await db.execute(
            select(Customer).where(
                Customer.email == customer_payload["email"]
            )
        )

        assert result.scalar_one_or_none() is None

    print("PASS 29: Unauthorized requests preserved database state")

    print("\nALL 29 CUSTOMER AND ORDER AUTHORIZATION TESTS PASSED")


# =========================================================
# CLEANUP SYNTHETIC RECORDS
# =========================================================

async def cleanup():

    async with SessionLocal() as db:

        async with db.begin():

            await db.execute(
                delete(Order).where(
                    Order.id.in_(ORDER_IDS)
                )
            )

            await db.execute(
                delete(User).where(
                    User.id.in_(USER_IDS)
                )
            )

            await db.execute(
                delete(Customer).where(
                    Customer.id.in_(CUSTOMER_IDS)
                )
            )

    print("PASS: Synthetic authorization fixtures cleaned up")


# =========================================================
# MAIN ENTRY POINT
# =========================================================

async def main():

    engine.echo = False

    logging.getLogger(
        "sqlalchemy.engine"
    ).setLevel(logging.WARNING)

    try:

        await create_fixtures()

        await run_tests()

    finally:

        try:

            await cleanup()

        finally:

            await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())
