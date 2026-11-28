import json

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import inspect

from app.database.models import (
    AgentAction,
    Approval,
    Order,
    ExecutionReceipt,
)

from app.services.execution_receipt_validation_service import (
    validate_cancel_order_receipt,
)


NOW = datetime(
    2026, 1, 1, 10, 30,
    tzinfo=timezone.utc,
)


# ---------------------------------------------------------
# Create valid in-memory test objects
# ---------------------------------------------------------

def create_fixtures():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 1001

    approved_at = NOW - timedelta(minutes=25)

    started_at = approved_at + timedelta(seconds=1)

    consumed_at = started_at + timedelta(seconds=1)

    receipt_created_at = consumed_at + timedelta(seconds=1)

    approver = "receipt-test-admin"

    original_reason = "Cancellation requires approval"

    action = AgentAction(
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
        result_data=json.dumps({
            "execution_status": "claimed",
            "execution_started_at": started_at.isoformat(),
            "approval_id": str(approval_id),
            "approved_by": approver,
            "approver_comment": "Approved for receipt testing",
            "original_approval_reason": original_reason,
            "execution_token_consumed_at": consumed_at.isoformat(),
        }),
    )

    approval = Approval(
        id=approval_id,
        agent_action_id=action_id,
        status="approved",
        approved_by=approver,
        reason=original_reason,
        resolved_at=approved_at,
    )

    order = Order(
        id=order_id,
        customer_id=customer_id,
        order_number=order_number,
        product_name="Receipt Validation Product",
        amount=Decimal("999.00"),
        status="cancelled",
    )

    receipt = ExecutionReceipt(
        id=uuid4(),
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
            "message": "Order cancelled successfully.",
        }),
    )

    return {
        "action": action,
        "approval": approval,
        "order": order,
        "receipt": receipt,
    }


# ---------------------------------------------------------
# Modify a stored JSON field
# ---------------------------------------------------------

def update_json(obj, attribute, key, value):

    data = json.loads(
        getattr(obj, attribute)
    )

    data[key] = value

    setattr(
        obj,
        attribute,
        json.dumps(data),
    )


# ---------------------------------------------------------
# Capture model state
# ---------------------------------------------------------

def snapshot(fixtures):

    state = {}

    for name, obj in fixtures.items():

        if obj is None:

            state[name] = None

            continue

        mapper = inspect(type(obj))

        state[name] = {
            column.key: getattr(obj, column.key)
            for column in mapper.column_attrs
        }

    return state


# ---------------------------------------------------------
# Execute an individual validation scenario
# ---------------------------------------------------------

def run_test(
    name,
    expected_classification,
    mutate=None,
):

    fixtures = create_fixtures()

    if mutate is not None:
        mutate(fixtures)

    before = snapshot(fixtures)

    validation = validate_cancel_order_receipt(
        **fixtures,
        now=NOW,
    )

    assert (
        validation["classification"]
        == expected_classification
    ), validation

    if expected_classification == "receipt_verified":

        assert validation["valid"] is True

        assert validation["result"]["success"] is True

        assert (
            validation["result"]["status"]
            == "cancelled"
        )

        assert validation["evidence"]["receipt_id"] == str(
            fixtures["receipt"].id
        )

    else:

        assert validation["valid"] is False

        assert validation["result"] is None

    # Verify the validator changed no model attributes.

    assert snapshot(fixtures) == before

    print(f"PASS: {name}")


# ---------------------------------------------------------
# Test scenarios
# ---------------------------------------------------------

