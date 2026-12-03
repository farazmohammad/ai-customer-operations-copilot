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
from unittest.mock import patch

from app.api.routes import approvals

from app.database.models import (
    Customer,
    Order,
    AgentAction,
    Approval,
    ExecutionReceipt,
)

from app.database.session import SessionLocal, engine
from app.services.tool_executor import execute_tool


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 100000000 + uuid4().int % 900000000

    original_reason = "Cancellation requires approval"
    rejection_comment = "Cancellation request rejected"
    rejected_by = None

    fixtures_created = False

    try:

        rejected_by = await create_test_admin()

        # 1. Create isolated test records.

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Regression Test Customer",
                        email=f"{customer_id}@example.test",
                        phone=str(
                            customer_id.int % 10**10
                        ).zfill(10),
                    )
                )

                await db.flush()

                db.add(
                    Order(
                        id=order_id,
                        customer_id=customer_id,
                        order_number=order_number,
                        product_name="Regression Test Product",
                        amount=Decimal("599.00"),
                        status="pending",
                    )
                )

                await db.flush()

                db.add(
                    AgentAction(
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
                )

                await db.flush()

                db.add(
                    Approval(
                        id=approval_id,
                        agent_action_id=action_id,
                        status="pending",
                        reason=original_reason,
                    )
                )

        fixtures_created = True

        print("PASS: Test records created")

        # 2. Verify read-only execution without approval.

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="get_order_status",
                order_id=str(order_number),
                customer_id=str(customer_id),
            )

            assert result["success"] is True, result

        print("PASS: Read-only tool works without approval")
        print("PASS: Read-only tool works without execution token")

        # 3. Verify order ownership enforcement.

        async with SessionLocal() as db:

            result = await execute_tool(
                db=db,
                action="get_order_status",
                order_id=str(order_number),
                customer_id=str(uuid4()),
            )

            assert result["success"] is False, result

        print("PASS: Unauthorized order retrieval blocked")

        # 4. Configure approval API.

        app = FastAPI()
        app.include_router(approvals.router)

        transport = ASGITransport(app=app)

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers=admin_headers(rejected_by),
        ) as client:

            # 5. Reject the pending approval.
            # Business execution must never be invoked.

            with patch.object(
                approvals,
                "execute_tool",
            ) as mocked_executor:

                response = await client.post(
                    f"/approvals/{approval_id}/reject",
                    json={

                        "reason": rejection_comment,
                    },
                )

                mocked_executor.assert_not_called()

            assert response.status_code == 200, response.text

            data = response.json()

            assert data["status"] == "rejected"

            print("PASS: Approval rejected successfully")
            print("PASS: No business tool executed")

            # 6. Prevent approval after rejection.

            response = await client.post(
                f"/approvals/{approval_id}/approve",
                json={

                    "reason": "Attempt to approve rejected action",
                },
            )

            assert response.status_code == 409

            print("PASS: Rejected approval cannot be approved")

        # 7. Verify persisted database state.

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

            assert order.status == "pending"

            print("PASS: Order remains unchanged")

            assert approval.status == "rejected"
            assert approval.reason == original_reason
            assert approval.resolved_at is not None

            assert approval.approved_by == rejected_by

            print("PASS: Rejection metadata preserved")

            assert action.status == "rejected"
            assert action.completed_at is not None

            audit = json.loads(action.result_data)

            assert audit["execution_status"] == "rejected"

            assert audit["rejected_by"] == rejected_by

            assert (
                audit["rejection_comment"]
                == rejection_comment
            )

            assert (
                audit["original_approval_reason"]
                == original_reason
            )

            print("PASS: Rejection audit verified")

            # 8. Ensure no execution token was issued.

            assert "execution_token_hash" not in audit

            assert "execution_token_consumed_at" not in audit

            assert "execution_token" not in audit

            print("PASS: No execution token issued")

            # 9. Ensure no receipt was created.

            result = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            assert result.scalars().all() == []

            print("PASS: No execution receipt created")

        # 10. Prevent direct execution of rejected action.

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

        print("PASS: Rejected action cannot execute")

        print("\nALL EXECUTION REGRESSION TESTS PASSED")

    finally:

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

        finally:

            try:
                await cleanup_test_admins([rejected_by])
                print("PASS: Temporary administrator accounts cleaned up")
            finally:
                await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())