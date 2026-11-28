import asyncio
import json

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, inspect

from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
    ExecutionReceipt,
)

from app.database.session import SessionLocal, engine

from app.services.execution_recovery_service import (
    assess_interrupted_action,
)


NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------
# Capture persisted model state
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
# Run an isolated recovery scenario
# ---------------------------------------------------------

async def run_scenario(
    name,
    expected_classification,
    order_status="cancelled",
    receipt_exists=True,
    receipt_mutation=None,
    claim_mutation=None,
    parameters_mutation=None,
    approval_status="approved",
    age_minutes=30,
):

    customer_id = uuid4()
    other_customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()
    receipt_id = uuid4()

    order_number = (
        100000000 + uuid4().int % 900000000
    )

    approver = "recovery-test-admin"

    original_reason = "Cancellation requires approval"

    approved_at = NOW - timedelta(
        minutes=age_minutes,
        seconds=3,
    )

    started_at = approved_at + timedelta(seconds=1)

    consumed_at = started_at + timedelta(seconds=1)

    receipt_created_at = consumed_at + timedelta(seconds=1)

    fixtures_created = False

    claim = {
        "execution_status": "claimed",
        "execution_started_at": started_at.isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Receipt-aware recovery test",
        "original_approval_reason": original_reason,
        "execution_token_consumed_at": consumed_at.isoformat(),
    }

    parameters = {
        "customer_id": str(customer_id),
        "order_number": order_number,
    }

    if claim_mutation is not None:

        claim_mutation(claim)

    if parameters_mutation is not None:

        parameters_mutation(parameters)

    try:

        # -------------------------------------------------
        # 1. Create isolated database fixtures.
        # -------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Receipt Recovery Test",
                        email=f"{customer_id}@example.test",
                        phone=customer_id.hex[:20],
                    )
                )

                db.add(
                    Customer(
                        id=other_customer_id,
                        name="Other Recovery Test Customer",
                        email=f"{other_customer_id}@example.test",
                        phone=other_customer_id.hex[:20],
                    )
                )

                await db.flush()

                db.add(
                    Order(
                        id=order_id,
                        customer_id=customer_id,
                        order_number=order_number,
                        product_name="Recovery Test Product",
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
                        input_data=json.dumps(parameters),
                        result_data=json.dumps(claim),
                    )
                )

                await db.flush()

                db.add(
                    Approval(
                        id=approval_id,
                        agent_action_id=action_id,
                        status=approval_status,
                        approved_by=approver,
                        reason=original_reason,
                        resolved_at=approved_at,
                    )
                )

                await db.flush()

                # Create receipt when required by the scenario.

                if receipt_exists:

                    receipt = ExecutionReceipt(
                        id=receipt_id,
                        agent_action_id=action_id,
                        approval_id=approval_id,
                        action_type="cancel_order",
                        customer_id=customer_id,
                        resource_id=order_id,
                        created_at=receipt_created_at,
                        result_data=json.dumps({
                            "success": True,
                            "order_id": str(order_id),
                            "order_number": order_number,
                            "previous_status": "pending",
                            "status": "cancelled",
                            "message": (
                                "Order cancelled successfully."
                            ),
                        }),
                    )

                    if receipt_mutation is not None:

                        receipt_mutation(
                            receipt,
                            other_customer_id,
                        )

                    db.add(receipt)

        fixtures_created = True

        # -------------------------------------------------
        # 2. Read persisted fixtures.
        # -------------------------------------------------

        async with SessionLocal() as db:

            action = await db.get(
                AgentAction,
                action_id,
            )

            approval = await db.get(
                Approval,
                approval_id,
            )

            order = await db.get(
                Order,
                order_id,
            )

            receipt = await db.get(
                ExecutionReceipt,
                receipt_id,
            )

            assert action is not None
            assert approval is not None
            assert order is not None

            before = {
                "action": snapshot(action),
                "approval": snapshot(approval),
                "order": snapshot(order),
                "receipt": snapshot(receipt),
            }

            # ---------------------------------------------
            # 3. Execute the real recovery service.
            # ---------------------------------------------

            assessment = await assess_interrupted_action(
                db=db,
                action=action,
                now=NOW,
            )

            # ---------------------------------------------
            # 4. Validate the classification.
            # ---------------------------------------------

            assert (
                assessment["classification"]
                == expected_classification
            ), {
                "scenario": name,
                "expected": expected_classification,
                "actual": assessment,
            }

            assert (
                assessment["action_id"]
                == str(action_id)
            )

            assert (
                assessment["action_type"]
                == "cancel_order"
            )

            assert (
                assessment["action_status"]
                == "executing"
            )

            assert (
                assessment["automatic_retry_allowed"]
                is False
            )

            assert (
                assessment["automatic_resolution_allowed"]
                is False
            )

            # ---------------------------------------------
            # 5. Validate recommendation.
            # ---------------------------------------------

            if expected_classification == "receipt_verified":

                assert (
                    assessment["recommendation"]
                    == "eligible_for_reconciliation"
                )

                evidence = assessment["evidence"]

                assert evidence["receipt_found"] is True

                assert evidence["receipt_id"] == str(
                    receipt_id
                )

                assert evidence["approval_id"] == str(
                    approval_id
                )

                assert evidence["customer_id"] == str(
                    customer_id
                )

                assert evidence["order_id"] == str(
                    order_id
                )

                assert (
                    evidence["observed_order_status"]
                    == "cancelled"
                )

                assert evidence.get(
                    "execution_token_consumed_at"
                )

            elif expected_classification == "recent_execution":

                assert (
                    assessment["recommendation"]
                    == "leave_unchanged"
                )

            else:

                assert (
                    assessment["recommendation"]
                    == "manual_review"
                )

            if expected_classification == "receipt_missing":

                assert (
                    assessment["evidence"]["receipt_found"]
                    is False
                )

                assert (
                    assessment["evidence"][
                        "observed_order_status"
                    ]
                    == order_status
                )

            # ---------------------------------------------
            # 6. Verify no ORM changes were introduced.
            # ---------------------------------------------

            assert not db.new
            assert not db.dirty
            assert not db.deleted

            after = {
                "action": snapshot(action),
                "approval": snapshot(approval),
                "order": snapshot(order),
                "receipt": snapshot(receipt),
            }

            assert before == after

            # Deliberately commit the assessment session.
            # A read-only assessment must persist no changes.

            await db.commit()

        # -------------------------------------------------
        # 7. Verify actual persisted state independently.
        # -------------------------------------------------

        async with SessionLocal() as db:

            persisted = {
                "action": snapshot(
                    await db.get(AgentAction, action_id)
                ),
                "approval": snapshot(
                    await db.get(Approval, approval_id)
                ),
                "order": snapshot(
                    await db.get(Order, order_id)
                ),
                "receipt": snapshot(
                    await db.get(
                        ExecutionReceipt,
                        receipt_id,
                    )
                ),
            }

            assert persisted == before

        print(
            f"PASS: {name} -> {expected_classification}"
        )

    finally:

        # -------------------------------------------------
        # 8. Clean up only synthetic test records.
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
                        (Customer, other_customer_id),
                    ]:

                        await db.execute(
                            delete(model).where(
                                model.id == record_id
                            )
                        )


