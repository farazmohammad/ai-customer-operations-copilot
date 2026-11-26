import asyncio

from app.core.security import ActionDecision
from app.database.session import SessionLocal
from app.services.intent_service import analyze_customer_message
from app.services.router_service import (
    determine_action,
    determine_route,
)
from app.services.safety_service import evaluate_action
from app.services.tool_executor import execute_tool


async def main():
    message = input("\nCustomer: ").strip()

    print("\n" + "=" * 80)
    print("STEP 1 — INTENT ANALYSIS")
    print("=" * 80)

    analysis = await analyze_customer_message(message)

    print("Primary Intent:", analysis.primary_intent.value)
    print("Request Type:", analysis.request_type.value)
    print("Entities:", analysis.entities.model_dump())

    print("\n" + "=" * 80)
    print("STEP 2 — ROUTING")
    print("=" * 80)

    route = determine_route(analysis)

    print("Route:", route)

    if route != "action":
        print("\nThis request does not currently use an action tool.")
        return

    print("\n" + "=" * 80)
    print("STEP 3 — ACTION SELECTION")
    print("=" * 80)

    action = determine_action(analysis)

    print("Action:", action)

    if action is None:
        print("\nNo supported action is available.")
        return

    print("\n" + "=" * 80)
    print("STEP 4 — SAFETY CHECK")
    print("=" * 80)

    safety = evaluate_action(action)

    print("Decision:", safety.decision.value)
    print("Risk:", safety.risk_level.value)
    print("Reason:", safety.reason)

    if safety.decision != ActionDecision.ALLOW:
        print("\nTool execution blocked.")
        return

    print("\n" + "=" * 80)
    print("STEP 5 — TOOL EXECUTION")
    print("=" * 80)

    order_id = analysis.entities.order_id

    if not order_id:
        print("Order ID is required.")
        return

    async with SessionLocal() as db:
        result = await execute_tool(
            db=db,
            action=action,
            order_id=order_id,
        )

    print("Tool Result:")
    print(result)

    print("\n" + "=" * 80)
    print("FLOW COMPLETE")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())