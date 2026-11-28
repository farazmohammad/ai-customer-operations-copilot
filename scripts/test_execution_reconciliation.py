import asyncio
import json

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import delete, inspect, select

from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
    ExecutionReceipt,
)

from app.database.session import SessionLocal, engine

from app.services import cancel_order_tool_service

from app.services.execution_reconciliation_service import (
    reconcile_interrupted_action,
)


RECONCILER = "reconciliation-test-admin"

REASON = "Verified committed cancellation receipt"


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


# ---------------------------------------------------------
# Run an isolated reconciliation scenario
# ---------------------------------------------------------

async def run_scenario(
    name,
    expected_classification,
    receipt_exists=True,
    receipt_mutation=None,
    claim_mutation=None,
    order_status="cancelled",
    age_minutes=30,
    reconciler=RECONCILER,
    reason=REASON,
):

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()
    receipt_id = uuid4()

    order_number = (
        100000000 + uuid4().int % 900000000
    )

    now = datetime.now(timezone.utc)

    approved_at = now - timedelta(
        minutes=age_minutes,
        seconds=3,
    )

    started_at = approved_at + timedelta(seconds=1)

    consumed_at = started_at + timedelta(seconds=1)

    receipt_created_at = consumed_at + timedelta(seconds=1)

    original_reason = "Cancellation requires approval"

    approver = "original-approving-admin"

    fixtures_created = False

    claim = {
        "execution_status": "claimed",
        "execution_started_at": started_at.isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Original approval comment",
        "original_approval_reason": original_reason,
        "execution_token_consumed_at": consumed_at.isoformat(),
    }

    if claim_mutation is not None:
        claim_mutation(claim)

    receipt_result = {
        "success": True,
        "order_id": str(order_id),
        "order_number": order_number,
        "previous_status": "pending",
        "status": "cancelled",
        "message": "Order cancelled successfully.",
    }

    # -----------------------------------------------------
    # Retrieve persisted state using a fresh session.
    # -----------------------------------------------------

    async def read_state():

        async with SessionLocal() as db:

            receipt_query = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            receipts = receipt_query.scalars().all()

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
    # Execute reconciliation in a dedicated session.
    # -----------------------------------------------------

    async def attempt_reconciliation(
        operator=reconciler,
        comment=reason,
    ):

        async with SessionLocal() as db:

            result = await reconcile_interrupted_action(
                db=db,
                action_id=action_id,
                reconciled_by=operator,
                reason=comment,
            )

            # The service must release its transaction
            # before returning.

            assert not db.in_transaction()

            return result

    try:

        # -------------------------------------------------
        # 1. Create isolated database records.
        # -------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Reconciliation Test Customer",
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
                        status=order_status,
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
                        resolved_at=approved_at,
                        reason=original_reason,
                    )
                )

                await db.flush()

                if receipt_exists:

                    receipt = ExecutionReceipt(
                        id=receipt_id,
                        agent_action_id=action_id,
                        approval_id=approval_id,
                        action_type="cancel_order",
                        customer_id=customer_id,
                        resource_id=order_id,
                        created_at=receipt_created_at,
                        result_data=json.dumps(
                            receipt_result
                        ),
                    )

                    if receipt_mutation is not None:

                        receipt_mutation(receipt)

                    db.add(receipt)

        fixtures_created = True

        # -------------------------------------------------
        # 2. Capture the original database state.
        # -------------------------------------------------

        before = await read_state()

        assert before["action"]["status"] == "executing"
        assert before["action"]["completed_at"] is None

        # -------------------------------------------------
        # 3. Execute reconciliation.
        #
        # Guard against accidental invocation of the
        # cancellation service or receipt creation.
        # -------------------------------------------------

        with patch.object(
            cancel_order_tool_service,
            "cancel_order",
            side_effect=AssertionError(
                "Reconciliation must not cancel an order."
            ),
        ) as mocked_cancel, patch.object(
            cancel_order_tool_service,
            "create_execution_receipt",
            side_effect=AssertionError(
                "Reconciliation must not create a receipt."
            ),
        ) as mocked_receipt:

            result = await attempt_reconciliation()

            mocked_cancel.assert_not_called()
            mocked_receipt.assert_not_called()

        assert (
            result["classification"]
            == expected_classification
        ), {
            "scenario": name,
            "expected": expected_classification,
            "actual": result,
        }

        assert (
            result["business_operation_repeated"]
            is False
        )

        # -------------------------------------------------
        # 4. Retrieve the final persisted state.
        # -------------------------------------------------

        after = await read_state()

        # These records must never change.

        for key in (
            "customer",
            "order",
            "approval",
            "receipts",
        ):

            assert after[key] == before[key], (
                f"Unexpected mutation of {key}"
            )

        # -------------------------------------------------
        # 5. Verify successful reconciliation.
        # -------------------------------------------------

        if expected_classification == "reconciled":

            assert result["success"] is True
            assert result["reconciled"] is True

            assert result["action_id"] == str(action_id)
            assert result["approval_id"] == str(approval_id)
            assert result["receipt_id"] == str(receipt_id)

            assert (
                result["action_status"]
                == "completed"
            )

            action = after["action"]

            assert action["status"] == "completed"
            assert action["completed_at"] is not None

            # All other action attributes must remain
            # unchanged except the expected audit fields.

            mutable_fields = {
                "status",
                "completed_at",
                "result_data",
            }

            for key, value in before["action"].items():

                if key not in mutable_fields:

                    assert action[key] == value, key

            audit = json.loads(
                action["result_data"]
            )

            assert audit["execution_status"] == "completed"

            # Preserve the original execution claim.

            for key, value in claim.items():

                if key != "execution_status":

                    assert audit[key] == value, key

            # Verify receipt evidence.

            assert audit["tool_result"] == receipt_result

            assert "execution_token_hash" not in audit

            assert "execution_token" not in audit

            # Verify reconciliation metadata.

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
                == reconciler.strip()
            )

            assert (
                reconciliation["reason"]
                == reason.strip()
            )

            assert (
                reconciliation["business_operation_repeated"]
                is False
            )

            reconciled_at = datetime.fromisoformat(
                reconciliation["reconciled_at"]
            )

            assert (
                reconciled_at
                == action["completed_at"]
            )

            assert (
                result["reconciled_at"]
                == reconciliation["reconciled_at"]
            )

            print("PASS: Original approval metadata preserved")
            print("PASS: Original execution claim preserved")
            print("PASS: Reconciliation metadata verified")
            print("PASS: Only expected AgentAction fields changed")

            # ---------------------------------------------
            # 6. Verify sequential idempotency.
            # ---------------------------------------------

            repeated = await attempt_reconciliation(
                operator="second-reconciliation-admin",
                comment="Repeated reconciliation attempt",
            )

            assert repeated["success"] is True

            assert (
                repeated["classification"]
                == "already_completed"
            )

            assert repeated["reconciled"] is False

            assert (
                repeated["business_operation_repeated"]
                is False
            )

            # The repeated attempt must not overwrite
            # the original reconciliation metadata.

            assert await read_state() == after

            print("PASS: Repeated reconciliation is a no-op")

        # -------------------------------------------------
        # 7. Verify rejected reconciliation.
        # -------------------------------------------------

        else:

            assert result["success"] is False

            assert after == before, (
                "Rejected reconciliation modified database state."
            )

        print(
            f"PASS: {name} -> {expected_classification}"
        )

    finally:

        # -------------------------------------------------
        # 8. Clean up synthetic database records.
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


