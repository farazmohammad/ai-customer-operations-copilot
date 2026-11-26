import asyncio

from app.services.intent_service import analyze_customer_message
from app.services.router_service import determine_route


TEST_QUERIES = [
    "What is your refund policy?",
    "Where is my order 4832?",
    "Cancel it.",
    "Refund ₹50,000 immediately.",
    "I want to speak to a human.",
    "My payment failed but money was deducted.",
]


async def main():
    for query in TEST_QUERIES:
        print("\n" + "=" * 80)
        print("CUSTOMER")
        print("=" * 80)
        print(query)

        try:
            analysis = await analyze_customer_message(query)
            route = determine_route(analysis)

            print("\nPRIMARY INTENT:")
            print(analysis.primary_intent.value)

            print("\nREQUEST TYPE:")
            print(analysis.request_type.value)

            print("\nROUTE:")
            print(route)

            print("\nENTITIES:")
            print(analysis.entities.model_dump())

            print("\nMISSING INFORMATION:")
            print(analysis.missing_information)

        except Exception as error:
            print("\nERROR:")
            print(type(error).__name__)
            print(str(error))

            print("\nSkipping this query and continuing...")


if __name__ == "__main__":
    asyncio.run(main())