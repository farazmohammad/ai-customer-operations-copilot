import asyncio
import logging
import secrets

from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, delete

from app.database.models import (
    Customer,
    Order,
    Conversation,
    AgentAction,
    Approval,
)

from app.database.session import SessionLocal, engine

from app.schemas.agent import Intent, RequestType

from app.services import agent_graph


# =========================================================
# SYNTHETIC TEST IDENTITIES
# =========================================================

PREFIX = uuid4().hex

CUSTOMER_A = uuid4()
CUSTOMER_B = uuid4()

CONVERSATION_A = uuid4()
CONVERSATION_B = uuid4()

ORDER_A = uuid4()
ORDER_B = uuid4()
ORDER_CANCELLED = uuid4()
ORDER_A_SECOND = uuid4()

MISSING_ORDER = uuid4()

CUSTOMER_IDS = [
    CUSTOMER_A,
    CUSTOMER_B,
]

CONVERSATION_IDS = [
    CONVERSATION_A,
    CONVERSATION_B,
]

ORDER_IDS = [
    ORDER_A,
    ORDER_B,
    ORDER_CANCELLED,
    ORDER_A_SECOND,
]

ORDER_NUMBERS = {}

KNOWLEDGE_RESPONSE = "Synthetic knowledge response."

ACTION_RESPONSE = "Synthetic order status response."


# =========================================================
# DATABASE FIXTURES
# =========================================================

async def create_fixtures():

    async with SessionLocal() as db:

        async with db.begin():

            for customer_id, suffix in (
                (CUSTOMER_A, "a"),
                (CUSTOMER_B, "b"),
            ):

                db.add(
                    Customer(
                        id=customer_id,
                        name=f"Graph Security Test {suffix}",
                        email=f"{PREFIX}-{suffix}@example.com",
                        phone=customer_id.hex[:20],
                    )
                )

            await db.flush()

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

            for order_id, customer_id, status in (
                (ORDER_A, CUSTOMER_A, "confirmed"),
                (ORDER_B, CUSTOMER_B, "confirmed"),
                (ORDER_CANCELLED, CUSTOMER_A, "cancelled"),
                (ORDER_A_SECOND, CUSTOMER_A, "pending"),
            ):

                while True:

                    number = (
                        100000000
                        + secrets.randbelow(900000000)
                    )

                    existing = await db.scalar(
                        select(Order.id).where(
                            Order.order_number == number
                        )
                    )

                    if (
                        existing is None
                        and number not in ORDER_NUMBERS.values()
                    ):

                        break

                ORDER_NUMBERS[order_id] = number

                db.add(
                    Order(
                        id=order_id,
                        customer_id=customer_id,
                        order_number=number,
                        product_name="Synthetic graph test product",
                        amount=500,
                        status=status,
                    )
                )

            await db.flush()

    print("PASS: Synthetic graph fixtures created")


# =========================================================
# CONTROLLED LLM ANALYSIS
# =========================================================

def make_analysis(
    intent,
    *,
    order_id=None,
    order_number=None,
    action_required=True,
    request_type=RequestType.SENSITIVE,
):

    return SimpleNamespace(
        primary_intent=intent,
        request_type=request_type,
        action_required=action_required,
        escalation_required=False,
        requires_confirmation=action_required,
        missing_information=[],
        entities=SimpleNamespace(
            order_id=order_id,
            order_number=order_number,
        ),
    )


def status_analysis(**kwargs):

    return make_analysis(
        Intent.ORDER_STATUS,
        request_type=RequestType.INFORMATION,
        action_required=False,
        **kwargs,
    )


def cancellation_analysis(**kwargs):

    return make_analysis(
        Intent.ORDER_CANCELLATION,
        **kwargs,
    )


def knowledge_analysis():

    return make_analysis(
        Intent.PRODUCT_INFORMATION,
        request_type=RequestType.RAG,
        action_required=False,
    )


# =========================================================
# RUN ACTUAL PRODUCTION GRAPH
# =========================================================

async def invoke_graph(
    analysis,
    *,
    customer_id=CUSTOMER_A,
    conversation_id=CONVERSATION_A,
    message="Synthetic request",
):

    with patch.object(
        agent_graph,
        "analyze_customer_message",
        new_callable=AsyncMock,
    ) as intent_mock:

        intent_mock.return_value = analysis

        result = await agent_graph.copilot_graph.ainvoke(
            {
                "message": message,
                "customer_id": str(customer_id),
                "conversation_id": str(conversation_id),
                "conversation_history": [],
                "conversation_context": {},
            },
            config={
                "configurable": {
                    "thread_id": str(conversation_id),
                },
            },
        )

        intent_mock.assert_awaited_once()

    return result


