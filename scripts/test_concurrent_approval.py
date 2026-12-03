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


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 1000000000 + (
        uuid4().int % 1000000000
    )

    original_reason = "Concurrent approval test"

    records_created = False
    admin_a = None
    admin_b = None
    execution_count = 0

    original_execute_tool = approvals.execute_tool

    async def tracked_execute_tool(*args, **kwargs):

        nonlocal execution_count

        execution_count += 1

        # Increase the opportunity for overlapping requests
        await asyncio.sleep(0.5)

        return await original_execute_tool(*args, **kwargs)

    try:

        admin_a = await create_test_admin()
        admin_b = await create_test_admin()
        assert admin_a != admin_b

        # STEP 1: Create isolated test records

        async with SessionLocal() as db:

            customer = Customer(
                id=customer_id,
                name="Concurrency Test Customer",
                email=f"{customer_id.hex}@example.test",
                phone=customer_id.hex[:20],
            )

            db.add(customer)
            await db.flush()

            order = Order(
                id=order_id,
                customer_id=customer_id,
                order_number=order_number,
                product_name="Concurrency Test Product",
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

        # STEP 2: Configure the test application

        test_app = FastAPI()
        test_app.include_router(approvals.router)

        transport = ASGITransport(app=test_app)

        endpoint = f"/approvals/{approval_id}/approve"

        payload_a = {

            "reason": "Approved by administrator A",
        }

        payload_b = {

            "reason": "Approved by administrator B",
        }

        # STEP 3: Send concurrent approval requests

        with patch.object(
            approvals,
            "execute_tool",
            new=tracked_execute_tool,
        ):

            async with AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:

                response_a, response_b = await asyncio.gather(
                    client.post(
                        endpoint,
                        json=payload_a,
                        headers=admin_headers(admin_a),
                    ),
                    client.post(
                        endpoint,
                        json=payload_b,
                        headers=admin_headers(admin_b),
                    ),
                )

        print("Administrator A:", response_a.status_code)
        print("Administrator B:", response_b.status_code)

        # STEP 4: Verify exactly one successful request

        status_codes = sorted([
            response_a.status_code,
            response_b.status_code,
        ])

        assert status_codes == [200, 409], (
            f"Unexpected responses: {status_codes}"
        )

        print("PASS: Exactly one approval accepted")
        print("PASS: Conflicting approval rejected")

        # STEP 5: Identify the winning administrator

        if response_a.status_code == 200:
            winner = payload_a
            winning_admin = admin_a
            successful_response = response_a
        else:
            winner = payload_b
            winning_admin = admin_b
            successful_response = response_b

        assert successful_response.json()["success"] is True

        print("Winning administrator:", winning_admin)

        # STEP 6: Verify tool execution count

        assert execution_count == 1, (
            f"Tool invoked {execution_count} times"
        )

        print("PASS: Tool invoked exactly once")

        # STEP 7: Verify persisted database state

        async with SessionLocal() as db:

            order = await db.get(Order, order_id)
            approval = await db.get(Approval, approval_id)
            action = await db.get(AgentAction, action_id)

            assert order is not None
            assert approval is not None
            assert action is not None

            assert order.status == "cancelled"

            print("PASS: Order cancelled successfully")

            assert approval.status == "approved"
            assert approval.approved_by == winning_admin
            assert approval.reason == original_reason
            assert approval.resolved_at is not None

            print("PASS: Winning approval preserved")

            assert action.status == "completed"
            assert action.completed_at is not None

            audit = json.loads(action.result_data)

            assert audit["execution_status"] == "completed"
            assert audit["approval_id"] == str(approval_id)
            assert audit["approved_by"] == winning_admin
            assert audit["approver_comment"] == winner["reason"]
            assert audit["original_approval_reason"] == original_reason
            assert audit["execution_started_at"]
            assert audit["tool_result"]["success"] is True

            assert audit.get("execution_token_consumed_at")
            assert "execution_token_hash" not in audit
            assert "execution_token" not in audit
            receipt = (await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id == action_id
                )
            )).scalar_one()
            assert receipt.approval_id == approval_id
            assert receipt.customer_id == customer_id
            assert receipt.resource_id == order_id
            assert receipt.action_type == "cancel_order"
            assert json.loads(receipt.result_data) == audit["tool_result"]
            assert audit["tool_result"] == successful_response.json()["tool_result"]
            print("PASS: Exactly one matching receipt and consumed token")

            print("PASS: Audit metadata preserved")

        print("\nALL CONCURRENT APPROVAL TESTS PASSED")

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

        finally:

            try:
                await cleanup_test_admins([admin_a, admin_b])
                print("PASS: Temporary administrator accounts cleaned up")
            finally:
                await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
