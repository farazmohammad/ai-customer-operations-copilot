import asyncio
import json

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import delete, inspect, select

from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
    ExecutionReceipt,
)

from app.database.session import SessionLocal, engine

from app.services import execution_reconciliation_service

from app.services.execution_reconciliation_service import (
    reconcile_interrupted_action,
)


# ---------------------------------------------------------
# Capture model state
# ---------------------------------------------------------

def snapshot(obj):

    if obj is None:
        return None

    mapper = inspect(type(obj))

    return {
        column.key: getattr(obj, column.key)
        for column in mapper.column_attrs
    }


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()
    receipt_id = uuid4()

    order_number = (
        100000000 + uuid4().int % 900000000
    )

    now = datetime.now(timezone.utc)

    approved_at = now - timedelta(minutes=30)

    started_at = approved_at + timedelta(seconds=1)

    consumed_at = started_at + timedelta(seconds=1)

    receipt_created_at = consumed_at + timedelta(seconds=1)

    approver = "original-approving-admin"

    original_reason = "Cancellation requires approval"

    fixtures_created = False

    validation_count = 0

    start_event = asyncio.Event()

    first_lock_acquired = asyncio.Event()
    second_lock_attempted = asyncio.Event()

    original_locked_context = (
        execution_reconciliation_service
        .get_locked_approval_context
    )

    original_validator = (
        execution_reconciliation_service
        .validate_cancel_order_receipt
    )

    lock_attempts = 0

    claim = {
        "execution_status": "claimed",
        "execution_started_at": started_at.isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Original approval comment",
        "original_approval_reason": original_reason,
        "execution_token_consumed_at": (
            consumed_at.isoformat()
        ),
    }

    receipt_data = {
        "success": True,
        "order_id": str(order_id),
        "order_number": order_number,
        "previous_status": "pending",
        "status": "cancelled",
        "message": "Order cancelled successfully.",
    }

    # -----------------------------------------------------
    # Instrument the real locking function.
    # -----------------------------------------------------

    async def tracked_locked_context(*args, **kwargs):

        nonlocal lock_attempts

        lock_attempts += 1

        attempt_number = lock_attempts

        if attempt_number == 1:

            context = await original_locked_context(
                *args,
                **kwargs,
            )

            assert context is not None

            first_lock_acquired.set()

            # Keep the first transaction open until
            # the second request reaches the lock path.

            await asyncio.wait_for(
                second_lock_attempted.wait(),
                timeout=20,
            )

            return context

        if attempt_number == 2:

            await asyncio.wait_for(
                first_lock_acquired.wait(),
                timeout=20,
            )

            second_lock_attempted.set()

        return await original_locked_context(
            *args,
            **kwargs,
        )

    # -----------------------------------------------------
    # Track final receipt validation.
    # -----------------------------------------------------

    def tracked_validator(*args, **kwargs):

        nonlocal validation_count

        validation_count += 1

        return original_validator(
            *args,
            **kwargs,
        )

    # -----------------------------------------------------
    # Retrieve actual persisted state.
    # -----------------------------------------------------

    async def read_state():

        async with SessionLocal() as db:

            result = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            receipts = result.scalars().all()

            return {
                "customer": snapshot(
                    await db.get(Customer, customer_id)
                ),
                "order": snapshot(
                    await db.get(Order, order_id)
                ),
                "approval": snapshot(
                    await db.get(Approval, approval_id)
                ),
                "action": snapshot(
                    await db.get(AgentAction, action_id)
                ),
                "receipts": [
                    snapshot(receipt)
                    for receipt in receipts
                ],
            }

    # -----------------------------------------------------
    # Execute reconciliation in independent sessions.
    # -----------------------------------------------------

    async def attempt_reconciliation(operator, reason):

        await start_event.wait()

        async with SessionLocal() as db:

            result = await reconcile_interrupted_action(
                db=db,
                action_id=action_id,
                reconciled_by=operator,
                reason=reason,
            )

            assert not db.in_transaction()

            return {
                "operator": operator,
                "reason": reason,
                "result": result,
            }

    try:

        # -------------------------------------------------
        # 1. Create isolated test records.
        # -------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Concurrent Recovery Customer",
                        email=f"{customer_id}@example.test",
                        phone=customer_id.hex[:20],
                    )
                )

                await db.flush()

                db.add(
                    Order(
                        id=order_id,
                        customer_id=customer_id,
                        order_number=order_number,
                        product_name="Reconciliation Product",
                        amount=Decimal("999.00"),
                        status="cancelled",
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
                        created_at=approved_at,
                        completed_at=None,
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
                        resolved_at=approved_at,
                    )
                )

                await db.flush()

                db.add(
                    ExecutionReceipt(
                        id=receipt_id,
                        agent_action_id=action_id,
                        approval_id=approval_id,
                        action_type="cancel_order",
                        customer_id=customer_id,
                        resource_id=order_id,
                        created_at=receipt_created_at,
                        result_data=json.dumps(
                            receipt_data
                        ),
                    )
                )

        fixtures_created = True

        print("PASS: Concurrent reconciliation fixtures created")

        # -------------------------------------------------
        # 2. Capture initial database state.
        # -------------------------------------------------

        before = await read_state()

        assert before["action"]["status"] == "executing"

        assert before["action"]["completed_at"] is None

        assert before["order"]["status"] == "cancelled"

        assert len(before["receipts"]) == 1

        print("PASS: Initial database state verified")

        # -------------------------------------------------
        # 3. Launch concurrent reconciliation requests.
        # -------------------------------------------------

        with patch.object(
            execution_reconciliation_service,
            "get_locked_approval_context",
            new=tracked_locked_context,
        ), patch.object(
            execution_reconciliation_service,
            "validate_cancel_order_receipt",
            new=tracked_validator,
        ):

            task_a = asyncio.create_task(
                attempt_reconciliation(
                    "administrator-a",
                    "Verified by administrator A",
                )
            )

            task_b = asyncio.create_task(
                attempt_reconciliation(
                    "administrator-b",
                    "Verified by administrator B",
                )
            )

            start_event.set()

            try:

                responses = await asyncio.wait_for(
                    asyncio.gather(task_a, task_b),
                    timeout=90,
                )

            finally:

                # Ensure unfinished tasks cannot race
                # with fixture cleanup if a test fails.

                for task in (task_a, task_b):

                    if not task.done():
                        task.cancel()

                await asyncio.gather(
                    task_a,
                    task_b,
                    return_exceptions=True,
                )

        assert lock_attempts == 2

        assert first_lock_acquired.is_set()

        assert second_lock_attempted.is_set()

        print("PASS: Concurrent lock paths exercised")

        print("PASS: Both reconciliation requests returned")

        # -------------------------------------------------
        # 4. Identify the winning reconciliation.
        # -------------------------------------------------

        reconciled = [
            response
            for response in responses
            if response["result"].get("classification")
            == "reconciled"
        ]

        already_completed = [
            response
            for response in responses
            if response["result"].get("classification")
            == "already_completed"
        ]

        assert len(reconciled) == 1, responses

        assert len(already_completed) == 1, responses

        winner = reconciled[0]

        second = already_completed[0]

        assert winner["result"]["success"] is True

        assert winner["result"]["reconciled"] is True

        assert second["result"]["success"] is True

        assert second["result"]["reconciled"] is False

        for response in responses:

            assert (
                response["result"][
                    "business_operation_repeated"
                ]
                is False
            )

        print(
            "PASS: Winning administrator:",
            winner["operator"],
        )

        print(
            "PASS: Second request returned already_completed:",
            second["operator"],
        )

        # -------------------------------------------------
        # 5. Verify final receipt validation occurred once.
        # -------------------------------------------------

        assert validation_count == 1, validation_count

        print("PASS: Final locked validation invoked once")

        # -------------------------------------------------
        # 6. Verify persisted database state.
        # -------------------------------------------------

        after = await read_state()

        for key in (
            "customer",
            "order",
            "approval",
            "receipts",
        ):

            assert after[key] == before[key], (
                f"Unexpected mutation of {key}"
            )

        print("PASS: Business records remain unchanged")

        assert after["action"]["status"] == "completed"

        assert after["action"]["completed_at"] is not None

        mutable_fields = {
            "status",
            "completed_at",
            "result_data",
        }

        for key, value in before["action"].items():

            if key not in mutable_fields:

                assert after["action"][key] == value

        print("PASS: Only expected AgentAction fields changed")

        # -------------------------------------------------
        # 7. Verify original execution metadata.
        # -------------------------------------------------

        audit = json.loads(
            after["action"]["result_data"]
        )

        assert audit["execution_status"] == "completed"

        assert audit["tool_result"] == receipt_data

        for key, value in claim.items():

            if key != "execution_status":

                assert audit[key] == value, key

        assert "execution_token_hash" not in audit

        assert "execution_token" not in audit

        print("PASS: Original execution metadata preserved")

        # -------------------------------------------------
        # 8. Verify only the winner's audit was saved.
        # -------------------------------------------------

        reconciliation = audit["reconciliation"]

        assert (
            reconciliation["method"]
            == "verified_execution_receipt"
        )

        assert (
            reconciliation["receipt_id"]
            == str(receipt_id)
        )

        assert (
            reconciliation["reconciled_by"]
            == winner["operator"]
        )

        assert (
            reconciliation["reason"]
            == winner["reason"]
        )

        assert (
            reconciliation["business_operation_repeated"]
            is False
        )

        assert (
            reconciliation["reconciled_at"]
            == winner["result"]["reconciled_at"]
        )

        assert (
            datetime.fromisoformat(
                reconciliation["reconciled_at"]
            )
            == after["action"]["completed_at"]
        )

        print("PASS: Winning reconciliation audit preserved")

        assert len(after["receipts"]) == 1

        assert (
            after["receipts"][0]["id"]
            == receipt_id
        )

        print("PASS: Original receipt remains unchanged")

        # -------------------------------------------------
        # 9. Attempt reconciliation a third time.
        # -------------------------------------------------

        repeated = await attempt_reconciliation(
            "administrator-c",
            "Repeated reconciliation attempt",
        )

        assert (
            repeated["result"]["classification"]
            == "already_completed"
        )

        assert repeated["result"]["reconciled"] is False

        assert await read_state() == after

        print("PASS: Subsequent reconciliation is a no-op")

        print(
            "\nALL CONCURRENT RECONCILIATION TESTS PASSED"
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

                        for model, record_id in [
                            (Approval, approval_id),
                            (AgentAction, action_id),
                            (Order, order_id),
                            (Customer, customer_id),
                        ]:

                            await db.execute(
                                delete(model).where(
                                    model.id == record_id
                                )
                            )

                print("PASS: Test records cleaned up")

        finally:

            await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())