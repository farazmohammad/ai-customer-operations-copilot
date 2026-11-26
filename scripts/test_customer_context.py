import asyncio
from uuid import UUID

from app.services.context_service import (
    build_customer_context,
)


async def main():

    conversation_id_text = input(
        "Enter conversation UUID: "
    ).strip()

    try:
        conversation_id = UUID(
            conversation_id_text
        )
    except ValueError:
        print("Invalid conversation UUID.")
        return

    context = await build_customer_context(
        conversation_id=conversation_id,
    )

    print("\n" + "=" * 80)
    print("CUSTOMER CONTEXT")
    print("=" * 80)

    print("\nCUSTOMER:")
    print(context["customer"])

    print("\nCONVERSATION:")
    print(context["conversation"])

    print("\nRECENT MESSAGES:")
    for item in context["recent_messages"]:
        print(
            f"{item['role']}: "
            f"{item['content']}"
        )

    print("\nRECENT ORDERS:")
    for order in context["recent_orders"]:
        print(order)

    print("\nRECENT TICKETS:")
    for ticket in context["recent_tickets"]:
        print(ticket)

    print("\nRECENT AGENT ACTIONS:")
    for action in context["recent_agent_actions"]:
        print(action)


if __name__ == "__main__":
    asyncio.run(main())