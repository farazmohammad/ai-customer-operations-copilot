import asyncio

from app.core.security import ActionDecision
from app.database.session import SessionLocal
from app.services.safety_service import evaluate_action
from app.services.tool_executor import execute_tool


async def main():
    action = "get_order_status"

    order_id = input("Enter an existing order UUID: ").strip()

    # Step 1: Check whether the action is safe
    safety = evaluate_action(action)

    print("\nSafety Decision:")
    print(f"Decision: {safety.decision.value}")
    print(f"Risk: {safety.risk_level.value}")
    print(f"Reason: {safety.reason}")

    # Step 2: Stop if the safety layer does not allow execution
    if safety.decision != ActionDecision.ALLOW:
        print("\nTool execution blocked.")
        return

    # Step 3: Execute the approved tool
    async with SessionLocal() as db:
        result = await execute_tool(
            db=db,
            action=action,
            order_id=order_id,
        )

    print("\nTool Result:")
    print(result)


if __name__ == "__main__":
    asyncio.run(main())