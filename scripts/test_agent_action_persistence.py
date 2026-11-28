import asyncio
import json

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete

from app.database.models.agent_action import AgentAction
from app.database.session import SessionLocal, engine

from app.services.agent_action_service import (
    complete_agent_action,
    fail_agent_action,
    get_agent_action,
)


async def test_persistence(expected_status, service_function):

    action_id = uuid4()

    approval_metadata = {
        "execution_status": "claimed",
        "execution_started_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "approval_id": str(uuid4()),
        "approved_by": "integration_test_admin",
        "approver_comment": "Approved for testing",
        "original_approval_reason": "Test approval",
    }

    try:

        # 1. Create an isolated test action
        async with SessionLocal() as db:

            action = AgentAction(
                id=action_id,
                conversation_id=None,
                action_type="integration_test",
                risk_level="high",
                status="executing",
                input_data=json.dumps({"test": True}),
                result_data=json.dumps(approval_metadata),
            )

            db.add(action)
            await db.commit()

        print(f"\nTesting {expected_status} action...")

        # 2. Simulate a tool execution result
        execution_result = {
            "success": expected_status == "completed",
            "message": f"Simulated {expected_status} execution",
            "approval_id": "invalid_override",
            "approved_by": "invalid_override",
            "execution_started_at": "invalid_override",
            "approver_comment": "invalid_override",
            "original_approval_reason": "invalid_override",
            "execution_status": "invalid_override",
        }

        # 3. Execute the actual service function
        await service_function(
            action_id=action_id,
            result_data=execution_result,
        )

        # 4. Retrieve using a fresh database session
        saved_action = await get_agent_action(action_id)

        assert saved_action is not None, "Action not found"

        saved_data = json.loads(saved_action.result_data)

        # 5. Verify action status
        assert saved_action.status == expected_status
        print("PASS: Action status")

        # 6. Verify completion timestamp
        assert saved_action.completed_at is not None
        print("PASS: Completion timestamp")

        # 7. Verify protected approval metadata
        for key, value in approval_metadata.items():

            if key == "execution_status":
                continue

            assert saved_data.get(key) == value, (
                f"Metadata lost or overwritten: {key}"
            )

        print("PASS: Approval metadata preserved")
        print("PASS: Protected fields cannot be overwritten")

        # 8. Verify execution result
        assert saved_data["execution_status"] == expected_status

        assert saved_data["success"] == (
            expected_status == "completed"
        )

        assert saved_data["message"] == execution_result["message"]

        print("PASS: Execution result persisted")

    finally:

        # 9. Delete only this temporary test record
        async with SessionLocal() as db:

            await db.execute(
                delete(AgentAction).where(
                    AgentAction.id == action_id
                )
            )

            await db.commit()

        print("CLEANUP: Temporary test record removed")


async def main():

    try:

        print("Starting audit metadata persistence tests")

        await test_persistence(
            expected_status="completed",
            service_function=complete_agent_action,
        )

        await test_persistence(
            expected_status="failed",
            service_function=fail_agent_action,
        )

        print("\nALL PERSISTENCE TESTS PASSED")

    finally:

        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())