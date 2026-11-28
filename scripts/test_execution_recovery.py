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
)

from app.database.session import SessionLocal, engine

from app.services.execution_recovery_service import (
    assess_interrupted_action,
    STALE_AFTER_MINUTES,
)


# ---------------------------------------------------------
# Capture database record state
# ---------------------------------------------------------

def snapshot(record):

    return {
        column.key: getattr(record, column.key)
        for column in inspect(record).mapper.column_attrs
    }


# ---------------------------------------------------------
# Run an individual recovery scenario
# ---------------------------------------------------------

async def run_scenario(
    name,
    expected_classification,
    *,
    order_status="pending",
    action_status="executing",
    approval_status="approved",
    age_minutes=30,
    audit_overrides=None,
    parameter_overrides=None,
    invalid_parameters=False,
    action_type="cancel_order",
    expected_recommendation="manual_review",
):

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 1000000000 + (
        uuid4().int % 1000000000
    )

    now = datetime.now(timezone.utc)

    started_at = now - timedelta(
        minutes=age_minutes
    )

    original_reason = (
        "Order cancellation requires approval"
    )

    approver = "recovery_test_admin"

    records_created = False

    # Prepare stored execution metadata.

    audit = {
        "execution_status": "claimed",
        "execution_started_at": started_at.isoformat(),
        "approval_id": str(approval_id),
        "approved_by": approver,
        "approver_comment": "Approved for recovery testing",
        "original_approval_reason": original_reason,
    }

    if audit_overrides:

        audit.update(audit_overrides)

    # Prepare stored action parameters.

    parameters = {
        "customer_id": str(customer_id),
        "order_id": str(order_id),
    }

    if parameter_overrides:

        parameters.update(parameter_overrides)

    if invalid_parameters:

        input_data = "invalid-json"

    else:

        input_data = json.dumps(parameters)

    try:

        # STEP 1: Create isolated test records.

        async with SessionLocal() as db:

            customer = Customer(
                id=customer_id,
                name="Recovery Test Customer",
                email=f"{customer_id.hex}@example.test",
                phone=customer_id.hex[:20],
            )

            db.add(customer)

            await db.flush()

            order = Order(
                id=order_id,
                customer_id=customer_id,
                order_number=order_number,
                product_name="Recovery Test Product",
                amount=Decimal("500.00"),
                status=order_status,
            )

            action = AgentAction(
                id=action_id,
                conversation_id=None,
                action_type=action_type,
                risk_level="high",
                status=action_status,
                input_data=input_data,
                result_data=json.dumps(audit),
                completed_at=(
                    now
                    if action_status == "completed"
                    else None
                ),
            )

            db.add_all([order, action])

            await db.flush()

            approval = Approval(
                id=approval_id,
                agent_action_id=action_id,
                status=approval_status,
                reason=original_reason,
                approved_by=(
                    approver
                    if approval_status == "approved"
                    else None
                ),
                resolved_at=(
                    started_at
                    if approval_status == "approved"
                    else None
                ),
            )

            db.add(approval)

            await db.commit()

            records_created = True

        # STEP 2: Capture original database state.

        async with SessionLocal() as db:

            action = await db.get(
                AgentAction,
                action_id,
            )

            order = await db.get(
                Order,
                order_id,
            )

            approval = await db.get(
                Approval,
                approval_id,
            )

            customer = await db.get(
                Customer,
                customer_id,
            )

            original_state = {
                "action": snapshot(action),
                "order": snapshot(order),
                "approval": snapshot(approval),
                "customer": snapshot(customer),
            }

            # STEP 3: Execute the real recovery service.

            assessment = await assess_interrupted_action(
                db=db,
                action=action,
                now=now,
            )

            # Verify recovery classification.

            assert (
                assessment["classification"]
                == expected_classification
            ), (
                f"{name}: Expected "
                f"{expected_classification}, "
                f"received {assessment}"
            )

            # Verify recovery recommendation.

            assert (
                assessment["recommendation"]
                == expected_recommendation
            ), assessment

            # Verify safety policies.

            assert (
                assessment["automatic_retry_allowed"]
                is False
            )

            assert (
                assessment["automatic_resolution_allowed"]
                is False
            )

            # Verify assessment identity.

            assert assessment["action_id"] == str(
                action_id
            )

            assert (
                assessment["action_status"]
                == action_status
            )

            # Verify no pending ORM modifications.

            assert not db.new
            assert not db.dirty
            assert not db.deleted

            # Verify cancellation evidence.

            if expected_classification in {
                "cancellation_observed",
                "cancellation_not_observed",
            }:

                evidence = assessment["evidence"]

                assert evidence["order_id"] == str(
                    order_id
                )

                assert evidence["customer_id"] == str(
                    customer_id
                )

                assert (
                    evidence["observed_order_status"]
                    == order_status
                )

                assert evidence["approval_id"] == str(
                    approval_id
                )

            # Commit the assessment session deliberately.
            # Any unintended transactional writes would
            # become visible to the next session.

            await db.commit()

        # STEP 4: Verify persisted database state.

        async with SessionLocal() as db:

            action = await db.get(
                AgentAction,
                action_id,
            )

            order = await db.get(
                Order,
                order_id,
            )

            approval = await db.get(
                Approval,
                approval_id,
            )

            customer = await db.get(
                Customer,
                customer_id,
            )

            current_state = {
                "action": snapshot(action),
                "order": snapshot(order),
                "approval": snapshot(approval),
                "customer": snapshot(customer),
            }

            assert current_state == original_state, (
                f"{name}: Recovery modified database records"
            )

        print(f"PASS: {name}")

        print(
            f"  Classification: "
            f"{assessment['classification']}"
        )

        print(
            f"  Recommendation: "
            f"{assessment['recommendation']}"
        )

        print("  Automatic retry: blocked")
        print("  Automatic resolution: blocked")
        print("  Database state: unchanged")

    finally:

        # STEP 5: Remove only temporary test records.

        if records_created:

            async with SessionLocal() as db:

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

                await db.commit()

            print("  Cleanup: completed")


