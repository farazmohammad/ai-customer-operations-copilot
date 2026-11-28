import asyncio
import json

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import delete, select

from app.database.models.customer import Customer
from app.database.models.order import Order
from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.models.execution_receipt import ExecutionReceipt

from app.database.session import SessionLocal, engine

from app.services import cancel_order_tool_service

from app.services.execution_token_service import (
    generate_execution_token,
    hash_execution_token,
)

from app.services.tool_executor import execute_tool


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 100000000 + uuid4().int % 900000000

    token = generate_execution_token()

    approver = "concurrency-test-admin"
    original_reason = "Cancellation requires approval."

    fixtures_created = False
    execution_count = 0

    start_event = asyncio.Event()

    original_create_receipt = (
        cancel_order_tool_service.create_execution_receipt
    )

    claim = {
        "execution_status": "claimed",
        "execution_started_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Concurrent token test",
        "original_approval_reason": original_reason,
        "execution_token_hash": hash_execution_token(token),
        "execution_token_consumed_at": None,
    }

    async def tracked_create_receipt(*args, **kwargs):

        nonlocal execution_count

        execution_count += 1

        # Keep the winning business transaction open
        # briefly to increase execution overlap.

        await asyncio.sleep(0.5)

        return await original_create_receipt(
            *args,
            **kwargs,
        )

    async def attempt_execution(request_name):

        # Both requests wait for the same starting signal.

        await start_event.wait()

        # Each request must have its own database session.

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
                execution_token=token,
            )

            return {
                "request": request_name,
                "result": result,
            }

    async def read_state():

        async with SessionLocal() as db:

            order = await db.get(Order, order_id)
            action = await db.get(AgentAction, action_id)
            approval = await db.get(Approval, approval_id)

            assert order is not None
            assert action is not None
            assert approval is not None

            result = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            receipts = result.scalars().all()

            return {
                "order_status": order.status,
                "action_status": action.status,
                "completed_at": action.completed_at,
                "approval_status": approval.status,
                "approved_by": approval.approved_by,
                "approval_reason": approval.reason,
                "claim": json.loads(action.result_data),
                "receipts": [
                    {
                        "id": str(receipt.id),
                        "agent_action_id": str(
                            receipt.agent_action_id
                        ),
                        "approval_id": str(
                            receipt.approval_id
                        ),
                        "customer_id": str(
                            receipt.customer_id
                        ),
                        "resource_id": str(
                            receipt.resource_id
                        ),
                        "action_type": receipt.action_type,
                        "result": json.loads(
                            receipt.result_data
                        ),
                    }
                    for receipt in receipts
                ],
            }

    try:

        # --------------------------------------------------
        # 1. Create isolated test fixtures.
        # --------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Concurrent Token Test",
                        email=f"{customer_id}@example.com",
                        phone=str(
                            customer_id.int % 10**10
                        ).zfill(10),
                    )
                )

                await db.flush()

                db.add(
                    Order(
                        id=order_id,
                        customer_id=customer_id,
                        order_number=order_number,
                        product_name="Concurrency Test Product",
                        amount=Decimal("899.00"),
                        status="pending",
                    )
                )

                await db.flush()

                db.add(
                    AgentAction(
                        id=action_id,
                        conversation_id=None,
                        action_type="cancel_order",
                        risk_level="high",
                        status="executing",
                        input_data=json.dumps({
                            "customer_id": str(customer_id),
                            "order_number": order_number,
                        }),
                        result_data=json.dumps(claim),
                    )
                )

                await db.flush()

                db.add(
                    Approval(
                        id=approval_id,
                        agent_action_id=action_id,
                        status="approved",
                        approved_by=approver,
                        reason=original_reason,
                        resolved_at=datetime.now(timezone.utc),
                    )
                )

        fixtures_created = True

        print("PASS: Concurrent execution fixtures created")

        # --------------------------------------------------
        # 2. Verify initial state.
        # --------------------------------------------------

        initial_state = await read_state()

        assert initial_state["order_status"] == "pending"

        assert initial_state["action_status"] == "executing"

        assert initial_state["approval_status"] == "approved"

        assert initial_state["receipts"] == []

        assert initial_state["claim"].get(
            "execution_token_hash"
        )

        assert initial_state["claim"][
            "execution_token_consumed_at"
        ] is None

        print("PASS: Initial database state verified")

        # --------------------------------------------------
        # 3. Launch two concurrent execution requests.
        # --------------------------------------------------

        with patch.object(
            cancel_order_tool_service,
            "create_execution_receipt",
            new=tracked_create_receipt,
        ):

            task_a = asyncio.create_task(
                attempt_execution("Request A")
            )

            task_b = asyncio.create_task(
                attempt_execution("Request B")
            )

            # Release both waiting requests.

            start_event.set()

            responses = await asyncio.wait_for(
                asyncio.gather(task_a, task_b),
                timeout=60,
            )

        print("PASS: Both concurrent requests returned")

        # --------------------------------------------------
        # 4. Identify the winner and loser.
        # --------------------------------------------------

        successful = [
            response
            for response in responses
            if response["result"].get("success") is True
        ]

        blocked = [
            response
            for response in responses
            if response["result"].get("success") is False
        ]

        assert len(successful) == 1, responses

        assert len(blocked) == 1, responses

        winner = successful[0]
        loser = blocked[0]

        assert (
            loser["result"]["error"]
            == "execution_token_consumed"
        ), loser

        print(
            "PASS: Exactly one successful request:",
            winner["request"],
        )

        print(
            "PASS: Concurrent request blocked:",
            loser["request"],
        )

        # --------------------------------------------------
        # 5. Verify the receipt creation path ran once.
        # --------------------------------------------------

        assert execution_count == 1, execution_count

        print("PASS: Receipt creation invoked exactly once")

        # --------------------------------------------------
        # 6. Verify persisted database state.
        # --------------------------------------------------

        final_state = await read_state()

        assert final_state["order_status"] == "cancelled"

        assert final_state["approval_status"] == "approved"

        assert final_state["approved_by"] == approver

        assert (
            final_state["approval_reason"]
            == original_reason
        )

        assert final_state["action_status"] == "executing"

        assert final_state["completed_at"] is None

        print("PASS: Order cancellation persisted")

        print("PASS: Approval and execution state preserved")

        # --------------------------------------------------
        # 7. Verify durable token consumption.
        # --------------------------------------------------

        final_claim = final_state["claim"]

        assert final_claim.get(
            "execution_token_consumed_at"
        )

        assert "execution_token_hash" not in final_claim

        assert "execution_token" not in final_claim

        assert final_claim["execution_status"] == "claimed"

        assert (
            final_claim["execution_started_at"]
            == claim["execution_started_at"]
        )

        print("PASS: Token permanently consumed")

        # --------------------------------------------------
        # 8. Verify exactly one persisted receipt.
        # --------------------------------------------------

        assert len(final_state["receipts"]) == 1

        receipt = final_state["receipts"][0]

        assert receipt["agent_action_id"] == str(action_id)

        assert receipt["approval_id"] == str(approval_id)

        assert receipt["customer_id"] == str(customer_id)

        assert receipt["resource_id"] == str(order_id)

        assert receipt["action_type"] == "cancel_order"

        assert receipt["result"]["success"] is True

        assert receipt["result"]["status"] == "cancelled"

        assert (
            receipt["result"]["previous_status"]
            == "pending"
        )

        assert receipt["result"] == winner["result"]

        print("PASS: Exactly one execution receipt persisted")

        print("PASS: Receipt matches winning execution")

        # --------------------------------------------------
        # 9. Attempt another replay.
        # --------------------------------------------------

        replay = await attempt_execution("Request C")

        assert replay["result"]["success"] is False

        assert (
            replay["result"]["error"]
            == "execution_token_consumed"
        )

        print("PASS: Subsequent replay rejected")

        # --------------------------------------------------
        # 10. Verify the replay modified nothing.
        # --------------------------------------------------

        assert await read_state() == final_state

        print("PASS: Rejected replay preserved database state")

        print(
            "\nALL CONCURRENT TOKEN EXECUTION TESTS PASSED"
        )

    finally:

        try:

            if fixtures_created:

                async with SessionLocal() as db:

                    async with db.begin():

                        await db.execute(
                            delete(ExecutionReceipt).where(
                                ExecutionReceipt.agent_action_id
                                == action_id
                            )
                        )

                        await db.execute(
                            delete(Approval).where(
                                Approval.id == approval_id
                            )
                        )

                        await db.execute(
                            delete(AgentAction).where(
                                AgentAction.id == action_id
                            )
                        )

                        await db.execute(
                            delete(Order).where(
                                Order.id == order_id
                            )
                        )

                        await db.execute(
                            delete(Customer).where(
                                Customer.id == customer_id
                            )
                        )

                print("PASS: Test records cleaned up")

        finally:

            await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())