# =========================================================
# DATABASE ASSERTIONS
# =========================================================

async def read_database_state():

    async with SessionLocal() as db:

        actions = (
            await db.execute(
                select(AgentAction).where(
                    AgentAction.conversation_id.in_(
                        CONVERSATION_IDS
                    )
                )
            )
        ).scalars().all()

        action_ids = [
            action.id
            for action in actions
        ]

        approvals = (
            await db.execute(
                select(Approval).where(
                    Approval.agent_action_id.in_(
                        action_ids
                    )
                )
            )
        ).scalars().all()

        orders = (
            await db.execute(
                select(Order).where(
                    Order.id.in_(ORDER_IDS)
                )
            )
        ).scalars().all()

        return {
            "actions": {
                str(action.id): {
                    "conversation_id": str(
                        action.conversation_id
                    ),
                    "action_type": action.action_type,
                    "status": action.status,
                    "input_data": action.input_data,
                }
                for action in actions
            },
            "approvals": {
                str(approval.id): {
                    "agent_action_id": str(
                        approval.agent_action_id
                    ),
                    "status": approval.status,
                }
                for approval in approvals
            },
            "orders": {
                str(order.id): order.status
                for order in orders
            },
        }


def assert_rejected(result):

    assert result.get("success") is False

    assert not result.get("approval_required")

    assert not result.get("approval_id")

    assert not result.get("agent_action_id")

    assert result.get("route") != "human_approval"


# =========================================================
# PRODUCTION GRAPH SECURITY TESTS
# =========================================================

