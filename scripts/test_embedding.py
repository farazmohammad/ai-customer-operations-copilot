import asyncio

from app.services.embedding_service import create_embedding


async def main():
    text = "My product arrived damaged. Can I get a refund?"

    embedding = await create_embedding(text)

    print("Embedding generated successfully.")
    print(f"Dimensions: {len(embedding)}")
    print(f"First 5 values: {embedding[:5]}")


if __name__ == "__main__":
    asyncio.run(main())