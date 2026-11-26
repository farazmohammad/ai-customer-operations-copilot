import asyncio

from app.database.session import SessionLocal
from app.services.knowledge_service import ingest_text_document


async def main():
    async with SessionLocal() as db:
        document = await ingest_text_document(
            db=db,
            file_path="knowledge/refund_policy.txt",
            title="Refund Policy",
        )

        print("Document ingested successfully.")
        print(f"Document ID: {document.id}")
        print(f"Title: {document.title}")


if __name__ == "__main__":
    asyncio.run(main())