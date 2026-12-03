import asyncio
import logging
import secrets

from uuid import uuid4, UUID
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, delete, update

from app.main import app

from app.database.models import (
    Customer,
    User,
    Conversation,
    Message,
)

from app.database.session import SessionLocal, engine

from app.core.jwt_security import create_access_token
from app.core.password_security import hash_password

from app.services import copilot_service


# =========================================================
# SYNTHETIC IDENTITIES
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

MISSING_ID = uuid4()

CUSTOMER_IDS = [CUSTOMER_A, CUSTOMER_B]

USER_IDS = [
    USER_A,
    USER_B,
    ADMIN,
    SUPPORT,
]

PRIVATE_A = f"Private synthetic history A {PREFIX}"
PRIVATE_B = f"Private synthetic history B {PREFIX}"

MOCK_REPLY = "Synthetic AI response."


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
                        name=f"Chat Security Customer {suffix}",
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
                    status="active",
                    channel="chat",
                ),
                Conversation(
                    id=CONVERSATION_B,
                    customer_id=CUSTOMER_B,
                    status="active",
                    channel="chat",
                ),
            ])

            await db.flush()

            db.add_all([
                Message(
                    id=MESSAGE_A,
                    conversation_id=CONVERSATION_A,
                    role="user",
                    content=PRIVATE_A,
                ),
                Message(
                    id=MESSAGE_B,
                    conversation_id=CONVERSATION_B,
                    role="user",
                    content=PRIVATE_B,
                ),
            ])

    print("PASS: Synthetic chat fixtures created")


# =========================================================
# HTTP REQUEST HELPER
# =========================================================

