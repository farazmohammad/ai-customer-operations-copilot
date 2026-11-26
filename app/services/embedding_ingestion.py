from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.knowledge_chunk import KnowledgeChunk
from app.services.embedding_service import create_embedding


async def embed_knowledge_chunks(
    db: AsyncSession,
) -> int:

    result = await db.execute(
        select(KnowledgeChunk)
        .where(KnowledgeChunk.embedding.is_(None))
        .order_by(KnowledgeChunk.chunk_index.asc())
    )

    chunks = list(result.scalars().all())

    if not chunks:
        return 0

    for chunk in chunks:
        chunk.embedding = await create_embedding(
            chunk.content
        )

    await db.commit()

    return len(chunks)