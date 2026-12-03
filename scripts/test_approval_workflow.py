import asyncio

from scripts.admin_test_helper import (
    create_test_admin,
    admin_headers,
    cleanup_test_admins,
)
import json

from decimal import Decimal
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from sqlalchemy import delete, select

from app.api.routes import approvals

from app.database.models.customer import Customer
from app.database.models.order import Order
from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.models.execution_receipt import (
    ExecutionReceipt,
)

from app.database.session import SessionLocal, engine

from app.services.tool_executor import execute_tool


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = (
        100000000 + uuid4().int % 900000000
    )

    original_reason = "Cancellation requires approval."
    approver_comment = "Approved for integration testing."
    approver = None

    fixtures_created = False

    try:

        approver = await create_test_admin()

        # --------------------------------------------------
        # 1. Create isolated test records.
        # --------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                customer = Customer(
                    id=customer_id,
                    name="Atomic Execution Test",
                    email=f"{customer_id}@example.com",
                    phone=str(customer_id.int % 10**10).zfill(10),
                )

                db.add(customer)
                await db.flush()

                order = Order(
                    id=order_id,
                    customer_id=customer_id,
                    order_number=order_number,
                    product_name="Test Product",
                    amount=Decimal("999.00"),
                    status="pending",
                )

                db.add(order)
                await db.flush()

                action = AgentAction(
                    id=action_id,
                    conversation_id=None,
                    action_type="cancel_order",
                    risk_level="high",
                    status="pending",
                    input_data=json.dumps({
                        "customer_id": str(customer_id),
                        "order_number": order_number,
                    }),
                )

                db.add(action)
                await db.flush()

                approval = Approval(
                    id=approval_id,
                    agent_action_id=action_id,
                    status="pending",
                    reason=original_reason,
                )

                db.add(approval)

        fixtures_created = True

        print("PASS: Test records created")

        # --------------------------------------------------
        # 2. Execution without approval must fail.
        # --------------------------------------------------

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
            )

            assert result["success"] is False
            assert result["error"] == "approval_required"

        print("PASS: Execution without approval blocked")

        # --------------------------------------------------
        # 3. Pending approval must not authorize execution.
        # --------------------------------------------------

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
            )

            assert result["success"] is False
            assert result["error"] == "approval_not_granted"

        print("PASS: Pending approval execution blocked")

        # --------------------------------------------------
        # 4. Execute the real approval endpoint.
        # --------------------------------------------------

        app = FastAPI()
        app.include_router(approvals.router)

        transport = ASGITransport(app=app)

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers=admin_headers(approver),
        ) as client:

            response = await client.post(
                f"/approvals/{approval_id}/approve",
                json={

                    "reason": approver_comment,
                },
            )

            assert response.status_code == 200, response.text

            data = response.json()

            assert data["success"] is True, data
            assert data["approval"]["status"] == "approved"

            assert (
                data["agent_action"]["status"]
                == "completed"
            )

            assert data["tool_result"]["success"] is True

            print("PASS: Approval endpoint executed successfully")

            # ----------------------------------------------
            # 5. Verify actual persisted database state.
            # ----------------------------------------------

            async with SessionLocal() as db:

                order = await db.get(Order, order_id)

                action = await db.get(
                    AgentAction,
                    action_id,
                )

                approval = await db.get(
                    Approval,
                    approval_id,
                )

                assert order is not None
                assert action is not None
                assert approval is not None

                assert order.status == "cancelled"

                print("PASS: Order cancellation persisted")

                assert approval.status == "approved"
                assert approval.approved_by == approver
                assert approval.reason == original_reason
                assert approval.resolved_at is not None

                print("PASS: Approval metadata preserved")

                assert action.status == "completed"
                assert action.completed_at is not None

                audit = json.loads(action.result_data)

                assert audit["execution_status"] == "completed"
                assert audit["approval_id"] == str(approval_id)
                assert audit["approved_by"] == approver

                assert (
                    audit["approver_comment"]
                    == approver_comment
                )

                assert (
                    audit["original_approval_reason"]
                    == original_reason
                )

                assert audit.get("execution_started_at")
                assert audit["tool_result"]["success"] is True

                print("PASS: Execution audit preserved")

                # ------------------------------------------
                # 6. Verify durable token consumption.
                # ------------------------------------------

                assert audit.get(
                    "execution_token_consumed_at"
                )

                assert (
                    "execution_token_hash" not in audit
                )

                assert (
                    "execution_token" not in audit
                )

                assert (
                    "execution_token_hash"
                    not in response.text
                )

                print("PASS: Execution token consumed")

                # ------------------------------------------
                # 7. Verify execution receipt.
                # ------------------------------------------

                result = await db.execute(
                    select(ExecutionReceipt).where(
                        ExecutionReceipt.agent_action_id
                        == action_id
                    )
                )

                receipts = result.scalars().all()

                assert len(receipts) == 1

                receipt = receipts[0]

                assert receipt.approval_id == approval_id
                assert receipt.agent_action_id == action_id
                assert receipt.customer_id == customer_id
                assert receipt.resource_id == order_id
                assert receipt.action_type == "cancel_order"
                assert receipt.created_at is not None

                receipt_data = json.loads(
                    receipt.result_data
                )

                assert receipt_data["success"] is True
                assert receipt_data["order_id"] == str(order_id)

                assert (
                    receipt_data["order_number"]
                    == order_number
                )

                assert (
                    receipt_data["previous_status"]
                    == "pending"
                )

                assert receipt_data["status"] == "cancelled"

                assert receipt_data == data["tool_result"]
                assert receipt_data == audit["tool_result"]

                receipt_id = receipt.id

                print("PASS: Execution receipt verified")
                print("PASS: Receipt matches API result and audit")

            # ----------------------------------------------
            # 8. Duplicate approval must fail.
            # ----------------------------------------------

            duplicate_response = await client.post(
                f"/approvals/{approval_id}/approve",
                json={

                    "reason": "Duplicate approval attempt",
                },
            )

            assert duplicate_response.status_code == 409

            print("PASS: Duplicate approval blocked")

        # --------------------------------------------------
        # 9. Direct execution after completion must fail.
        # --------------------------------------------------

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
            )

            assert result["success"] is False
            assert result["error"] == "action_not_claimed"

        print("PASS: Completed action cannot execute again")

        # --------------------------------------------------
        # 10. Verify duplicate attempts changed nothing.
        # --------------------------------------------------

        async with SessionLocal() as db:

            result = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            receipts = result.scalars().all()

            assert len(receipts) == 1
            assert receipts[0].id == receipt_id

            order = await db.get(Order, order_id)

            action = await db.get(
                AgentAction,
                action_id,
            )

            approval = await db.get(
                Approval,
                approval_id,
            )

            assert order.status == "cancelled"
            assert action.status == "completed"
            assert approval.approved_by == approver

            assert json.loads(action.result_data) == audit

        print("PASS: Duplicate attempts did not modify records")

        print("\nALL APPROVAL WORKFLOW TESTS PASSED")

    finally:

        # --------------------------------------------------
        # 11. Delete only records created by this test.
        # --------------------------------------------------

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

            try:
                await cleanup_test_admins([approver])
                print("PASS: Temporary administrator accounts cleaned up")
            finally:
                await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())