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

    approver = "rollback-test-admin"
    original_reason = "Cancellation requires approval."

    fixtures_created = False
    failure_count = 0

    simulated_error = "Simulated execution receipt failure"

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
        "approver_comment": "Atomic rollback test",
        "original_approval_reason": original_reason,
        "execution_token_hash": hash_execution_token(token),
        "execution_token_consumed_at": None,
    }

    async def attempt_execution():

        async with SessionLocal() as db:

            return await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
                execution_token=token,
            )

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
                "receipt_ids": [
                    str(receipt.id)
                    for receipt in receipts
                ],
            }

    async def failing_create_receipt(*args, **kwargs):

        nonlocal failure_count

        failure_count += 1

        db = kwargs["db"]

        # Verify that the business operation has already
        # changed the order inside this transaction.

        order = await db.get(Order, order_id)

        assert order is not None
        assert order.status == "cancelled"

        print("PASS: Order changed inside business transaction")

        # Insert and flush the real execution receipt.
        # Neither the order nor receipt is committed yet.

        receipt = await original_create_receipt(
            *args,
            **kwargs,
        )

        assert receipt.id is not None
        assert receipt.agent_action_id == action_id

        print("PASS: Execution receipt flushed")

        # Fail after both database changes have been
        # flushed but before the executor commits.

        raise RuntimeError(simulated_error)

    try:

        # --------------------------------------------------
        # 1. Create isolated test records.
        # --------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Atomic Rollback Test",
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
                        product_name="Rollback Test Product",
                        amount=Decimal("799.00"),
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

        print("PASS: Test records created")

        # --------------------------------------------------
        # 2. Verify initial database state.
        # --------------------------------------------------

        initial_state = await read_state()

        assert initial_state["order_status"] == "pending"
        assert initial_state["action_status"] == "executing"
        assert initial_state["approval_status"] == "approved"
        assert initial_state["receipt_ids"] == []

        assert initial_state["claim"].get(
            "execution_token_hash"
        )

        assert initial_state["claim"][
            "execution_token_consumed_at"
        ] is None

        print("PASS: Initial database state verified")

        # --------------------------------------------------
        # 3. Inject a failure before the business commit.
        # --------------------------------------------------

        with patch.object(
            cancel_order_tool_service,
            "create_execution_receipt",
            new=failing_create_receipt,
        ):

            result = await attempt_execution()

        assert failure_count == 1

        assert result["success"] is False, result

        assert (
            result["error"]
            == "execution_outcome_unknown"
        ), result

        assert result["execution_status"] == "unknown"

        print("PASS: Injected exception handled safely")

        # --------------------------------------------------
        # 4. Verify exception sanitization.
        # --------------------------------------------------

        assert simulated_error not in json.dumps(
            result
        )

        assert token not in json.dumps(result)

        print("PASS: Internal exception details sanitized")

        # --------------------------------------------------
        # 5. Verify that the business transaction rolled back.
        # --------------------------------------------------

        final_state = await read_state()

        assert final_state["order_status"] == "pending"

        print("PASS: Order cancellation rolled back")

        assert final_state["receipt_ids"] == []

        print("PASS: Execution receipt rolled back")

        # --------------------------------------------------
        # 6. Verify token consumption was NOT rolled back.
        # --------------------------------------------------

        final_claim = final_state["claim"]

        assert final_claim.get(
            "execution_token_consumed_at"
        )

        assert "execution_token_hash" not in final_claim

        assert "execution_token" not in final_claim

        print("PASS: Execution token remains consumed")

        # --------------------------------------------------
        # 7. Verify approval and execution audit state.
        # --------------------------------------------------

        assert final_state["approval_status"] == "approved"

        assert final_state["approved_by"] == approver

        assert (
            final_state["approval_reason"]
            == original_reason
        )

        assert final_state["action_status"] == "executing"

        assert final_state["completed_at"] is None

        assert final_claim["execution_status"] == "claimed"

        assert final_claim["approval_id"] == str(approval_id)

        assert final_claim["approved_by"] == approver

        assert (
            final_claim["execution_started_at"]
            == claim["execution_started_at"]
        )

        assert (
            final_claim["original_approval_reason"]
            == original_reason
        )

        assert (
            final_claim["approver_comment"]
            == claim["approver_comment"]
        )

        print("PASS: Approval metadata preserved")
        print("PASS: Action remains available for recovery")

        # --------------------------------------------------
        # 8. Attempt to replay the consumed token.
        # --------------------------------------------------

        replay_result = await attempt_execution()

        assert replay_result["success"] is False

        assert (
            replay_result["error"]
            == "execution_token_consumed"
        ), replay_result

        print("PASS: Replay blocked after business rollback")

        # --------------------------------------------------
        # 9. Ensure the replay changed nothing.
        # --------------------------------------------------

        assert await read_state() == final_state

        print("PASS: Replay did not modify database state")

        print("\nALL ATOMIC EXECUTION ROLLBACK TESTS PASSED")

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