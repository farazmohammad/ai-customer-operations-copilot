import asyncio

from app.database.session import SessionLocal
from app.services.copilot_service import handle_customer_message


async def main():

    print("=" * 80)
    print("AI CUSTOMER OPERATIONS COPILOT")
    print("=" * 80)

    while True:

        message = input("\nCustomer: ").strip()

        if message.lower() in {
            "exit",
            "quit",
        }:
            print("\nStopping Copilot.")
            break

        async with SessionLocal() as db:

            try:

                result = await handle_customer_message(
                    db=db,
                    message=message,
                )

            except Exception as error:

                print("\nERROR:")
                print(type(error).__name__)
                print(str(error))
                continue

        print("\n" + "=" * 80)
        print("COPILOT")
        print("=" * 80)

        print("Route:", result.get("route"))
        print("Intent:", result.get("intent"))
        print("Response:", result.get("response"))

        if "action" in result:
            print("Action:", result["action"])

        if "tool_result" in result:
            print("Tool Result:", result["tool_result"])

        if "retrieved_chunks" in result:
            print(
                "Retrieved Chunks:",
                result["retrieved_chunks"],
            )


if __name__ == "__main__":
    asyncio.run(main())