import asyncio

from unittest.mock import patch

from app.database.session import engine

from app.services import approval_creation_service
from app.services import agent_graph

from scripts import test_graph_security as fixtures

async def create_approval(**overrides):

    parameters = {
        "customer_id": fixtures.CUSTOMER_A,
        "conversation_id": fixtures.CONVERSATION_A,
        "action": "cancel_order",
        "order_id": fixtures.ORDER_A,
        "order_number": fixtures.ORDER_NUMBERS[
            fixtures.ORDER_A
        ],
    }

    parameters.update(overrides)

    return await (
        approval_creation_service
        .create_pending_order_approval(
            **parameters
        )
    )

async def run_tests():

    initial = await fixtures.read_database_state()

    assert initial["actions"] == {}
    assert initial["approvals"] == {}

    # TEST 1: Foreign order cannot create approval.

    result = await create_approval(
        order_id=fixtures.ORDER_B,
        order_number=fixtures.ORDER_NUMBERS[
            fixtures.ORDER_B
        ],
    )

    assert result is None

    print("PASS 01: Foreign order approval blocked")

    # TEST 2: Foreign conversation cannot create approval.

    result = await create_approval(
        conversation_id=fixtures.CONVERSATION_B,
    )

    assert result is None

    print("PASS 02: Foreign conversation approval blocked")

    # TEST 3: Unsupported operation rejected.

    result = await create_approval(
        action="issue_refund",
    )

    assert result is None

    print("PASS 03: Unsupported approval operation blocked")

    # TEST 4: Conflicting canonical identifiers.

    result = await create_approval(
        order_number=fixtures.ORDER_NUMBERS[
            fixtures.ORDER_A_SECOND
        ],
    )

    assert result is None

    print("PASS 04: Conflicting identifiers blocked")

    # TEST 5: Invalid requests leave database unchanged.

    assert (
        await fixtures.read_database_state()
        == initial
    )

    print("PASS 05: Invalid approvals caused no mutations")

    # TEST 6: Simulate failure after AgentAction flush.

    with patch.object(
        approval_creation_service,
        "Approval",
        side_effect=RuntimeError(
            "Synthetic approval construction failure"
        ),
    ) as failure:

        try:

            await create_approval()

        except RuntimeError as exc:

            assert str(exc) == (
                "Synthetic approval construction failure"
            )

        else:

            raise AssertionError(
                "Expected injected failure"
            )

        failure.assert_called_once()

    print("PASS 06: Approval creation failure injected")

    # TEST 7: AgentAction must have rolled back.

    after_failure = (
        await fixtures.read_database_state()
    )

    assert after_failure == initial

    print("PASS 07: AgentAction rolled back successfully")

    # TEST 8: Ambiguous graph request rejected.

    first = fixtures.ORDER_NUMBERS[
        fixtures.ORDER_A
    ]

    second = fixtures.ORDER_NUMBERS[
        fixtures.ORDER_A_SECOND
    ]

    result = await fixtures.invoke_graph(
        fixtures.cancellation_analysis(
            order_number=first,
        ),
        message=f"Cancel order {first} or order {second}",
    )

    fixtures.assert_rejected(result)

    assert result["route"] == "clarification"

    print("PASS 08: Ambiguous cancellation blocked")

    # TEST 9: Invalid explicit reference cannot be
    # replaced by a valid model-proposed reference.

    result = await fixtures.invoke_graph(
        fixtures.cancellation_analysis(
            order_number=first,
        ),
        message="Cancel order 999999999999",
    )

    fixtures.assert_rejected(result)

    assert result["route"] == "clarification"

    print("PASS 09: Invalid explicit reference cannot be substituted")

    # TEST 10: Graph rejection leaves database unchanged.

    assert (
        await fixtures.read_database_state()
        == initial
    )

    print("PASS 10: No approvals created for ambiguous input")

    # TEST 11: Successful atomic approval creation.

    result = await create_approval()

    assert result is not None

    assert result["approval_id"]

    assert result["agent_action_id"]

    print("PASS 11: Atomic approval creation succeeded")

    # TEST 12: Both records persisted and linked.

    current = await fixtures.read_database_state()

    assert len(current["actions"]) == 1

    assert len(current["approvals"]) == 1

    approval = current["approvals"][
        result["approval_id"]
    ]

    action = current["actions"][
        result["agent_action_id"]
    ]

    assert (
        approval["agent_action_id"]
        == result["agent_action_id"]
    )

    assert approval["status"] == "pending"

    assert action["status"] == "pending"

    print("PASS 12: Approval and action persisted together")

    # TEST 13: Actual order remains unchanged.

    assert current["orders"] == initial["orders"]

    print("PASS 13: Approval creation did not execute cancellation")

async def main():

    engine.echo = False

    print(f"Fixture prefix: {fixtures.PREFIX}")

    try:

        await fixtures.create_fixtures()

        await run_tests()

    finally:

        try:

            await fixtures.cleanup()

        finally:

            await engine.dispose()

    print("\nALL 13 APPROVAL ATOMICITY TESTS PASSED")

if __name__ == "__main__":

    asyncio.run(main())
