from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.knowledge_chunk import KnowledgeChunk
from app.database.models.knowledge_document import KnowledgeDocument
from app.services.embedding_service import create_embedding


async def search_knowledge(
    db: AsyncSession,
    query: str,
    top_k: int = 3,
):
    """
    Retrieve the most relevant knowledge chunks for a customer query.

    Returns:
        A list of tuples:
        (KnowledgeChunk, KnowledgeDocument, distance)
    """

    if not query.strip():
        return []

    query_embedding = await create_embedding(query)

    distance = KnowledgeChunk.embedding.cosine_distance(
        query_embedding
    ).label("distance")

    result = await db.execute(
        select(
            KnowledgeChunk,
            KnowledgeDocument,
            distance,
        )
        .join(
            KnowledgeDocument,
            KnowledgeChunk.document_id == KnowledgeDocument.id,
        )
        .where(
            KnowledgeChunk.embedding.is_not(None)
        )
        .order_by(distance)
        .limit(top_k)
    )

    return result.all()