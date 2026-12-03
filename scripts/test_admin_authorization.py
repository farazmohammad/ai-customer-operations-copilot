import asyncio
import json
import logging

from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from sqlalchemy import delete, update

from app.main import app

from app.database.models import (
    User,
    Customer,
    AgentAction,
)

from app.database.session import (
    SessionLocal,
    engine,
)

from app.core.jwt_security import create_access_token

from app.core.password_security import hash_password


PREFIX = uuid4().hex

CUSTOMER_ID = uuid4()
CUSTOMER_USER_ID = uuid4()
ADMIN_ID = uuid4()
SUPPORT_ID = uuid4()
INACTIVE_ADMIN_ID = uuid4()
ACTION_ID = uuid4()
MISSING_ID = uuid4()
DELETED_USER_ID = uuid4()

USER_IDS = [
    CUSTOMER_USER_ID,
    ADMIN_ID,
    SUPPORT_ID,
    INACTIVE_ADMIN_ID,
    DELETED_USER_ID,
]

TEST_PASSWORD = "SyntheticAuthorizationPassword123!"


# ---------------------------------------------------------
# Create isolated database fixtures
# ---------------------------------------------------------

async def create_fixtures():

    password_hash = await asyncio.to_thread(
        hash_password,
        TEST_PASSWORD,
    )

    async with SessionLocal() as db:

        async with db.begin():

            customer = Customer(
                id=CUSTOMER_ID,
                name="Authorization Test Customer",
                email=f"{PREFIX}-customer@example.com",
                phone=CUSTOMER_ID.hex[:20],
            )

            db.add(customer)

            await db.flush()

            accounts = [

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

                User(
                    id=CUSTOMER_USER_ID,
                    email=f"{PREFIX}-customer@example.com",
                    password_hash=password_hash,
                    role="customer",
                    customer_id=CUSTOMER_ID,
                    is_active=True,
                ),

                User(
                    id=INACTIVE_ADMIN_ID,
                    email=f"{PREFIX}-inactive@example.com",
                    password_hash=password_hash,
                    role="admin",
                    customer_id=None,
                    is_active=False,
                ),

                User(
                    id=DELETED_USER_ID,
                    email=f"{PREFIX}-deleted@example.com",
                    password_hash=password_hash,
                    role="admin",
                    customer_id=None,
                    is_active=True,
                ),
            ]

            db.add_all(accounts)

            action = AgentAction(
                id=ACTION_ID,
                conversation_id=None,
                action_type="cancel_order",
                risk_level="high",
                status="pending",
                input_data=json.dumps({
                    "customer_id": str(CUSTOMER_ID),
                    "order_number": 1001,
                    "password": "synthetic-secret-password",
                }),
                result_data=json.dumps({
                    "execution_status": "pending",
                    "execution_token": "synthetic-raw-token",
                    "execution_token_hash": "synthetic-token-hash",
                    "tool_result": {
                        "secret": "synthetic-nested-secret",
                    },
                }),
            )

            db.add(action)

    print("PASS: Isolated authorization fixtures created")


# ---------------------------------------------------------
# Generate authorization header
# ---------------------------------------------------------

def bearer(token):

    return {
        "Authorization": f"Bearer {token}"
    }


# ---------------------------------------------------------
# Verify HTTP response
# ---------------------------------------------------------

async def expect_status(
    client,
    method,
    path,
    expected_status,
    *,
    token=None,
    payload=None,
):

    headers = {}

    if token is not None:

        headers = bearer(token)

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

    assert response.status_code == expected_status, (
        f"{method} {path}: "
        f"expected HTTP {expected_status}, "
        f"received HTTP {response.status_code}"
    )

    if expected_status == 401:

        assert (
            response.headers.get("WWW-Authenticate")
            == "Bearer"
        )

    return response


# ---------------------------------------------------------
# Modify current account state
# ---------------------------------------------------------

async def update_account(user_id, **values):

    async with SessionLocal() as db:

        async with db.begin():

            result = await db.execute(
                update(User)
                .where(User.id == user_id)
                .values(**values)
            )

            assert result.rowcount == 1


# ---------------------------------------------------------
# Delete synthetic account
# ---------------------------------------------------------