def main():

    # 1. Valid receipt.

    run_test(
        "Valid execution receipt accepted",
        "receipt_verified",
    )

    # 2. Missing receipt.

    run_test(
        "Missing receipt rejected",
        "receipt_missing",
        lambda f: f.update(receipt=None),
    )

    # 3. Action already completed.

    run_test(
        "Completed action rejected",
        "invalid_execution_context",
        lambda f: setattr(
            f["action"],
            "status",
            "completed",
        ),
    )

    # 4. Approval not granted.

    run_test(
        "Pending approval rejected",
        "invalid_execution_context",
        lambda f: setattr(
            f["approval"],
            "status",
            "pending",
        ),
    )

    # 5. Invalid execution claim.

    run_test(
        "Invalid execution claim rejected",
        "invalid_execution_claim",
        lambda f: update_json(
            f["action"],
            "result_data",
            "execution_status",
            "failed",
        ),
    )

    # 6. Incorrect receipt customer.

    run_test(
        "Incorrect receipt customer rejected",
        "receipt_context_mismatch",
        lambda f: setattr(
            f["receipt"],
            "customer_id",
            uuid4(),
        ),
    )

    # 7. Incorrect approval ID.

    run_test(
        "Incorrect receipt approval rejected",
        "receipt_context_mismatch",
        lambda f: setattr(
            f["receipt"],
            "approval_id",
            uuid4(),
        ),
    )

    # 8. Incorrect resource ID.

    run_test(
        "Incorrect receipt resource rejected",
        "receipt_context_mismatch",
        lambda f: setattr(
            f["receipt"],
            "resource_id",
            uuid4(),
        ),
    )

    # 9. Incorrect agent action ID.

    run_test(
        "Incorrect receipt action rejected",
        "receipt_context_mismatch",
        lambda f: setattr(
            f["receipt"],
            "agent_action_id",
            uuid4(),
        ),
    )

    # 10. Unconsumed execution token.

    run_test(
        "Unconsumed token rejected",
        "invalid_token_state",
        lambda f: update_json(
            f["action"],
            "result_data",
            "execution_token_consumed_at",
            None,
        ),
    )

    # 11. Token hash still present.

    run_test(
        "Remaining execution token hash rejected",
        "invalid_token_state",
        lambda f: update_json(
            f["action"],
            "result_data",
            "execution_token_hash",
            "a" * 64,
        ),
    )

    # 12. Receipt created before execution.

    run_test(
        "Invalid receipt timestamp rejected",
        "invalid_receipt_timestamp",
        lambda f: setattr(
            f["receipt"],
            "created_at",
            NOW - timedelta(hours=1),
        ),
    )

    # 13. Receipt created in the future.

    run_test(
        "Future receipt timestamp rejected",
        "invalid_receipt_timestamp",
        lambda f: setattr(
            f["receipt"],
            "created_at",
            NOW + timedelta(minutes=5),
        ),
    )

    # 14. Invalid receipt JSON.

    run_test(
        "Malformed receipt JSON rejected",
        "invalid_receipt_result",
        lambda f: setattr(
            f["receipt"],
            "result_data",
            "invalid-json",
        ),
    )

    # 15. Unsuccessful execution receipt.

    run_test(
        "Unsuccessful receipt result rejected",
        "invalid_receipt_result",
        lambda f: update_json(
            f["receipt"],
            "result_data",
            "success",
            False,
        ),
    )

    # 16. Incorrect order number.

    run_test(
        "Incorrect receipt order number rejected",
        "invalid_receipt_result",
        lambda f: update_json(
            f["receipt"],
            "result_data",
            "order_number",
            9999,
        ),
    )

    # 17. Invalid previous order status.

    run_test(
        "Invalid previous order status rejected",
        "invalid_receipt_result",
        lambda f: update_json(
            f["receipt"],
            "result_data",
            "previous_status",
            "delivered",
        ),
    )

    # 18. Malformed previous order status.

    run_test(
        "Malformed previous status rejected",
        "invalid_receipt_result",
        lambda f: update_json(
            f["receipt"],
            "result_data",
            "previous_status",
            ["pending"],
        ),
    )

    # 19. Current business state mismatch.

    run_test(
        "Inconsistent business state rejected",
        "receipt_business_state_mismatch",
        lambda f: setattr(
            f["order"],
            "status",
            "pending",
        ),
    )

    # 20. Customer-facing order reference.

    run_test(
        "Hash-prefixed order number accepted",
        "receipt_verified",
        lambda f: update_json(
            f["action"],
            "input_data",
            "order_number",
            "#1001",
        ),
    )

    # 21. UUID-based order reference.

    def use_uuid_reference(f):

        f["action"].input_data = json.dumps({
            "customer_id": str(
                f["order"].customer_id
            ),
            "order_id": str(
                f["order"].id
            ),
        })

    run_test(
        "UUID order reference accepted",
        "receipt_verified",
        use_uuid_reference,
    )

    # 22. Oversized numeric reference.

    run_test(
        "Oversized order reference rejected",
        "receipt_context_mismatch",
        lambda f: update_json(
            f["action"],
            "input_data",
            "order_number",
            "9" * 5000,
        ),
    )

    # 23. Incorrect approved customer.

    run_test(
        "Incorrect approved customer rejected",
        "receipt_context_mismatch",
        lambda f: update_json(
            f["action"],
            "input_data",
            "customer_id",
            str(uuid4()),
        ),
    )

    print("\nPASS: Validator preserved all model states")

    print(
        "\nALL 23 EXECUTION RECEIPT VALIDATION TESTS PASSED"
    )


if __name__ == "__main__":
    main()