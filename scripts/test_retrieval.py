import asyncio

from app.database.session import SessionLocal
from app.services.retrieval_service import search_knowledge


async def main():
    query = "My product arrived damaged. Can I get a refund?"

    async with SessionLocal() as db:
        results = await search_knowledge(
            db=db,
            query=query,
            top_k=3,
        )

    print("\n" + "=" * 80)
    print("CUSTOMER QUERY")
    print("=" * 80)
    print(query)

    print("\n" + "=" * 80)
    print("RETRIEVED KNOWLEDGE")
    print("=" * 80)

    if not results:
        print("No relevant knowledge found.")
        return

    for rank, (chunk, distance) in enumerate(results, start=1):
        print(f"\nResult #{rank}")
        print(f"Chunk Index : {chunk.chunk_index}")
        print(f"Distance    : {distance:.4f}")
        print(f"Content     : {chunk.content}")
        print("-" * 80)


if __name__ == "__main__":
    asyncio.run(main())