import asyncio
import json

from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.api.routes.approvals import router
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
    approver = "integration_test_admin"
    comment = "Approved for integration testing"

    try:

        # STEP 1: Create isolated test records

        async with SessionLocal() as db:

            customer = Customer(
                id=customer_id,
                name="Integration Test Customer",
                email=f"{customer_id.hex}@example.test",
                phone=customer_id.hex[:20],
            )

            db.add(customer)
            await db.flush()

            order = Order(
                id=order_id,
                customer_id=customer_id,
                order_number=order_number,
                product_name="Integration Test Product",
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

        print("PASS: Test records created")

        # STEP 2: Attempt execution without approval

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_id),
                customer_id=str(customer_id),
            )

            assert result["success"] is False
            assert result["error"] == "approval_required"

            print("PASS: Unapproved execution blocked")

            # A pending approval must also be insufficient

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_id),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
            )

            assert result["success"] is False
            assert result["error"] == "approval_not_granted"

            print("PASS: Pending approval cannot execute")

            order = await db.get(Order, order_id)

            assert order.status == "pending"

            print("PASS: Order unchanged before approval")

        # STEP 3: Call the real approval endpoint

        test_app = FastAPI()
        test_app.include_router(router)

        transport = ASGITransport(app=test_app)

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:

            endpoint = f"/approvals/{approval_id}/approve"

            payload = {
                "approved_by": approver,
                "reason": comment,
            }

            response = await client.post(
                endpoint,
                json=payload,
            )

            assert response.status_code == 200, response.text

            data = response.json()

            assert data["success"] is True, data
            assert data["agent_action"]["status"] == "completed"

            print("PASS: Approval API executed successfully")

            # STEP 4: Verify persisted database state

            async with SessionLocal() as db:

                order = await db.get(Order, order_id)
                approval = await db.get(Approval, approval_id)
                action = await db.get(AgentAction, action_id)

                assert order.status == "cancelled"

                print("PASS: Order cancelled in database")

                assert approval.status == "approved"
                assert approval.approved_by == approver
                assert approval.reason == original_reason
                assert approval.resolved_at is not None

                print("PASS: Approval record verified")

                assert action.status == "completed"
                assert action.completed_at is not None

                audit = json.loads(action.result_data)

                assert audit["execution_status"] == "completed"
                assert audit["approval_id"] == str(approval_id)
                assert audit["approved_by"] == approver
                assert audit["approver_comment"] == comment

                assert (
                    audit["original_approval_reason"]
                    == original_reason
                )

                assert audit["execution_started_at"]
                assert audit["tool_result"]["success"] is True

                print("PASS: Audit metadata preserved")

            # STEP 5: Attempt duplicate approval

            duplicate = await client.post(
                endpoint,
                json=payload,
            )

            assert duplicate.status_code == 409

            print("PASS: Duplicate approval blocked")

        # STEP 6: Attempt direct execution again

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

            print("PASS: Completed action cannot execute again")

        print("\nALL APPROVAL WORKFLOW TESTS PASSED")

    finally:

        # STEP 7: Clean up in foreign-key dependency order

        try:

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

        finally:

            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())