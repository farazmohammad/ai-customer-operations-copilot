import asyncio

from app.services.copilot_service import handle_customer_message


async def main():

    conversation_history = []

    print("=" * 80)
    print("AI CUSTOMER OPERATIONS COPILOT")
    print("MULTI-TURN CONVERSATION TEST")
    print("=" * 80)

    while True:

        message = input("\nCustomer: ").strip()

        if message.lower() in {
            "exit",
            "quit",
        }:
            print("\nConversation ended.")
            break

        try:

            result = await handle_customer_message(
                message=message,
                conversation_history=conversation_history,
            )

            conversation_history = result.get(
                "conversation_history",
                conversation_history,
            )

            print("\n" + "=" * 80)
            print("COPILOT")
            print("=" * 80)

            print("Intent:", end=" ")

            analysis = result.get("analysis")

            if analysis:
                print(
                    analysis.primary_intent.value
                )
            else:
                print("N/A")

            print("Route:", result.get("route"))
            print("Action:", result.get("action"))
            print("Response:", result.get("response"))

            print("\nConversation state:")

            for item in conversation_history:

                print(
                    f"{item['role']}: "
                    f"{item['content']}"
                )

        except Exception as error:

            print("\nERROR:")
            print(type(error).__name__)
            print(str(error))


if __name__ == "__main__":
    asyncio.run(main())