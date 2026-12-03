import asyncio

from scripts.admin_test_helper import (
    create_test_admin,
    admin_headers,
    cleanup_test_admins,
)
import json

from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.api.routes import approvals
from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
)
from app.database.models.execution_receipt import ExecutionReceipt
from app.database.session import SessionLocal, engine
from app.services.tool_executor import execute_tool
from app.services.execution_token_service import verify_execution_token


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 1000000000 + (
        uuid4().int % 1000000000
    )

    original_reason = "Order cancellation requires approval"
    approver = None
    comment = "Approved for exception testing"

    records_created = False

    captured_token = None

    async def failing_execute_tool(*args, **kwargs):
        nonlocal captured_token
        captured_token = kwargs["execution_token"]
        raise RuntimeError(
            "Simulated tool execution exception"
        )

    try:

        approver = await create_test_admin()

        # STEP 1: Create isolated test records

        async with SessionLocal() as db:

            customer = Customer(
                id=customer_id,
                name="Exception Test Customer",
                email=f"{customer_id.hex}@example.test",
                phone=customer_id.hex[:20],
            )

            db.add(customer)
            await db.flush()

            order = Order(
                id=order_id,
                customer_id=customer_id,
                order_number=order_number,
                product_name="Exception Test Product",
                amount=Decimal("500.00"),
                status="pending",
            )

            action = AgentAction(
                id=action_id,
                conversation_id=None,
                action_type="cancel_order",
                risk_level="high",
                status="pending",
                input_data=json.dumps({
                    "customer_id": str(customer_id),
                    "order_id": str(order_id),
                }),
            )

            db.add_all([order, action])
            await db.flush()

            approval = Approval(
                id=approval_id,
                agent_action_id=action_id,
                status="pending",
                reason=original_reason,
            )

            db.add(approval)
            await db.commit()

            records_created = True

        print("PASS: Test records created")
        print("PASS: Order is pending")

        # STEP 2: Configure test application

        test_app = FastAPI()
        test_app.include_router(approvals.router)

        transport = ASGITransport(app=test_app)

        endpoint = f"/approvals/{approval_id}/approve"

        payload = {

            "reason": comment,
        }

        # STEP 3: Simulate unexpected execution exception

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers=admin_headers(approver),
        ) as client:

            with patch.object(
                approvals,
                "execute_tool",
                new=failing_execute_tool,
            ):
                response = await client.post(
                    endpoint,
                    json=payload,
                )

            assert response.status_code == 200, response.text

            data = response.json()

            assert data["success"] is False, data
            assert data["agent_action"]["status"] == "executing"
            assert data["tool_result"]["success"] is False

            print("PASS: Unexpected exception handled")
            print("PASS: API reports uncertain execution")

            print(
                "Tool failure details:",
                data["tool_result"],
            )

            # STEP 4: Verify database state

            async with SessionLocal() as db:

                order = await db.get(Order, order_id)
                approval = await db.get(Approval, approval_id)
                action = await db.get(AgentAction, action_id)

                assert order is not None
                assert approval is not None
                assert action is not None

                # Business state must remain unchanged

                assert order.status == "pending"

                print("PASS: Pending order remains unchanged")

                # Verify approval record

                assert approval.status == "approved"
                assert approval.approved_by == approver
                assert approval.reason == original_reason
                assert approval.resolved_at is not None

                print("PASS: Approval record preserved")

                # Verify unresolved action

                assert action.status == "executing"
                assert action.completed_at is None
                assert action.result_data is not None

                print("PASS: Agent action remains executing")

                # Verify audit metadata

                audit = json.loads(action.result_data)

                assert audit["execution_status"] == "claimed"
                assert audit["approval_id"] == str(approval_id)
                assert audit["approved_by"] == approver
                assert audit["approver_comment"] == comment
                assert audit["original_approval_reason"] == original_reason
                assert audit["execution_started_at"]

                print("PASS: Original claim preserved")

                # The real executor was never entered.
                assert captured_token is not None
                assert audit["execution_token_consumed_at"] is None
                assert verify_execution_token(
                    captured_token, audit["execution_token_hash"]
                )
                assert "execution_token" not in audit
                assert "tool_result" not in audit
                receipt = (await db.execute(
                    select(ExecutionReceipt).where(
                        ExecutionReceipt.agent_action_id == action_id
                    )
                )).scalar_one_or_none()
                assert receipt is None
                assert data["tool_result"]["error"] == "execution_outcome_unknown"
                assert data["tool_result"]["execution_status"] == "unknown"
                assert "Simulated tool execution exception" not in response.text
                assert captured_token not in response.text
                assert "execution_token_hash" not in response.text
                print("PASS: Unconsumed token and original claim preserved")
                print("PASS: No receipt and sanitized unknown outcome")

            # STEP 5: Prevent duplicate approval

            duplicate = await client.post(
                endpoint,
                json=payload,
            )

            assert duplicate.status_code == 409, duplicate.text

            print("PASS: Duplicate approval blocked")

        # STEP 6: Prevent direct re-execution

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_id),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
            )

            assert result["success"] is False
            assert result["error"] == "execution_token_required"

            print("PASS: Tokenless internal retry blocked")

        async with SessionLocal() as db:
            action = await db.get(AgentAction, action_id)
            order = await db.get(Order, order_id)
            assert action.status == "executing"
            assert json.loads(action.result_data) == audit
            assert order.status == "pending"

        print("PASS: Rejected attempts preserved claim and order")
        print("\nALL APPROVAL EXCEPTION TESTS PASSED")

    finally:

        try:

            if records_created:

                async with SessionLocal() as db:

                    await db.execute(
                        delete(ExecutionReceipt).where(
                            ExecutionReceipt.agent_action_id == action_id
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

                    await db.commit()

                print("CLEANUP: Temporary test records removed")

            else:

                print("CLEANUP: No confirmed test records created")

        finally:

            try:
                await cleanup_test_admins([approver])
                print("PASS: Temporary administrator accounts cleaned up")
            finally:
                await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())