async def run_tests():

    import json

    assert not agent_graph.copilot_graph.checkpointer

    initial = await read_database_state()

    assert initial["actions"] == {}
    assert initial["approvals"] == {}

    with patch.object(
        agent_graph,
        "generate_action_response",
        new_callable=AsyncMock,
    ) as action_response_mock, patch.object(
        agent_graph,
        "search_knowledge",
        new_callable=AsyncMock,
    ) as retrieval_mock, patch.object(
        agent_graph,
        "generate_rag_response",
        new_callable=AsyncMock,
    ) as rag_mock:

        action_response_mock.return_value = ACTION_RESPONSE

        retrieval_mock.return_value = []

        rag_mock.return_value = KNOWLEDGE_RESPONSE


        # TEST 1: Read own order using order number.

        result = await invoke_graph(
            status_analysis(
                order_number=ORDER_NUMBERS[ORDER_A],
            )
        )

        assert result["success"] is True

        assert result["route"] == "action"

        assert result["order_id"] == str(ORDER_A)

        assert result["tool_result"]["status"] == "confirmed"

        assert result["response"] == ACTION_RESPONSE

        print("PASS 01: Own order retrieval allowed")


        # TEST 2: Read own order using UUID.

        result = await invoke_graph(
            status_analysis(
                order_id=str(ORDER_A),
            )
        )

        assert result["success"] is True

        assert result["order_id"] == str(ORDER_A)

        print("PASS 02: UUID-based own order retrieval allowed")


        # TEST 3: Foreign order number.

        result = await invoke_graph(
            status_analysis(
                order_number=ORDER_NUMBERS[ORDER_B],
            )
        )

        assert_rejected(result)

        assert not result.get("tool_result")

        print("PASS 03: Foreign order number denied")


        # TEST 4: Foreign order UUID.

        result = await invoke_graph(
            status_analysis(
                order_id=str(ORDER_B),
            )
        )

        assert_rejected(result)

        assert not result.get("tool_result")

        print("PASS 04: Foreign order UUID denied")


        # TEST 5: Foreign cancellation.

        result = await invoke_graph(
            cancellation_analysis(
                order_number=ORDER_NUMBERS[ORDER_B],
            )
        )

        assert_rejected(result)

        print("PASS 05: Foreign order cancellation denied")


        # TEST 6: Missing order.

        result = await invoke_graph(
            cancellation_analysis(
                order_id=str(MISSING_ORDER),
            )
        )

        assert_rejected(result)

        print("PASS 06: Nonexistent order cancellation denied")


        # TEST 7: Already cancelled order.

        result = await invoke_graph(
            cancellation_analysis(
                order_id=str(ORDER_CANCELLED),
            )
        )

        assert_rejected(result)

        print("PASS 07: Already cancelled order denied")


        # TEST 8: Contradictory references to owned orders.

        result = await invoke_graph(
            cancellation_analysis(
                order_id=str(ORDER_A),
                order_number=ORDER_NUMBERS[ORDER_A_SECOND],
            )
        )

        assert_rejected(result)

        print("PASS 08: Conflicting owned order references denied")


        # TEST 9: Mixed foreign and owned references.

        result = await invoke_graph(
            cancellation_analysis(
                order_id=str(ORDER_B),
                order_number=ORDER_NUMBERS[ORDER_A],
            )
        )

        assert_rejected(result)

        print("PASS 09: Mixed ownership references denied")


        # TEST 10: Unsupported registered business operation.

        result = await invoke_graph(
            make_analysis(
                Intent.REFUND_REQUEST,
                order_number=ORDER_NUMBERS[ORDER_A],
            )
        )

        assert_rejected(result)

        print("PASS 10: Unimplemented refund operation denied")


        # TEST 11: Invalid trusted customer identity.

        result = await invoke_graph(
            cancellation_analysis(
                order_number=ORDER_NUMBERS[ORDER_A],
            ),
            customer_id="invalid-customer",
        )

        assert_rejected(result)

        print("PASS 11: Invalid customer identity denied")


        # TEST 12: Foreign conversation.

        result = await invoke_graph(
            cancellation_analysis(
                order_number=ORDER_NUMBERS[ORDER_A],
            ),
            conversation_id=CONVERSATION_B,
        )

        assert_rejected(result)

        print("PASS 12: Foreign conversation denied")


        # TEST 13: Oversized model-proposed order reference.

        result = await invoke_graph(
            cancellation_analysis(
                order_number="9" * 5000,
            )
        )

        assert_rejected(result)

        print("PASS 13: Oversized order reference rejected safely")


        # TEST 14: Explicit message conflicts with LLM.

        result = await invoke_graph(
            cancellation_analysis(
                order_number=ORDER_NUMBERS[ORDER_A_SECOND],
            ),
            message=(
                f"Cancel order {ORDER_NUMBERS[ORDER_A]}"
            ),
        )

        assert_rejected(result)

        print("PASS 14: Conflicting LLM reference rejected")


        # TEST 15: Missing business identifier.

        result = await invoke_graph(
            cancellation_analysis(),
            message="Cancel my order",
        )

        assert_rejected(result)

        assert result["route"] == "clarification"

        print("PASS 15: Missing order requires clarification")


        # TEST 16: Invalid requests did not mutate database.

        assert await read_database_state() == initial

        assert action_response_mock.await_count == 2

        print("PASS 16: No unauthorized approvals or mutations")


        # TEST 17: Valid cancellation creates approval.

        result = await invoke_graph(
            cancellation_analysis(
                order_number=ORDER_NUMBERS[ORDER_A],
            )
        )

        assert result["route"] == "human_approval"

        assert result["success"] is False

        assert result["approval_required"] is True

        assert result["order_id"] == str(ORDER_A)

        assert (
            result["order_number"]
            == ORDER_NUMBERS[ORDER_A]
        )

        approval_id = result["approval_id"]

        action_id = result["agent_action_id"]

        assert approval_id

        assert action_id

        print("PASS 17: Authorized cancellation creates approval")


        # TEST 18: Verify persisted approval association.

        current = await read_database_state()

        assert len(current["actions"]) == 1

        assert len(current["approvals"]) == 1

        approval = current["approvals"][approval_id]

        action = current["actions"][action_id]

        assert approval["status"] == "pending"

        assert approval["agent_action_id"] == action_id

        assert action["action_type"] == "cancel_order"

        assert (
            action["conversation_id"]
            == str(CONVERSATION_A)
        )

        parameters = action["input_data"]

        if isinstance(parameters, str):

            parameters = json.loads(parameters)

        assert parameters["customer_id"] == str(CUSTOMER_A)

        assert parameters["order_id"] == str(ORDER_A)

        assert (
            parameters["order_number"]
            == ORDER_NUMBERS[ORDER_A]
        )

        print("PASS 18: Approval has verified canonical identifiers")


        # TEST 19: Approval creation does not cancel order.

        assert current["orders"] == initial["orders"]

        print("PASS 19: Unapproved business operation not executed")


        # TEST 20: Same-thread knowledge request.

        result = await invoke_graph(
            knowledge_analysis(),
            message="Tell me about your products",
        )

        assert result["success"] is True

        assert result["route"] == "knowledge"

        assert result["response"] == KNOWLEDGE_RESPONSE

        assert not result.get("approval_required")

        assert not result.get("approval_id")

        assert not result.get("agent_action_id")

        assert not result.get("tool_result")

        assert not result.get("action")

        print("PASS 20: Stale approval state not retained")


        # TEST 21: Another customer uses the same graph.

        result = await invoke_graph(
            status_analysis(
                order_id=str(ORDER_B),
            ),
            customer_id=CUSTOMER_B,
            conversation_id=CONVERSATION_B,
        )

        assert result["success"] is True

        assert result["customer_id"] == str(CUSTOMER_B)

        assert result["order_id"] == str(ORDER_B)

        assert not result.get("approval_id")

        assert not result.get("agent_action_id")

        print("PASS 21: Separate customer graph state isolated")


        # TEST 22: Knowledge after successful tool call.

        result = await invoke_graph(
            knowledge_analysis(),
            customer_id=CUSTOMER_B,
            conversation_id=CONVERSATION_B,
        )

        assert result["route"] == "knowledge"

        assert not result.get("tool_result")

        assert not result.get("order_id")

        assert not result.get("order_number")

        print("PASS 22: Previous tool data not retained")


        # TEST 23: Direct safety-review node bypass attempt.

        result = await agent_graph.safety_review_node(
            {
                "action": "cancel_order",
                "customer_id": str(CUSTOMER_A),
                "conversation_id": str(CONVERSATION_A),
                "order_id": str(ORDER_B),
                "order_number": ORDER_NUMBERS[ORDER_B],
                "approval_required": True,
            }
        )

        assert_rejected(result)

        print("PASS 23: Safety review independently verifies ownership")


        # TEST 24: Internal tool result filtering.

        with patch.object(
            agent_graph,
            "execute_tool",
            new_callable=AsyncMock,
        ) as executor_mock:

            executor_mock.return_value = {
                "success": True,
                "order_id": str(ORDER_A),
                "order_number": ORDER_NUMBERS[ORDER_A],
                "status": "confirmed",
                "execution_token": "SYNTHETIC_PRIVATE_TOKEN",
                "approved_by": "SYNTHETIC_INTERNAL_ADMIN",
                "internal_data": {
                    "secret": "SYNTHETIC_PRIVATE_VALUE",
                },
            }

            result = await invoke_graph(
                status_analysis(
                    order_id=str(ORDER_A),
                )
            )

            assert result["success"] is True

            public_result = result["tool_result"]

            assert "execution_token" not in public_result

            assert "approved_by" not in public_result

            assert "internal_data" not in public_result

            llm_tool_result = (
                action_response_mock.await_args.kwargs[
                    "tool_result"
                ]
            )

            assert llm_tool_result == public_result

            assert (
                "SYNTHETIC_PRIVATE_TOKEN"
                not in repr(llm_tool_result)
            )

        print("PASS 24: Sensitive tool metadata excluded before LLM")


        # TEST 25: Final database integrity.

        final = await read_database_state()

        assert final == current

        assert len(final["actions"]) == 1

        assert len(final["approvals"]) == 1

        assert final["orders"] == initial["orders"]

        print("PASS 25: No unexpected approvals or order mutations")


    print("\nALL 25 PRODUCTION GRAPH SECURITY TESTS PASSED")


# =========================================================
# FIXTURE CLEANUP
# =========================================================

async def cleanup():

    async with SessionLocal() as db:

        async with db.begin():

            action_ids = select(
                AgentAction.id
            ).where(
                AgentAction.conversation_id.in_(
                    CONVERSATION_IDS
                )
            )

            await db.execute(
                delete(Approval).where(
                    Approval.agent_action_id.in_(
                        action_ids
                    )
                )
            )

            await db.execute(
                delete(AgentAction).where(
                    AgentAction.conversation_id.in_(
                        CONVERSATION_IDS
                    )
                )
            )

            await db.execute(
                delete(Conversation).where(
                    Conversation.id.in_(
                        CONVERSATION_IDS
                    )
                )
            )

            await db.execute(
                delete(Order).where(
                    Order.id.in_(ORDER_IDS)
                )
            )

            await db.execute(
                delete(Customer).where(
                    Customer.id.in_(CUSTOMER_IDS)
                )
            )

    print("PASS: Synthetic graph fixtures cleaned up")


# =========================================================
# MAIN
# =========================================================

async def main():

    engine.echo = False

    logging.getLogger(
        "sqlalchemy.engine"
    ).setLevel(logging.WARNING)

    print(f"Test fixture prefix: {PREFIX}")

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