# ---------------------------------------------------------
# Execute all integration scenarios
# ---------------------------------------------------------

async def main():

    try:

        # 1. Valid committed execution evidence.

        await run_scenario(
            name="Valid execution receipt",
            expected_classification="receipt_verified",
        )

        # 2. Cancelled order without receipt.

        await run_scenario(
            name="Cancelled order without receipt",
            expected_classification="receipt_missing",
            receipt_exists=False,
        )

        # 3. Pending order without receipt.

        await run_scenario(
            name="Pending order without receipt",
            expected_classification="receipt_missing",
            order_status="pending",
            receipt_exists=False,
        )

        # 4. Incorrect receipt customer.

        await run_scenario(
            name="Incorrect receipt customer",
            expected_classification="receipt_context_mismatch",
            receipt_mutation=lambda r, customer: setattr(
                r,
                "customer_id",
                customer,
            ),
        )

        # 5. Incorrect receipt resource.

        await run_scenario(
            name="Incorrect receipt resource",
            expected_classification="receipt_context_mismatch",
            receipt_mutation=lambda r, customer: setattr(
                r,
                "resource_id",
                uuid4(),
            ),
        )

        # 6. Malformed receipt JSON.

        await run_scenario(
            name="Corrupted receipt JSON",
            expected_classification="invalid_receipt_result",
            receipt_mutation=lambda r, customer: setattr(
                r,
                "result_data",
                "invalid-json",
            ),
        )

        # 7. Invalid token consumption state.

        await run_scenario(
            name="Unconsumed execution token",
            expected_classification="invalid_token_state",
            claim_mutation=lambda c: c.update({
                "execution_token_consumed_at": None,
                "execution_token_hash": "a" * 64,
            }),
        )

        # 8. Inconsistent current order state.

        await run_scenario(
            name="Receipt conflicts with order status",
            expected_classification=(
                "receipt_business_state_mismatch"
            ),
            order_status="pending",
        )

        # 9. Recent execution must remain untouched.

        await run_scenario(
            name="Recent execution with valid receipt",
            expected_classification="recent_execution",
            age_minutes=5,
        )

        # 10. Invalid receipt timestamp.

        await run_scenario(
            name="Receipt created before authorization",
            expected_classification="invalid_receipt_timestamp",
            receipt_mutation=lambda r, customer: setattr(
                r,
                "created_at",
                NOW - timedelta(hours=2),
            ),
        )

        # 11. Approval must be granted.

        await run_scenario(
            name="Approval not granted",
            expected_classification="approval_not_granted",
            approval_status="pending",
        )

        # 12. Oversized order reference.

        await run_scenario(
            name="Oversized order reference",
            expected_classification="invalid_order_reference",
            parameters_mutation=lambda p: p.update({
                "order_number": "9" * 5000,
            }),
        )

        print(
            "\nPASS: All assessments preserved database state"
        )

        print(
            "PASS: Automatic retries and resolution remain disabled"
        )

        print(
            "\nALL 12 RECEIPT-AWARE RECOVERY TESTS PASSED"
        )

    finally:

        await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())