async def delete_account(user_id):

    async with SessionLocal() as db:

        async with db.begin():

            await db.execute(
                delete(User).where(
                    User.id == user_id
                )
            )


# ---------------------------------------------------------
# Execute HTTP authorization tests
# ---------------------------------------------------------

async def run_tests():

    admin_token = create_access_token(ADMIN_ID)

    support_token = create_access_token(SUPPORT_ID)

    customer_token = create_access_token(
        CUSTOMER_USER_ID
    )

    inactive_token = create_access_token(
        INACTIVE_ADMIN_ID
    )

    nonexistent_token = create_access_token(
        MISSING_ID
    )

    deleted_token = create_access_token(
        DELETED_USER_ID
    )

    protected_endpoints = [

        (
            "GET",
            "/approvals/pending",
            None,
        ),

        (
            "GET",
            f"/approvals/{MISSING_ID}",
            None,
        ),

        (
            "POST",
            f"/approvals/{MISSING_ID}/approve",
            {"reason": "Synthetic approval"},
        ),

        (
            "POST",
            f"/approvals/{MISSING_ID}/reject",
            {"reason": "Synthetic rejection"},
        ),

        (
            "GET",
            f"/agent-actions/{ACTION_ID}",
            None,
        ),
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


        # TEST 1: Missing authentication.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                401,
                payload=payload,
            )

        print("PASS: All protected endpoints require JWT")


        # TEST 2: Invalid access token.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                401,
                token="invalid-test-token",
                payload=payload,
            )

        print("PASS: Invalid JWT rejected everywhere")


        # TEST 3: Customer role denied.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                403,
                token=customer_token,
                payload=payload,
            )

        print("PASS: Customer denied administrative access")


        # TEST 4: Support role denied.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                403,
                token=support_token,
                payload=payload,
            )

        print("PASS: Support denied administrative access")


        # TEST 5: Administrator can list approvals.

        response = await expect_status(
            client,
            "GET",
            "/approvals/pending",
            200,
            token=admin_token,
        )

        assert isinstance(response.json(), list)

        print("PASS: Administrator approval listing allowed")


        # TEST 6: Inactive administrator denied.

        for method, path, payload in protected_endpoints:

            await expect_status(
                client,
                method,
                path,
                401,
                token=inactive_token,
                payload=payload,
            )

        print("PASS: Inactive administrator denied")


        # TEST 7: Valid JWT for nonexistent account.

        await expect_status(
            client,
            "GET",
            "/approvals/pending",
            401,
            token=nonexistent_token,
        )

        print("PASS: Nonexistent account denied")


        # TEST 8: Administrator reaches resource lookup.

        await expect_status(
            client,
            "GET",
            f"/approvals/{MISSING_ID}",
            404,
            token=admin_token,
        )

        print("PASS: Missing approval returns 404")


        # TEST 9: Authorized approval endpoint reached.
        # Uses nonexistent approval ID to prevent execution.

        await expect_status(
            client,
            "POST",
            f"/approvals/{MISSING_ID}/approve",
            404,
            token=admin_token,
            payload={
                "reason": "Synthetic approval"
            },
        )

        print("PASS: Admin reaches approval handler safely")


        # TEST 10: Authorized rejection endpoint reached.

        await expect_status(
            client,
            "POST",
            f"/approvals/{MISSING_ID}/reject",
            404,
            token=admin_token,
            payload={
                "reason": "Synthetic rejection"
            },
        )

        print("PASS: Admin reaches rejection handler safely")


        # TEST 11: Spoofed approver identity rejected.

        await expect_status(
            client,
            "POST",
            f"/approvals/{MISSING_ID}/approve",
            422,
            token=admin_token,
            payload={
                "approved_by": "fake-admin",
                "reason": "Synthetic approval",
            },
        )

        print("PASS: HTTP approver impersonation rejected")


        # TEST 12: Spoofed rejector identity rejected.

        await expect_status(
            client,
            "POST",
            f"/approvals/{MISSING_ID}/reject",
            422,
            token=admin_token,
            payload={
                "rejected_by": "fake-admin",
                "reason": "Synthetic rejection",
            },
        )

        print("PASS: HTTP rejector impersonation rejected")


        # TEST 13: Administrator reads action audit.

        response = await expect_status(
            client,
            "GET",
            f"/agent-actions/{ACTION_ID}",
            200,
            token=admin_token,
        )

        data = response.json()

        assert data["id"] == str(ACTION_ID)

        assert data["input_data"]["order_number"] == 1001

        assert (
            data["result_data"]["execution_status"]
            == "pending"
        )

        print("PASS: Administrator audit access allowed")


        # TEST 14: Sensitive audit data excluded.

        serialized = response.text

        for forbidden in (

            "execution_token_hash",
            '"execution_token"',
            "synthetic-raw-token",
            "synthetic-token-hash",
            "synthetic-secret-password",
            "synthetic-nested-secret",
            '"password"',

        ):

            assert forbidden not in serialized

        assert (
            response.headers.get("Cache-Control")
            == "no-store"
        )

        print("PASS: Sensitive audit metadata excluded")


        # TEST 15: Missing agent action.

        await expect_status(
            client,
            "GET",
            f"/agent-actions/{MISSING_ID}",
            404,
            token=admin_token,
        )

        print("PASS: Missing agent action returns 404")


        # TEST 16: Direct audit creation removed.

        response = await client.post(
            "/agent-actions",
            headers=bearer(admin_token),
            json={},
        )

        assert response.status_code in (404, 405)

        print("PASS: Direct audit creation unavailable")


        # TEST 17: Deactivate account after token issuance.

        await update_account(
            ADMIN_ID,
            is_active=False,
        )

        await expect_status(
            client,
            "GET",
            "/approvals/pending",
            401,
            token=admin_token,
        )

        print("PASS: Existing JWT denied after deactivation")


        # TEST 18: Reactivate the same account.

        await update_account(
            ADMIN_ID,
            is_active=True,
        )

        await expect_status(
            client,
            "GET",
            "/approvals/pending",
            200,
            token=admin_token,
        )

        print("PASS: Current activation state enforced")


        # TEST 19: Change administrator role after issuance.

        await update_account(
            ADMIN_ID,
            role="support",
        )

        await expect_status(
            client,
            "GET",
            "/approvals/pending",
            403,
            token=admin_token,
        )

        print("PASS: Current database role enforced")


        # TEST 20: Restore administrator role.

        await update_account(
            ADMIN_ID,
            role="admin",
        )

        await expect_status(
            client,
            "GET",
            "/approvals/pending",
            200,
            token=admin_token,
        )

        print("PASS: Restored administrator role enforced")


        # TEST 21: Delete account after token issuance.

        await expect_status(
            client,
            "GET",
            "/auth/me",
            200,
            token=deleted_token,
        )

        await delete_account(DELETED_USER_ID)

        await expect_status(
            client,
            "GET",
            "/approvals/pending",
            401,
            token=deleted_token,
        )

        print("PASS: Deleted account cannot reuse JWT")


        # TEST 22: Verify audit record was not modified.

        async with SessionLocal() as db:

            action = await db.get(
                AgentAction,
                ACTION_ID,
            )

            assert action is not None

            assert action.status == "pending"

            assert action.completed_at is None

            assert (
                json.loads(action.result_data)
                ["execution_token_hash"]
                == "synthetic-token-hash"
            )

        print("PASS: Authorization tests preserved audit state")


    print(
        "\nALL 22 ADMIN AUTHORIZATION TESTS PASSED"
    )


# ---------------------------------------------------------
# Clean up only synthetic test fixtures
# ---------------------------------------------------------

async def cleanup():

    async with SessionLocal() as db:

        async with db.begin():

            await db.execute(
                delete(AgentAction).where(
                    AgentAction.id == ACTION_ID
                )
            )

            await db.execute(
                delete(User).where(
                    User.id.in_(USER_IDS)
                )
            )

            await db.execute(
                delete(Customer).where(
                    Customer.id == CUSTOMER_ID
                )
            )

    print("PASS: Synthetic authorization records cleaned up")


# ---------------------------------------------------------
# Main entry point
# ---------------------------------------------------------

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