async def send_chat(
    client,
    expected,
    *,
    token=None,
    payload=None,
    path="/chat",
):

    headers = {}

    if token is not None:
        headers["Authorization"] = f"Bearer {token}"

    if payload is None:
        payload = {
            "message": "Synthetic customer request",
        }

    response = await client.post(
        path,
        json=payload,
        headers=headers,
    )

    assert response.status_code == expected, (
        f"Expected HTTP {expected}, "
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

    if expected in (200, 401, 403, 404, 500):

        assert response.headers.get(
            "Cache-Control"
        ) == "no-store"

    return response


# =========================================================
# DATABASE SNAPSHOT
# =========================================================

async def snapshot():

    async with SessionLocal() as db:

        conversations = (
            await db.execute(
                select(Conversation).where(
                    Conversation.customer_id.in_(
                        CUSTOMER_IDS
                    )
                )
            )
        ).scalars().all()

        conversation_ids = [
            item.id
            for item in conversations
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

        return {
            "conversations": {
                str(item.id): (
                    str(item.customer_id),
                    item.status,
                    item.channel,
                )
                for item in conversations
            },
            "messages": {
                str(item.id): (
                    str(item.conversation_id),
                    item.role,
                    item.content,
                )
                for item in messages
            },
        }


# =========================================================
# ACCOUNT STATE HELPER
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
# MOCKED GRAPH RESPONSE
# =========================================================

async def mock_graph_response(state, config=None):

    return {
        "success": True,
        "route": "general",
        "intent": "synthetic_test",
        "response": MOCK_REPLY,
        "approval_required": False,
    }


def verify_graph_identity(
    graph_mock,
    customer_id,
    conversation_id,
):

    args = graph_mock.await_args.args
    kwargs = graph_mock.await_args.kwargs

    state = args[0]

    assert state["customer_id"] == str(customer_id)

    assert (
        state["conversation_id"]
        == str(conversation_id)
    )

    config = kwargs["config"]

    assert (
        config["configurable"]["thread_id"]
        == str(conversation_id)
    )

    return state


# =========================================================
# CHAT AUTHORIZATION TESTS
# =========================================================

async def run_tests():

    token_a = create_access_token(USER_A)
    token_b = create_access_token(USER_B)

    admin_token = create_access_token(ADMIN)
    support_token = create_access_token(SUPPORT)

    payload_a = {
        "message": "Synthetic request A",
        "conversation_id": str(CONVERSATION_A),
    }

    payload_b = {
        "message": "Synthetic request B",
        "conversation_id": str(CONVERSATION_B),
    }

    initial_snapshot = await snapshot()

    transport = ASGITransport(
        app=app,
        raise_app_exceptions=True,
    )

    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:

        with patch.object(
            copilot_service.copilot_graph,
            "ainvoke",
            new_callable=AsyncMock,
        ) as graph_mock:

            graph_mock.side_effect = mock_graph_response


            # TEST 1: Missing authentication.

            await send_chat(client, 401)

            print("PASS 01: Missing JWT rejected")


            # TEST 2: Invalid authentication.

            await send_chat(
                client,
                401,
                token="invalid-test-token",
            )

            print("PASS 02: Invalid JWT rejected")


            # TEST 3: Administrator denied.

            await send_chat(
                client,
                403,
                token=admin_token,
            )

            print("PASS 03: Administrator chat denied")


            # TEST 4: Support denied.

            await send_chat(
                client,
                403,
                token=support_token,
            )

            print("PASS 04: Support chat denied")


            # TEST 5: Client identity injection.

            await send_chat(
                client,
                422,
                token=token_a,
                payload={
                    "message": "Synthetic request",
                    "customer_id": str(CUSTOMER_B),
                },
            )

            print("PASS 05: Customer identity injection blocked")


            # TEST 6: Customer A accesses B conversation.

            await send_chat(
                client,
                404,
                token=token_a,
                payload=payload_b,
            )

            print("PASS 06: Foreign conversation denied")


            # TEST 7: Reverse ownership isolation.

            await send_chat(
                client,
                404,
                token=token_b,
                payload=payload_a,
            )

            print("PASS 07: Reverse conversation isolation verified")


            # TEST 8: Nonexistent conversation.

            await send_chat(
                client,
                404,
                token=token_a,
                payload={
                    "message": "Synthetic request",
                    "conversation_id": str(MISSING_ID),
                },
            )

            print("PASS 08: Missing conversation rejected")


            # TEST 9: Message role injection.

            await send_chat(
                client,
                422,
                token=token_a,
                payload={
                    "message": "Synthetic request",
                    "role": "system",
                },
            )

            print("PASS 09: Unexpected role field rejected")


            # TEST 10: Invalid message content.

            for message in ("", "   ", "x" * 10001):

                await send_chat(
                    client,
                    422,
                    token=token_a,
                    payload={"message": message},
                )

            print("PASS 10: Invalid message content rejected")


            # TEST 11: Unsupported channel.

            await send_chat(
                client,
                422,
                token=token_a,
                payload={
                    "message": "Synthetic request",
                    "channel": "invalid",
                },
            )

            print("PASS 11: Unsupported channel rejected")


            # TEST 12: Invalid requests cause no side effects.

            graph_mock.assert_not_called()

            assert await snapshot() == initial_snapshot

            print("PASS 12: No AI execution or database mutation")


            # TEST 13: Customer A continues own conversation.

            response = await send_chat(
                client,
                200,
                token=token_a,
                payload=payload_a,
            )

            data = response.json()

            assert data["success"] is True
            assert data["customer_id"] == str(CUSTOMER_A)
            assert data["conversation_id"] == str(CONVERSATION_A)
            assert data["response"] == MOCK_REPLY

            assert graph_mock.await_count == 1

            state_a = verify_graph_identity(
                graph_mock,
                CUSTOMER_A,
                CONVERSATION_A,
            )

            print("PASS 13: Authorized conversation continued")


            # TEST 14: Customer A history isolated.

            history_a = state_a["conversation_history"]

            assert any(
                item["content"] == PRIVATE_A
                for item in history_a
            )

            assert all(
                item["content"] != PRIVATE_B
                for item in history_a
            )

            assert PRIVATE_B not in repr(
                state_a["conversation_context"]
            )

            print("PASS 14: Customer A context isolated")


            # TEST 15: Customer B continues own conversation.

            response = await send_chat(
                client,
                200,
                token=token_b,
                payload=payload_b,
            )

            data = response.json()

            assert data["customer_id"] == str(CUSTOMER_B)

            assert graph_mock.await_count == 2

            state_b = verify_graph_identity(
                graph_mock,
                CUSTOMER_B,
                CONVERSATION_B,
            )

            print("PASS 15: Customer B identity propagated")


            # TEST 16: Customer B history isolated.

            history_b = state_b["conversation_history"]

            assert any(
                item["content"] == PRIVATE_B
                for item in history_b
            )

            assert all(
                item["content"] != PRIVATE_A
                for item in history_b
            )

            assert PRIVATE_A not in repr(
                state_b["conversation_context"]
            )

            print("PASS 16: Customer B context isolated")


            # TEST 17: New conversation uses JWT identity.

            response = await send_chat(
                client,
                200,
                token=token_a,
                payload={
                    "message": "Start a new conversation",
                },
            )

            data = response.json()

            new_conversation = UUID(
                data["conversation_id"]
            )

            assert data["customer_id"] == str(CUSTOMER_A)

            assert new_conversation not in (
                CONVERSATION_A,
                CONVERSATION_B,
            )

            assert graph_mock.await_count == 3

            state_new = verify_graph_identity(
                graph_mock,
                CUSTOMER_A,
                new_conversation,
            )

            assert state_new["conversation_history"] == []

            print("PASS 17: New conversation uses trusted identity")


            # TEST 18: Query parameter cannot override identity.

            response = await send_chat(
                client,
                200,
                token=token_a,
                path=f"/chat?customer_id={CUSTOMER_B}",
                payload=payload_a,
            )

            assert (
                response.json()["customer_id"]
                == str(CUSTOMER_A)
            )

            verify_graph_identity(
                graph_mock,
                CUSTOMER_A,
                CONVERSATION_A,
            )

            assert graph_mock.await_count == 4

            print("PASS 18: Query identity override blocked")


            # TEST 19: Message persistence and database ownership.

            current_snapshot = await snapshot()

            assert len(
                current_snapshot["conversations"]
            ) == 3

            assert len(
                current_snapshot["messages"]
            ) == 10

            for conversation_id, owner_id in (
                (CONVERSATION_A, CUSTOMER_A),
                (CONVERSATION_B, CUSTOMER_B),
                (new_conversation, CUSTOMER_A),
            ):

                assert (
                    current_snapshot["conversations"]
                    [str(conversation_id)][0]
                    == str(owner_id)
                )

            assistant_messages = [
                message
                for message in current_snapshot[
                    "messages"
                ].values()
                if message[1] == "assistant"
            ]

            assert len(assistant_messages) == 4

            assert all(
                message[2] == MOCK_REPLY
                for message in assistant_messages
            )

            assert (
                current_snapshot["messages"][str(MESSAGE_A)]
                == initial_snapshot["messages"][str(MESSAGE_A)]
            )

            assert (
                current_snapshot["messages"][str(MESSAGE_B)]
                == initial_snapshot["messages"][str(MESSAGE_B)]
            )

            print("PASS 19: Message persistence and ownership verified")


            # TEST 20: Inactive customer denied.

            await set_active(USER_A, False)

            before = await snapshot()

            await send_chat(
                client,
                401,
                token=token_a,
                payload=payload_a,
            )

            assert graph_mock.await_count == 4

            assert await snapshot() == before

            print("PASS 20: Inactive customer JWT denied")


            # TEST 21: Reactivation preserves access restrictions.

            await set_active(USER_A, True)

            await send_chat(
                client,
                404,
                token=token_a,
                payload=payload_b,
            )

            assert graph_mock.await_count == 4

            assert await snapshot() == before

            print("PASS 21: Reactivation preserves ownership")


            # TEST 22: Internal exception details sanitized.

            sensitive_error = (
                "SYNTHETIC_INTERNAL_SECRET_DO_NOT_EXPOSE"
            )

            graph_mock.side_effect = RuntimeError(
                sensitive_error
            )

            response = await send_chat(
                client,
                500,
                token=token_a,
                payload=payload_a,
            )

            assert response.json() == {
                "detail": "Unable to process the request."
            }

            assert sensitive_error not in response.text

            assert graph_mock.await_count == 5

            print("PASS 22: Internal exception sanitized")


            # TEST 23: Failed execution creates no assistant reply.

            after_failure = await snapshot()

            assert (
                after_failure["conversations"]
                == before["conversations"]
            )

            new_messages = [
                value
                for key, value
                in after_failure["messages"].items()
                if key not in before["messages"]
            ]

            # Current service saves the user message before
            # invoking the graph. A graph failure therefore
            # leaves the user message but no assistant reply.

            assert len(new_messages) == 1

            assert new_messages[0] == (
                str(CONVERSATION_A),
                "user",
                payload_a["message"],
            )

            print("PASS 23: Failed graph created no assistant reply")


            # TEST 24: Foreign resource remains unchanged.

            before_b = {
                key: value
                for key, value in before["messages"].items()
                if value[0] == str(CONVERSATION_B)
            }

            after_b = {
                key: value
                for key, value
                in after_failure["messages"].items()
                if value[0] == str(CONVERSATION_B)
            }

            assert before_b == after_b

            print("PASS 24: Foreign conversation remained unchanged")


    print("\nALL 24 CHAT AUTHORIZATION TESTS PASSED")


# =========================================================
# CLEANUP SYNTHETIC DATA
# =========================================================

async def cleanup():

    async with SessionLocal() as db:

        async with db.begin():

            conversation_ids = select(
                Conversation.id
            ).where(
                Conversation.customer_id.in_(
                    CUSTOMER_IDS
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
                    Conversation.customer_id.in_(
                        CUSTOMER_IDS
                    )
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

    print("PASS: Synthetic chat fixtures cleaned up")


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
