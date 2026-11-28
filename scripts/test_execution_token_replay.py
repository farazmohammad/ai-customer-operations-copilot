import asyncio
import json

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, select

from app.database.models.customer import Customer
from app.database.models.order import Order
from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.models.execution_receipt import ExecutionReceipt

from app.database.session import SessionLocal, engine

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

    original_reason = "Cancellation requires approval."
    approver = "replay-test-admin"

    fixtures_created = False

    initial_claim = {
        "execution_status": "claimed",
        "execution_started_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Replay prevention test",
        "original_approval_reason": original_reason,
        "execution_token_hash": hash_execution_token(token),
        "execution_token_consumed_at": None,
    }

    async def attempt_execution(execution_token=None):

        async with SessionLocal() as db:

            return await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
                execution_token=execution_token,
            )

    async def read_state():

        async with SessionLocal() as db:

            order = await db.get(Order, order_id)
            action = await db.get(AgentAction, action_id)
            approval = await db.get(Approval, approval_id)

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
                "claim": json.loads(action.result_data),
                "receipt_ids": [
                    str(receipt.id)
                    for receipt in receipts
                ],
            }

    try:

        # --------------------------------------------------
        # 1. Create an approved and claimed action.
        # --------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Execution Replay Test",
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
                        product_name="Replay Test Product",
                        amount=Decimal("499.00"),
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
                        result_data=json.dumps(initial_claim),
                    )
                )

                await db.flush()

                db.add(
                    Approval(
                        id=approval_id,
                        agent_action_id=action_id,
                        status="approved",
                        reason=original_reason,
                        approved_by=approver,
                        resolved_at=datetime.now(timezone.utc),
                    )
                )

        fixtures_created = True

        print("PASS: Approved execution fixture created")

        initial_state = await read_state()

        assert initial_state["order_status"] == "pending"
        assert initial_state["action_status"] == "executing"
        assert initial_state["receipt_ids"] == []

        # --------------------------------------------------
        # 2. Missing token must be rejected.
        # --------------------------------------------------

        result = await attempt_execution()

        assert result["success"] is False
        assert result["error"] == "execution_token_required"

        assert await read_state() == initial_state

        print("PASS: Missing execution token rejected")

        # --------------------------------------------------
        # 3. Incorrect token must be rejected.
        # --------------------------------------------------

        wrong_token = generate_execution_token()

        result = await attempt_execution(wrong_token)

        assert result["success"] is False
        assert result["error"] == "invalid_execution_token"

        assert await read_state() == initial_state

        print("PASS: Incorrect execution token rejected")

        # --------------------------------------------------
        # 4. Correct token must authorize execution.
        # --------------------------------------------------

        result = await attempt_execution(token)

        assert result["success"] is True, result
        assert result["status"] == "cancelled"
        assert result["order_id"] == str(order_id)

        print("PASS: Valid execution token accepted")

        # --------------------------------------------------
        # 5. Verify persisted state after execution.
        # --------------------------------------------------

        executed_state = await read_state()

        assert executed_state["order_status"] == "cancelled"
        assert executed_state["approval_status"] == "approved"

        assert executed_state["action_status"] == "executing"
        assert executed_state["completed_at"] is None

        claim = executed_state["claim"]

        assert claim["execution_status"] == "claimed"

        assert claim.get("execution_token_consumed_at")
        assert "execution_token_hash" not in claim
        assert "execution_token" not in claim

        assert len(executed_state["receipt_ids"]) == 1

        print("PASS: Token consumption persisted")
        print("PASS: Exactly one execution receipt created")
        print("PASS: Action remains executing")

        # --------------------------------------------------
        # 6. Attempt replay using the original token.
        # --------------------------------------------------

        result = await attempt_execution(token)

        assert result["success"] is False
        assert result["error"] == "execution_token_consumed"

        assert await read_state() == executed_state

        print("PASS: Original token replay blocked")

        # --------------------------------------------------
        # 7. Attempt execution without a token.
        # --------------------------------------------------

        result = await attempt_execution()

        assert result["success"] is False
        assert result["error"] == "execution_token_consumed"

        assert await read_state() == executed_state

        print("PASS: Tokenless retry blocked")

        # --------------------------------------------------
        # 8. Attempt execution with a newly generated token.
        # --------------------------------------------------

        result = await attempt_execution(
            generate_execution_token()
        )

        assert result["success"] is False
        assert result["error"] == "execution_token_consumed"

        assert await read_state() == executed_state

        print("PASS: Replacement token rejected")

        # --------------------------------------------------
        # 9. Simulate a legacy interrupted execution
        #    without token metadata or a receipt.
        # --------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                await db.execute(
                    delete(ExecutionReceipt).where(
                        ExecutionReceipt.agent_action_id
                        == action_id
                    )
                )

                order = await db.get(Order, order_id)
                action = await db.get(AgentAction, action_id)

                order.status = "pending"

                legacy_claim = dict(initial_claim)

                legacy_claim.pop(
                    "execution_token_hash",
                    None,
                )

                legacy_claim.pop(
                    "execution_token_consumed_at",
                    None,
                )

                action.result_data = json.dumps(
                    legacy_claim
                )

        legacy_state = await read_state()

        assert legacy_state["order_status"] == "pending"
        assert legacy_state["action_status"] == "executing"
        assert legacy_state["receipt_ids"] == []

        result = await attempt_execution()

        assert result["success"] is False
        assert result["error"] == "execution_token_required"

        assert await read_state() == legacy_state

        result = await attempt_execution(token)

        assert result["success"] is False
        assert result["error"] == "invalid_execution_token"

        assert await read_state() == legacy_state

        print("PASS: Legacy interrupted action cannot execute")

        print("PASS: Rejected attempts preserved database state")

        print("\nALL EXECUTION TOKEN REPLAY TESTS PASSED")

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