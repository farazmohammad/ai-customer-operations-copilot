import asyncio
import json

from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.api.routes import approvals
from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
)
from app.database.session import SessionLocal, engine
from app.services.tool_executor import execute_tool


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 1000000000 + (
        uuid4().int % 1000000000
    )

    original_reason = "Order cancellation requires approval"
    approver = "exception_test_admin"
    comment = "Approved for exception testing"

    records_created = False

    async def failing_execute_tool(*args, **kwargs):
        raise RuntimeError(
            "Simulated tool execution exception"
        )

    try:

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
            "approved_by": approver,
            "reason": comment,
        }

        # STEP 3: Simulate unexpected execution exception

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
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
            assert data["agent_action"]["status"] == "failed"
            assert data["tool_result"]["success"] is False

            print("PASS: Unexpected exception handled")
            print("PASS: API reports failed execution")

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

                # Verify failed action

                assert action.status == "failed"
                assert action.completed_at is not None
                assert action.result_data is not None

                print("PASS: Agent action marked as failed")

                # Verify audit metadata

                audit = json.loads(action.result_data)

                assert audit["execution_status"] == "failed"
                assert audit["approval_id"] == str(approval_id)
                assert audit["approved_by"] == approver
                assert audit["approver_comment"] == comment
                assert audit["original_approval_reason"] == original_reason
                assert audit["execution_started_at"]

                print("PASS: Failure audit metadata preserved")

                # Verify sanitized exception details

                assert audit["tool_result"]["success"] is False

                assert audit["tool_result"]["error"] == "execution_error"

                assert audit["tool_result"]["message"] == (
                  "The approved operation could not be completed."
                )

             # Verify internal exception details are not exposed

                assert (
                "Simulated tool execution exception"
                not in json.dumps(audit)
                )

                assert (
                "Simulated tool execution exception"
                 not in response.text
                )

                print("PASS: Sanitized exception details recorded")
                print("PASS: Internal exception details not exposed")

                print(
                    "Stored failure audit:",
                    json.dumps(audit, indent=2),
                )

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
            assert result["error"] == "action_not_claimed"

            print("PASS: Failed action cannot execute again")

        print("\nALL APPROVAL EXCEPTION TESTS PASSED")

    finally:

        try:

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

                print("CLEANUP: Temporary test records removed")

            else:

                print("CLEANUP: No confirmed test records created")

        finally:

            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())