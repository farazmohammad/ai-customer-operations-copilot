import asyncio
import json

from app.services.intent_service import (
    analyze_customer_message,
)


async def main():

    # ============================================================
    # TURN 1
    # ============================================================

    first_message = "Where is my order 4832?"

    first_analysis = await analyze_customer_message(
        message=first_message,
        conversation_history=[],
        customer_context=None,
    )

    print("=" * 80)
    print("TURN 1")
    print("=" * 80)

    print("\nCUSTOMER:")
    print(first_message)

    print("\nANALYSIS:")

    print(
        json.dumps(
            first_analysis.model_dump(mode="json"),
            indent=2,
        )
    )


    # ============================================================
    # CONVERSATION HISTORY
    # ============================================================

    conversation_history = [
        {
            "role": "user",
            "content": first_message,
        },
        {
            "role": "assistant",
            "content": (
                "Your order 4832 is currently confirmed."
            ),
        },
    ]


    # ============================================================
    # TURN 2
    # ============================================================

    second_message = "Cancel it."

    second_analysis = await analyze_customer_message(
        message=second_message,
        conversation_history=conversation_history,
        customer_context=None,
    )

    print("\n")
    print("=" * 80)
    print("TURN 2")
    print("=" * 80)

    print("\nCUSTOMER:")
    print(second_message)

    print("\nCONVERSATION HISTORY:")

    print(
        json.dumps(
            conversation_history,
            indent=2,
        )
    )

    print("\nANALYSIS:")

    print(
        json.dumps(
            second_analysis.model_dump(mode="json"),
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())