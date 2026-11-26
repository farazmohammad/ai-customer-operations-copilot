import asyncio
from uuid import UUID

from app.services.copilot_service import (
    handle_customer_message,
)


async def main():

    print("=" * 80)
    print("AI CUSTOMER OPERATIONS COPILOT")
    print("PERSISTENT CONVERSATION TEST")
    print("=" * 80)

    customer_id_text = input(
        "\nEnter an existing customer UUID: "
    ).strip()

    try:
        customer_id = UUID(
            customer_id_text
        )
    except ValueError:
        print("Invalid customer UUID.")
        return

    conversation_id = None

    while True:

        message = input(
            "\nCustomer: "
        ).strip()

        if message.lower() in {
            "exit",
            "quit",
        }:
            print("\nConversation ended.")
            break

        try:

            result = await handle_customer_message(
                message=message,
                conversation_id=conversation_id,
                customer_id=(
                    customer_id
                    if conversation_id is None
                    else None
                ),
            )

            conversation_id = UUID(
                result["conversation_id"]
            )

            print("\n" + "=" * 80)
            print("COPILOT")
            print("=" * 80)

            print(
                "Conversation ID:",
                result.get(
                    "conversation_id"
                ),
            )

            print(
                "Intent:",
                (
                    result["analysis"]
                    .primary_intent.value
                    if result.get("analysis")
                    else "N/A"
                ),
            )

            print(
                "Route:",
                result.get("route"),
            )

            print(
                "Action:",
                result.get("action"),
            )

            print(
                "Response:",
                result.get("response"),
            )

            print("\nPersisted History:")

            for item in result.get(
                "conversation_history",
                [],
            ):

                print(
                    f"{item['role']}: "
                    f"{item['content']}"
                )

        except Exception as error:

            print("\nERROR:")
            print(
                type(error).__name__
            )
            print(str(error))


if __name__ == "__main__":
    asyncio.run(main())