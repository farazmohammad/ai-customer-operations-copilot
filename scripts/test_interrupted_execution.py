import asyncio

from scripts.admin_test_helper import (
    create_test_admin,
    admin_headers,
    cleanup_test_admins,
)
import json

from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from sqlalchemy import delete, select

from app.api.routes import approvals

from app.database.models.customer import Customer
from app.database.models.order import Order
from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.models.execution_receipt import ExecutionReceipt

from app.database.session import SessionLocal, engine

from app.services.tool_executor import execute_tool


async def main():

    customer_id = uuid4()
    order_id = uuid4()
    action_id = uuid4()
    approval_id = uuid4()

    order_number = 100000000 + uuid4().int % 900000000

    approver = None

    original_reason = "Cancellation requires approval."
    approver_comment = "Audit finalization interruption test"

    fixtures_created = False
    interruption_count = 0

    simulated_error = "Simulated audit finalization interruption"

    async def interrupted_finalization(
        approval_id,
        action_id,
        action_type,
        tool_result,
    ):

        nonlocal interruption_count

        assert action_type == "cancel_order"

        assert tool_result["success"] is True
        assert tool_result["order_id"] == str(order_id)
        assert tool_result["status"] == "cancelled"

        interruption_count += 1

        print("PASS: Executor returned successful result")

        # Verify that the business operation and receipt
        # are already committed using a separate session.

        async with SessionLocal() as db:

            order = await db.get(Order, order_id)

            assert order is not None
            assert order.status == "cancelled"

            result = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            receipt = result.scalar_one()

            assert receipt.approval_id == approval_id

            assert json.loads(
                receipt.result_data
            ) == tool_result

        print("PASS: Committed business evidence verified")

        # Interrupt before the audit update begins.

        raise RuntimeError(simulated_error)

    async def read_state():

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

            result = await db.execute(
                select(ExecutionReceipt).where(
                    ExecutionReceipt.agent_action_id
                    == action_id
                )
            )

            receipts = result.scalars().all()

            return {
                "order_status": order.status,
                "action_status": action.status,
                "completed_at": action.completed_at,
                "approval_status": approval.status,
                "approved_by": approval.approved_by,
                "approval_reason": approval.reason,
                "claim": json.loads(action.result_data),
                "receipts": [
                    {
                        "id": str(receipt.id),
                        "agent_action_id": str(
                            receipt.agent_action_id
                        ),
                        "approval_id": str(
                            receipt.approval_id
                        ),
                        "customer_id": str(
                            receipt.customer_id
                        ),
                        "resource_id": str(
                            receipt.resource_id
                        ),
                        "action_type": receipt.action_type,
                        "result": json.loads(
                            receipt.result_data
                        ),
                    }
                    for receipt in receipts
                ],
            }

    try:

        approver = await create_test_admin()

        # --------------------------------------------------
        # 1. Create isolated test records.
        # --------------------------------------------------

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Audit Interruption Test",
                        email=f"{customer_id}@example.com",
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
                        product_name="Interruption Test Product",
                        amount=Decimal("999.00"),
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

        # --------------------------------------------------
        # 2. Initialize the approval API.
        # --------------------------------------------------

        app = FastAPI()

        app.include_router(approvals.router)

        transport = ASGITransport(app=app)

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers=admin_headers(approver),
        ) as client:

            # ----------------------------------------------
            # 3. Interrupt audit finalization.
            # ----------------------------------------------

            with patch.object(
                approvals,
                "_finalize_execution",
                new=interrupted_finalization,
            ):

                response = await client.post(
                    f"/approvals/{approval_id}/approve",
                    json={

                        "reason": approver_comment,
                    },
                )

            assert interruption_count == 1

            print("PASS: Audit finalization interrupted")

            # ----------------------------------------------
            # 4. Verify the API response.
            # ----------------------------------------------

            assert response.status_code == 200, response.text

            data = response.json()

            assert data["success"] is False

            assert data["approval"]["status"] == "approved"

            assert (
                data["agent_action"]["status"]
                == "unknown"
            ), data

            assert (
                data["tool_result"]["success"]
                is False
            )

            assert (
                data["tool_result"]["error"]
                == "execution_outcome_unknown"
            )

            assert (
                data["tool_result"]["execution_status"]
                == "unknown"
            )

            print("PASS: API reports uncertain audit outcome")

            # ----------------------------------------------
            # 5. Verify error sanitization.
            # ----------------------------------------------

            assert simulated_error not in response.text

            assert (
                "execution_token_hash"
                not in response.text
            )

            print("PASS: Internal exception details sanitized")

            # ----------------------------------------------
            # 6. Verify persisted business state.
            # ----------------------------------------------

            final_state = await read_state()

            assert final_state["order_status"] == "cancelled"

            print("PASS: Order cancellation survived interruption")

            assert final_state["approval_status"] == "approved"

            assert final_state["approved_by"] == approver

            assert (
                final_state["approval_reason"]
                == original_reason
            )

            assert final_state["action_status"] == "executing"

            assert final_state["completed_at"] is None

            print("PASS: Persisted action remains executing")

            # ----------------------------------------------
            # 7. Verify execution claim integrity.
            # ----------------------------------------------

            claim = final_state["claim"]

            assert claim["execution_status"] == "claimed"

            assert claim["approval_id"] == str(approval_id)

            assert claim["approved_by"] == approver

            assert (
                claim["approver_comment"]
                == approver_comment
            )

            assert (
                claim["original_approval_reason"]
                == original_reason
            )

            assert claim.get("execution_started_at")

            assert claim.get(
                "execution_token_consumed_at"
            )

            assert "execution_token_hash" not in claim

            assert "execution_token" not in claim

            print("PASS: Original execution claim preserved")
            print("PASS: Execution token remains consumed")

            # ----------------------------------------------
            # 8. Verify committed execution receipt.
            # ----------------------------------------------

            assert len(final_state["receipts"]) == 1

            receipt = final_state["receipts"][0]

            assert receipt["agent_action_id"] == str(action_id)

            assert receipt["approval_id"] == str(approval_id)

            assert receipt["customer_id"] == str(customer_id)

            assert receipt["resource_id"] == str(order_id)

            assert receipt["action_type"] == "cancel_order"

            receipt_result = receipt["result"]

            assert receipt_result["success"] is True

            assert receipt_result["order_id"] == str(order_id)

            assert (
                receipt_result["order_number"]
                == order_number
            )

            assert (
                receipt_result["previous_status"]
                == "pending"
            )

            assert receipt_result["status"] == "cancelled"

            print("PASS: Execution receipt survived interruption")

            # ----------------------------------------------
            # 9. Duplicate approval must be blocked.
            # ----------------------------------------------

            duplicate = await client.post(
                f"/approvals/{approval_id}/approve",
                json={

                    "reason": "Duplicate approval attempt",
                },
            )

            assert duplicate.status_code == 409

            print("PASS: Duplicate approval blocked")

        # --------------------------------------------------
        # 10. Attempt unauthorized internal retry.
        # --------------------------------------------------

        async with SessionLocal() as db:

            retry_result = await execute_tool(
                db=db,
                action="cancel_order",
                order_id=str(order_number),
                customer_id=str(customer_id),
                approval_id=str(approval_id),
            )

            assert retry_result["success"] is False

            assert (
                retry_result["error"]
                == "execution_token_consumed"
            ), retry_result

        print("PASS: Internal execution retry blocked")

        # --------------------------------------------------
        # 11. Verify rejected attempts changed nothing.
        # --------------------------------------------------

        assert await read_state() == final_state

        print("PASS: Database state remains unchanged")

        print(
            "\nALL INTERRUPTED EXECUTION TESTS PASSED"
        )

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