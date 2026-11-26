import asyncio
from uuid import UUID

from app.services.context_service import (
    build_conversation_context,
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

    context = await build_conversation_context(
        conversation_id=conversation_id,
        history_limit=8,
    )

    print("\n" + "=" * 80)
    print("CONVERSATION CONTEXT")
    print("=" * 80)

    print(
        "Conversation ID:",
        context["conversation_id"],
    )

    print(
        "Customer ID:",
        context["customer_id"],
    )

    print(
        "Channel:",
        context["channel"],
    )

    print(
        "Status:",
        context["status"],
    )

    print("\nRecent Messages:")

    for message in context["recent_messages"]:

        print(
            f"[{message['role']}] "
            f"{message['content']}"
        )


if __name__ == "__main__":
    asyncio.run(main())