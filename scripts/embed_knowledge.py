import asyncio

from app.database.session import SessionLocal
from app.services.embedding_ingestion import embed_knowledge_chunks


async def main():
    async with SessionLocal() as db:
        count = await embed_knowledge_chunks(db)

        print(
            f"Generated embeddings for {count} chunks."
        )


if __name__ == "__main__":
    asyncio.run(main())