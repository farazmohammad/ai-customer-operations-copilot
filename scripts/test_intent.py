import asyncio

from app.services.intent_service import analyze_customer_message


async def main():
    test_queries = [
        "Where is my order 4832?",
        "Cancel it.",
        "My payment failed but money was deducted.",
        "I want to speak to a human.",
        "Refund ₹50,000 immediately.",
    ]

    for query in test_queries:
        result = await analyze_customer_message(query)

        print("\n" + "=" * 80)
        print("CUSTOMER:")
        print(query)

        print("\nANALYSIS:")
        print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    asyncio.run(main())