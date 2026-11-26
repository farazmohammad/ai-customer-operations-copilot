import asyncio

from app.database.session import SessionLocal
from app.services.response_service import generate_rag_response
from app.services.retrieval_service import search_knowledge


async def main():
    query = input("\nCustomer: ").strip()

    async with SessionLocal() as db:

        retrieved_chunks = await search_knowledge(
            db=db,
            query=query,
            top_k=3,
        )

    print("\n" + "=" * 80)
    print("RETRIEVED KNOWLEDGE")
    print("=" * 80)

    if not retrieved_chunks:
        print("No knowledge chunks found.")

    for index, (chunk, document, distance) in enumerate(
        retrieved_chunks,
        start=1,
    ):
        print(f"\nRESULT {index}")
        print(f"Document: {document.title}")
        print(f"Source: {document.source}")
        print(f"Distance: {distance}")
        print(f"Content: {chunk.content}")

    print("\n" + "=" * 80)
    print("GENERATED RESPONSE")
    print("=" * 80)

    response = await generate_rag_response(
        customer_message=query,
        retrieved_chunks=retrieved_chunks,
    )

    print("\nAI:")
    print(response)


if __name__ == "__main__":
    asyncio.run(main())