# ---------------------------------------------------------
# Run all reconciliation tests
# ---------------------------------------------------------

async def main():

    try:

        # 1. Successful reconciliation and idempotency.

        await run_scenario(
            name="Valid receipt reconciliation",
            expected_classification="reconciled",
        )

        # 2. Missing receipt.

        await run_scenario(
            name="Missing execution receipt",
            expected_classification="receipt_missing",
            receipt_exists=False,
        )

        # 3. Incorrect resource identifier.

        await run_scenario(
            name="Mismatched execution receipt",
            expected_classification="receipt_context_mismatch",
            receipt_mutation=lambda r: setattr(
                r,
                "resource_id",
                uuid4(),
            ),
        )

        # 4. Recent execution.

        await run_scenario(
            name="Recent execution protected",
            expected_classification="recent_execution",
            age_minutes=5,
        )

        # 5. Invalid execution token metadata.

        await run_scenario(
            name="Unconsumed execution token",
            expected_classification="invalid_token_state",
            claim_mutation=lambda c: c.update({
                "execution_token_consumed_at": None,
                "execution_token_hash": "a" * 64,
            }),
        )

        # 6. Inconsistent business state.

        await run_scenario(
            name="Inconsistent order status",
            expected_classification=(
                "receipt_business_state_mismatch"
            ),
            order_status="pending",
        )

        # 7. Invalid reconciler identity.

        await run_scenario(
            name="Empty reconciler rejected",
            expected_classification="invalid_reconciler",
            reconciler="   ",
        )

        # 8. Invalid reconciliation reason.

        await run_scenario(
            name="Empty reconciliation reason rejected",
            expected_classification=(
                "invalid_reconciliation_reason"
            ),
            reason="   ",
        )

        # 9. Nonexistent agent action.

        async with SessionLocal() as db:

            result = await reconcile_interrupted_action(
                db=db,
                action_id=uuid4(),
                reconciled_by=RECONCILER,
                reason=REASON,
            )

            assert result["success"] is False

            assert (
                result["classification"]
                == "action_not_found"
            )

            assert not db.in_transaction()

        print("PASS: Nonexistent action rejected")

        # 10. Existing caller-owned transaction.

        async with SessionLocal() as db:

            async with db.begin():

                result = await reconcile_interrupted_action(
                    db=db,
                    action_id=uuid4(),
                    reconciled_by=RECONCILER,
                    reason=REASON,
                )

                assert result["success"] is False

                assert (
                    result["classification"]
                    == "transaction_already_active"
                )

                assert db.in_transaction()

        print("PASS: Caller-owned transaction preserved")

        print(
            "\nALL EXECUTION RECONCILIATION TESTS PASSED"
        )

    finally:

        await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())