# ---------------------------------------------------------
# Execute all recovery scenarios
# ---------------------------------------------------------

async def main():

    try:

        print("=" * 65)
        print("EXECUTION RECOVERY INTEGRATION TESTS")
        print("=" * 65)

        # TEST 1: Recent execution.

        await run_scenario(
            name="Recent execution",
            expected_classification="recent_execution",
            age_minutes=5,
            expected_recommendation="leave_unchanged",
        )

        # TEST 2: Cancellation observed.

        await run_scenario(
            name="Stale action with cancelled order",
            expected_classification="cancellation_observed",
            order_status="cancelled",
            age_minutes=STALE_AFTER_MINUTES + 5,
        )

        # TEST 3: Cancellation not observed.

        await run_scenario(
            name="Stale action with pending order",
            expected_classification="cancellation_not_observed",
            order_status="pending",
        )

        # TEST 4: Missing execution timestamp.

        await run_scenario(
            name="Missing execution timestamp",
            expected_classification="invalid_execution_timestamp",
            audit_overrides={
                "execution_started_at": None,
            },
        )

        # TEST 5: Future execution timestamp.

        await run_scenario(
            name="Future execution timestamp",
            expected_classification="future_execution_timestamp",
            age_minutes=-10,
        )

        # TEST 6: Invalid approval reference.

        await run_scenario(
            name="Invalid approval reference",
            expected_classification="invalid_approval_reference",
            audit_overrides={
                "approval_id": "invalid-uuid",
            },
        )

        # TEST 7: Missing approval record.

        await run_scenario(
            name="Missing approval record",
            expected_classification="approval_not_found",
            audit_overrides={
                "approval_id": str(uuid4()),
            },
        )

        # TEST 8: Approval not granted.

        await run_scenario(
            name="Approval not granted",
            expected_classification="approval_not_granted",
            approval_status="pending",
        )

        # TEST 9: Incorrect order ownership.

        await run_scenario(
            name="Incorrect customer ownership",
            expected_classification="order_not_found",
            parameter_overrides={
                "customer_id": str(uuid4()),
            },
        )

        # TEST 10: Unsupported action.

        await run_scenario(
            name="Unsupported action type",
            expected_classification="unsupported_action",
            action_type="refund_order",
        )

        # TEST 11: Completed action.

        await run_scenario(
            name="Already completed action",
            expected_classification="not_executing",
            action_status="completed",
            expected_recommendation="no_action",
        )

        # TEST 12: Invalid stored parameters.

        await run_scenario(
            name="Invalid action parameters",
            expected_classification="invalid_action_parameters",
            invalid_parameters=True,
        )

        print("\n" + "=" * 65)
        print("ALL EXECUTION RECOVERY TESTS PASSED")
        print("Total scenarios passed: 12")
        print("=" * 65)

    finally:

        await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())