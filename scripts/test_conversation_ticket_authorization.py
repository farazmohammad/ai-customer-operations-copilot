import asyncio
import logging
import secrets

from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from app.main import app

from app.database.models import (
    Customer,
    User,
    Conversation,
    Message,
    Ticket,
)

from app.database.session import SessionLocal, engine

from app.core.jwt_security import create_access_token
from app.core.password_security import hash_password


# =========================================================
# ISOLATED FIXTURE IDENTITIES
# =========================================================

PREFIX = uuid4().hex

CUSTOMER_A = uuid4()
CUSTOMER_B = uuid4()

USER_A = uuid4()
USER_B = uuid4()

ADMIN = uuid4()
SUPPORT = uuid4()

CONVERSATION_A = uuid4()
CONVERSATION_B = uuid4()

MESSAGE_A = uuid4()
MESSAGE_B = uuid4()

TICKET_A = uuid4()
TICKET_B = uuid4()

INVALID_TICKET = uuid4()

MISSING = uuid4()

CUSTOMER_IDS = [CUSTOMER_A, CUSTOMER_B]

USER_IDS = [USER_A, USER_B, ADMIN, SUPPORT]


# =========================================================
# CREATE DATABASE FIXTURES
# =========================================================

async def create_fixtures():

    password_hash = await asyncio.to_thread(
        hash_password,
        secrets.token_urlsafe(32),
    )

    async with SessionLocal() as db:

        async with db.begin():

            for customer_id, suffix in (
                (CUSTOMER_A, "a"),
                (CUSTOMER_B, "b"),
            ):

                db.add(
                    Customer(
                        id=customer_id,
                        name=f"Conversation Test {suffix}",
                        email=f"{PREFIX}-{suffix}@example.com",
                        phone=customer_id.hex[:20],
                    )
                )

            await db.flush()

            for user_id, role, owner, suffix in (
                (USER_A, "customer", CUSTOMER_A, "a"),
                (USER_B, "customer", CUSTOMER_B, "b"),
                (ADMIN, "admin", None, "admin"),
                (SUPPORT, "support", None, "support"),
            ):

                db.add(
                    User(
                        id=user_id,
                        email=f"{PREFIX}-{suffix}@example.com",
                        password_hash=password_hash,
                        role=role,
                        customer_id=owner,
                        is_active=True,
                    )
                )

            db.add_all([
                Conversation(
                    id=CONVERSATION_A,
                    customer_id=CUSTOMER_A,
                    channel="chat",
                    status="active",
                ),
                Conversation(
                    id=CONVERSATION_B,
                    customer_id=CUSTOMER_B,
                    channel="chat",
                    status="active",
                ),
            ])

            await db.flush()

            db.add_all([
                Message(
                    id=MESSAGE_A,
                    conversation_id=CONVERSATION_A,
                    role="user",
                    content="Private synthetic message A",
                ),
                Message(
                    id=MESSAGE_B,
                    conversation_id=CONVERSATION_B,
                    role="user",
                    content="Private synthetic message B",
                ),
                Ticket(
                    id=TICKET_A,
                    customer_id=CUSTOMER_A,
                    conversation_id=CONVERSATION_A,
                    subject="Synthetic ticket A",
                    description="Private description A",
                    status="open",
                    priority="normal",
                ),
                Ticket(
                    id=TICKET_B,
                    customer_id=CUSTOMER_B,
                    conversation_id=CONVERSATION_B,
                    subject="Synthetic ticket B",
                    description="Private description B",
                    status="open",
                    priority="normal",
                ),
                Ticket(
                    id=INVALID_TICKET,
                    customer_id=CUSTOMER_A,
                    conversation_id=CONVERSATION_B,
                    subject="Inconsistent historical ticket",
                    description="Synthetic relationship test",
                    status="open",
                    priority="normal",
                ),
            ])

    print("PASS: Isolated database fixtures created")


