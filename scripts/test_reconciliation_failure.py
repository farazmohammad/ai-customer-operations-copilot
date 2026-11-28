import asyncio
import json

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import delete, inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
    ExecutionReceipt,
)

from app.database.session import SessionLocal, engine

from app.services.execution_reconciliation_service import (
    reconcile_interrupted_action,
)


OPERATOR = "reconciliation-failure-admin"

REASON = "Verified execution receipt"


# ---------------------------------------------------------
# Capture model state
# ---------------------------------------------------------

def snapshot(obj):

    if obj is None:
        return None

    return {
        column.key: getattr(obj, column.key)
        for column in inspect(type(obj)).column_attrs
    }


# ---------------------------------------------------------
# Run an isolated failure scenario
# ---------------------------------------------------------

async def run_scenario(failure_mode):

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

    failure_count = 0

    simulated_error = (
        f"Simulated reconciliation failure: {failure_mode}"
    )

    original_commit = AsyncSession.commit

    claim = {
        "execution_status": "claimed",
        "execution_started_at": started_at.isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Original approval comment",
        "original_approval_reason": original_reason,
        "execution_token_consumed_at": consumed_at.isoformat(),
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
    # Inject a commit failure.
    # -----------------------------------------------------

    async def failing_commit(db):

        nonlocal failure_count

        if not db.info.get("reconciliation_failure_test"):

            return await original_commit(db)

        # Confirm that the action is being finalized.

        action = await db.get(
            AgentAction,
            action_id,
        )

        assert action is not None
        assert action.status == "completed"

        # Send the audit update to PostgreSQL.

        await db.flush()

        failure_count += 1

        if failure_mode == "before_commit":

            # SQL has been flushed, but not committed.

            raise RuntimeError(simulated_error)

        if failure_mode == "after_commit":

            # Commit the actual audit update first.

            await original_commit(db)

            # Simulate losing the commit acknowledgement.

            raise ConnectionError(simulated_error)

        raise ValueError("Unsupported failure mode")

    # -----------------------------------------------------
    # Read persisted database state.
    # -----------------------------------------------------

    async def read_state():

        async with SessionLocal() as db:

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
                "receipt": snapshot(
                    await db.get(
                        ExecutionReceipt,
                        receipt_id,
                    )
                ),
            }

    # -----------------------------------------------------
    # Execute reconciliation.
    # -----------------------------------------------------

    async def attempt_reconciliation(inject_failure=False):

        async with SessionLocal() as db:

            if inject_failure:

                db.info["reconciliation_failure_test"] = True

            result = await reconcile_interrupted_action(
                db=db,
                action_id=action_id,
                reconciled_by=OPERATOR,
                reason=REASON,
            )

            assert not db.in_transaction()

            return result

    try:

        # -------------------------------------------------
        # 1. Create isolated test records.
        # -------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Reconciliation Failure Test",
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
                        product_name="Failure Test Product",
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
                        customer_id=customer_id,
                        resource_id=order_id,
                        action_type="cancel_order",
                        created_at=receipt_created_at,
                        result_data=json.dumps(receipt_data),
                    )
                )

        fixtures_created = True

        print(f"\nSCENARIO: {failure_mode}")

        # -------------------------------------------------
        # 2. Capture initial database state.
        # -------------------------------------------------

        before = await read_state()

        assert before["action"]["status"] == "executing"
        assert before["action"]["completed_at"] is None
        assert before["order"]["status"] == "cancelled"

        print("PASS: Initial database state verified")

        # -------------------------------------------------
        # 3. Inject the failure.
        # -------------------------------------------------

        with patch.object(
            AsyncSession,
            "commit",
            new=failing_commit,
        ):

            result = await attempt_reconciliation(
                inject_failure=True,
            )

        assert failure_count == 1

        assert result["success"] is False

        # Both exceptions occur within db.commit(),
        # so the service must report uncertainty.

        assert (
            result["classification"]
            == "reconciliation_outcome_unknown"
        ), result

        assert (
            result["business_operation_repeated"]
            is False
        )

        assert simulated_error not in json.dumps(result)

        print("PASS: Commit exception handled safely")
        print("PASS: Internal exception details sanitized")

        # -------------------------------------------------
        # 4. Verify actual persisted state.
        # -------------------------------------------------

        after = await read_state()

        for key in (
            "customer",
            "order",
            "approval",
            "receipt",
        ):

            assert after[key] == before[key], key

        print("PASS: Business records remain unchanged")

        if failure_mode == "before_commit":

            assert after == before

            assert after["action"]["status"] == "executing"

            assert after["action"]["completed_at"] is None

            print("PASS: Uncommitted audit update rolled back")

        else:

            assert after["action"]["status"] == "completed"

            assert after["action"]["completed_at"] is not None

            audit = json.loads(
                after["action"]["result_data"]
            )

            assert audit["execution_status"] == "completed"

            assert audit["tool_result"] == receipt_data

            assert (
                audit["reconciliation"]["receipt_id"]
                == str(receipt_id)
            )

            print("PASS: Committed audit survived exception")

        # -------------------------------------------------
        # 5. Repeat reconciliation without fault injection.
        # -------------------------------------------------

        repeated = await attempt_reconciliation()

        assert repeated["success"] is True

        assert (
            repeated["business_operation_repeated"]
            is False
        )

        if failure_mode == "before_commit":

            assert (
                repeated["classification"]
                == "reconciled"
            )

            assert repeated["reconciled"] is True

            print("PASS: Rolled-back action reconciled safely")

        else:

            assert (
                repeated["classification"]
                == "already_completed"
            )

            assert repeated["reconciled"] is False

            assert await read_state() == after

            print("PASS: Committed reconciliation not repeated")

        # -------------------------------------------------
        # 6. Verify final audit integrity.
        # -------------------------------------------------

        final_state = await read_state()

        assert final_state["action"]["status"] == "completed"

        assert final_state["action"]["completed_at"] is not None

        for key in (
            "customer",
            "order",
            "approval",
            "receipt",
        ):

            assert final_state[key] == before[key], key

        final_audit = json.loads(
            final_state["action"]["result_data"]
        )

        for key, value in claim.items():

            if key != "execution_status":

                assert final_audit[key] == value, key

        assert final_audit["execution_status"] == "completed"

        assert final_audit["tool_result"] == receipt_data

        assert (
            final_audit["reconciliation"]["reconciled_by"]
            == OPERATOR
        )

        assert (
            final_audit["reconciliation"]["reason"]
            == REASON
        )

        assert (
            final_audit["reconciliation"]["business_operation_repeated"]
            is False
        )

        print("PASS: Original execution metadata preserved")
        print("PASS: Final reconciliation audit verified")
        print(f"PASS: {failure_mode} scenario completed")

    finally:

        # -------------------------------------------------
        # 7. Clean up synthetic test records.
        # -------------------------------------------------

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


async def main():

    try:

        await run_scenario("before_commit")

        await run_scenario("after_commit")

        print(
            "\nALL RECONCILIATION FAILURE TESTS PASSED"
        )

    finally:

        await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())