# =========================================================
# HTTP RESPONSE VERIFICATION
# =========================================================

async def expect(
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

    kwargs = {"headers": headers}

    if payload is not None:
        kwargs["json"] = payload

    response = await client.request(
        method,
        path,
        **kwargs,
    )

    assert response.status_code == expected, (
        f"{method} {path}: "
        f"expected {expected}, received {response.status_code}"
    )

    if expected == 401:

        assert response.headers.get(
            "WWW-Authenticate"
        ) == "Bearer"

    if expected == 404:

        assert response.json() == {
            "detail": "Resource not found."
        }

    if expected in (200, 201, 401, 403, 404):

        assert response.headers.get(
            "Cache-Control"
        ) == "no-store"

    return response


# =========================================================
# CHANGE SYNTHETIC ACCOUNT STATE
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

    token_a = create_access_token(USER_A)
    token_b = create_access_token(USER_B)

    admin_token = create_access_token(ADMIN)
    support_token = create_access_token(SUPPORT)

    conv_a = f"/conversations/{CONVERSATION_A}"
    conv_b = f"/conversations/{CONVERSATION_B}"

    messages_a = f"{conv_a}/messages"
    messages_b = f"{conv_b}/messages"

    ticket_a = f"/tickets/{TICKET_A}"
    ticket_b = f"/tickets/{TICKET_B}"

    collection_a = f"/tickets/customer/{CUSTOMER_A}"
    collection_b = f"/tickets/customer/{CUSTOMER_B}"

    conversation_payload = {
        "customer_id": str(CUSTOMER_A),
        "channel": "chat",
    }

    message_payload = {
        "content": "Authorized synthetic message",
    }

    ticket_payload = {
        "customer_id": str(CUSTOMER_A),
        "conversation_id": str(CONVERSATION_A),
        "subject": "Authorized synthetic ticket",
        "description": "Synthetic support request",
    }

    endpoints = [
        ("POST", "/conversations", conversation_payload),
        ("GET", conv_a, None),
        ("POST", messages_a, message_payload),
        ("GET", messages_a, None),
        ("POST", "/tickets", ticket_payload),
        ("GET", ticket_a, None),
        ("GET", collection_a, None),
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

        for method, path, payload in endpoints:

            await expect(
                client, method, path, 401,
                payload=payload,
            )

        print("PASS 01: All seven endpoints require JWT")


        # TEST 2: Invalid authentication.

        for method, path, payload in endpoints:

            await expect(
                client, method, path, 401,
                token="invalid-test-token",
                payload=payload,
            )

        print("PASS 02: Invalid JWT rejected")


        # TEST 3: Support denied everywhere.

        for method, path, payload in endpoints:

            await expect(
                client, method, path, 403,
                token=support_token,
                payload=payload,
            )

        print("PASS 03: Unassigned support access denied")


        # TEST 4: Own conversation retrieval.

        for path, token, owner in (
            (conv_a, token_a, CUSTOMER_A),
            (conv_b, token_b, CUSTOMER_B),
        ):

            response = await expect(
                client, "GET", path, 200,
                token=token,
            )

            assert response.json()["customer_id"] == str(owner)

        print("PASS 04: Own conversations accessible")


        # TEST 5: Cross-customer conversations.

        await expect(
            client, "GET", conv_b, 404,
            token=token_a,
        )

        await expect(
            client, "GET", conv_a, 404,
            token=token_b,
        )

        print("PASS 05: Cross-customer conversations denied")


        # TEST 6: Own conversation creation.

        response = await expect(
            client, "POST", "/conversations", 201,
            token=token_a,
            payload=conversation_payload,
        )

        created_conversation = response.json()

        assert created_conversation["customer_id"] == str(CUSTOMER_A)
        assert created_conversation["status"] == "active"

        new_conversation_id = created_conversation["id"]

        print("PASS 06: Customer creates own conversation")


        # TEST 7: Foreign conversation creation.

        await expect(
            client, "POST", "/conversations", 404,
            token=token_b,
            payload=conversation_payload,
        )

        print("PASS 07: Conversation identity injection blocked")


        # TEST 8: Administrator creates conversation.

        response = await expect(
            client, "POST", "/conversations", 201,
            token=admin_token,
            payload={
                "customer_id": str(CUSTOMER_B),
            },
        )

        assert response.json()["customer_id"] == str(CUSTOMER_B)

        print("PASS 08: Administrator conversation creation allowed")


        # TEST 9: Own message history.

        for path, token, message_id in (
            (messages_a, token_a, MESSAGE_A),
            (messages_b, token_b, MESSAGE_B),
        ):

            response = await expect(
                client, "GET", path, 200,
                token=token,
            )

            assert len(response.json()) == 1

            assert response.json()[0]["id"] == str(message_id)

        print("PASS 09: Own message history isolated")


        # TEST 10: Foreign message history.

        await expect(
            client, "GET", messages_b, 404,
            token=token_a,
        )

        await expect(
            client, "GET", messages_a, 404,
            token=token_b,
        )

        print("PASS 10: Foreign message history denied")


        # TEST 11: Authorized message creation.

        response = await expect(
            client, "POST", messages_a, 201,
            token=token_a,
            payload=message_payload,
        )

        created_message = response.json()

        assert created_message["role"] == "user"

        assert created_message["conversation_id"] == str(
            CONVERSATION_A
        )

        assert created_message["content"] == message_payload["content"]

        print("PASS 11: Authorized user message persisted")


        # TEST 12: Foreign message creation.

        await expect(
            client, "POST", messages_b, 404,
            token=token_a,
            payload=message_payload,
        )

        print("PASS 12: Cross-customer message creation blocked")


        # TEST 13: Privileged message roles.

        for role in (
            "assistant",
            "system",
            "admin",
            "tool",
            "developer",
        ):

            await expect(
                client, "POST", messages_a, 422,
                token=token_a,
                payload={
                    "role": role,
                    "content": "Synthetic impersonation attempt",
                },
            )

        print("PASS 13: Privileged message impersonation blocked")


        # TEST 14: Administrator cannot impersonate customer.

        await expect(
            client, "POST", messages_a, 403,
            token=admin_token,
            payload=message_payload,
        )

        print("PASS 14: Administrator message impersonation denied")


        # TEST 15: Administrator reads conversations and messages.

        for path in (
            conv_a,
            conv_b,
            messages_a,
            messages_b,
        ):

            await expect(
                client, "GET", path, 200,
                token=admin_token,
            )

        print("PASS 15: Administrator conversation reads allowed")


        # TEST 16: Own ticket creation.

        response = await expect(
            client, "POST", "/tickets", 201,
            token=token_a,
            payload=ticket_payload,
        )

        created_ticket = response.json()

        assert created_ticket["customer_id"] == str(CUSTOMER_A)

        assert created_ticket["conversation_id"] == str(
            CONVERSATION_A
        )

        assert created_ticket["status"] == "open"
        assert created_ticket["priority"] == "normal"

        print("PASS 16: Own ticket creation allowed")


        # TEST 17: Foreign customer ticket creation.

        await expect(
            client, "POST", "/tickets", 404,
            token=token_b,
            payload=ticket_payload,
        )

        print("PASS 17: Ticket identity injection blocked")


        # TEST 18: Cross-customer conversation relationship.

        await expect(
            client, "POST", "/tickets", 404,
            token=token_a,
            payload={
                **ticket_payload,
                "conversation_id": str(CONVERSATION_B),
            },
        )

        print("PASS 18: Foreign conversation attachment blocked")


        # TEST 19: Administrator cannot create inconsistent links.

        await expect(
            client, "POST", "/tickets", 404,
            token=admin_token,
            payload={
                **ticket_payload,
                "conversation_id": str(CONVERSATION_B),
            },
        )

        print("PASS 19: Admin cannot bypass relationship validation")


        # TEST 20: Customer priority escalation.

        for priority in ("low", "high", "urgent"):

            await expect(
                client, "POST", "/tickets", 403,
                token=token_a,
                payload={
                    **ticket_payload,
                    "priority": priority,
                },
            )

        print("PASS 20: Unauthorized ticket priority blocked")


        # TEST 21: Administrator priority assignment.

        response = await expect(
            client, "POST", "/tickets", 201,
            token=admin_token,
            payload={
                "customer_id": str(CUSTOMER_B),
                "conversation_id": str(CONVERSATION_B),
                "subject": "Synthetic administrator ticket",
                "description": "Authorized escalation",
                "priority": "urgent",
            },
        )

        assert response.json()["priority"] == "urgent"

        print("PASS 21: Administrator escalation permitted")


        # TEST 22: Ticket without conversation.

        response = await expect(
            client, "POST", "/tickets", 201,
            token=token_a,
            payload={
                **ticket_payload,
                "conversation_id": None,
            },
        )

        assert response.json()["conversation_id"] is None

        print("PASS 22: Standalone customer ticket permitted")


        # TEST 23: Ticket status injection.

        await expect(
            client, "POST", "/tickets", 422,
            token=token_a,
            payload={
                **ticket_payload,
                "status": "resolved",
            },
        )

        print("PASS 23: Ticket status injection blocked")


        # TEST 24: Own ticket retrieval.

        for path, token, owner in (
            (ticket_a, token_a, CUSTOMER_A),
            (ticket_b, token_b, CUSTOMER_B),
        ):

            response = await expect(
                client, "GET", path, 200,
                token=token,
            )

            assert response.json()["customer_id"] == str(owner)

        print("PASS 24: Own tickets accessible")


        # TEST 25: Foreign ticket retrieval.

        await expect(
            client, "GET", ticket_b, 404,
            token=token_a,
        )

        await expect(
            client, "GET", ticket_a, 404,
            token=token_b,
        )

        print("PASS 25: Foreign tickets denied")


        # TEST 26: Historical inconsistent ticket hidden.

        for token in (token_a, admin_token):

            await expect(
                client,
                "GET",
                f"/tickets/{INVALID_TICKET}",
                404,
                token=token,
            )

        print("PASS 26: Inconsistent historical ticket hidden")


        # TEST 27: Own ticket collections.

        response = await expect(
            client, "GET", collection_a, 200,
            token=token_a,
        )

        rows = response.json()

        assert len(rows) == 3

        assert all(
            row["customer_id"] == str(CUSTOMER_A)
            for row in rows
        )

        assert str(INVALID_TICKET) not in {
            row["id"] for row in rows
        }

        response = await expect(
            client, "GET", collection_b, 200,
            token=token_b,
        )

        rows = response.json()

        assert len(rows) == 2

        assert all(
            row["customer_id"] == str(CUSTOMER_B)
            for row in rows
        )

        print("PASS 27: Ticket collections isolated and filtered")


        # TEST 28: Foreign ticket collections.

        await expect(
            client, "GET", collection_b, 404,
            token=token_a,
        )

        await expect(
            client, "GET", collection_a, 404,
            token=token_b,
        )

        print("PASS 28: Cross-customer ticket collections denied")


        # TEST 29: Administrator ticket reads.

        for path in (
            ticket_a,
            ticket_b,
            collection_a,
            collection_b,
        ):

            await expect(
                client, "GET", path, 200,
                token=admin_token,
            )

        print("PASS 29: Administrator ticket access allowed")


        # TEST 30: Missing resources.

        for path in (
            f"/conversations/{MISSING}",
            f"/conversations/{MISSING}/messages",
            f"/tickets/{MISSING}",
            f"/tickets/customer/{MISSING}",
        ):

            await expect(
                client, "GET", path, 404,
                token=admin_token,
            )

        print("PASS 30: Missing resources return generic 404")


        # TEST 31: Missing conversation attachment.

        await expect(
            client, "POST", "/tickets", 404,
            token=token_a,
            payload={
                **ticket_payload,
                "conversation_id": str(MISSING),
            },
        )

        print("PASS 31: Nonexistent conversation link rejected")


        # TEST 32: Query parameter identity override.

        await expect(
            client,
            "GET",
            f"{messages_b}?customer_id={CUSTOMER_B}",
            404,
            token=token_a,
        )

        print("PASS 32: Query identity override blocked")


        # TEST 33: Empty conversation history.

        response = await expect(
            client,
            "GET",
            f"/conversations/{new_conversation_id}/messages",
            200,
            token=token_a,
        )

        assert response.json() == []

        print("PASS 33: Authorized empty history returned")


        # TEST 34: Deactivated customer.

        await set_active(USER_A, False)

        for method, path, payload in endpoints:

            await expect(
                client, method, path, 401,
                token=token_a,
                payload=payload,
            )

        print("PASS 34: Deactivated account denied everywhere")


        # TEST 35: Reactivation preserves ownership.

        await set_active(USER_A, True)

        await expect(
            client, "GET", conv_a, 200,
            token=token_a,
        )

        await expect(
            client, "GET", conv_b, 404,
            token=token_a,
        )

        print("PASS 35: Current account state enforced")


    # TEST 36: Verify persisted database integrity.

    async with SessionLocal() as db:

        conversations = (
            await db.execute(
                select(Conversation).where(
                    Conversation.customer_id.in_(CUSTOMER_IDS)
                )
            )
        ).scalars().all()

        assert len(conversations) == 4

        conversation_ids = [
            conversation.id
            for conversation in conversations
        ]

        messages = (
            await db.execute(
                select(Message).where(
                    Message.conversation_id.in_(
                        conversation_ids
                    )
                )
            )
        ).scalars().all()

        assert len(messages) == 3

        assert all(
            message.role == "user"
            for message in messages
        )

        assert sum(
            message.conversation_id == CONVERSATION_B
            for message in messages
        ) == 1

        assert any(
            str(message.id) == created_message["id"]
            and message.content == message_payload["content"]
            for message in messages
        )

        tickets = (
            await db.execute(
                select(Ticket).where(
                    Ticket.customer_id.in_(CUSTOMER_IDS)
                )
            )
        ).scalars().all()

        assert len(tickets) == 6

        assert all(
            ticket.status == "open"
            for ticket in tickets
        )

        owners = {
            conversation.id: conversation.customer_id
            for conversation in conversations
        }

        inconsistent_ids = {
            ticket.id
            for ticket in tickets
            if (
                ticket.conversation_id is not None
                and owners.get(ticket.conversation_id)
                != ticket.customer_id
            )
        }

        assert inconsistent_ids == {INVALID_TICKET}

    print("PASS 36: Database integrity and message roles preserved")

    print("\nALL 36 CONVERSATION AND TICKET AUTHORIZATION TESTS PASSED")


# =========================================================
# CLEANUP SYNTHETIC RECORDS
# =========================================================

async def cleanup():

    async with SessionLocal() as db:

        async with db.begin():

            conversation_ids = select(
                Conversation.id
            ).where(
                Conversation.customer_id.in_(CUSTOMER_IDS)
            )

            await db.execute(
                delete(Ticket).where(
                    Ticket.customer_id.in_(CUSTOMER_IDS)
                )
            )

            await db.execute(
                delete(Message).where(
                    Message.conversation_id.in_(
                        conversation_ids
                    )
                )
            )

            await db.execute(
                delete(Conversation).where(
                    Conversation.customer_id.in_(CUSTOMER_IDS)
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
