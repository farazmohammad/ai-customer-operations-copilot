from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.knowledge_chunk import KnowledgeChunk
from app.database.models.knowledge_document import KnowledgeDocument
from app.services.chunking import split_text
from app.services.document_loader import load_text_file


async def ingest_text_document(
    db: AsyncSession,
    file_path: str,
    title: str,
) -> KnowledgeDocument:

    content = load_text_file(file_path)

    if not content.strip():
        raise ValueError(
            "Document is empty."
        )

    chunks = split_text(content)

    document = KnowledgeDocument(
        title=title,
        source=file_path,
        content=content,
    )

    db.add(document)

    await db.flush()

    for index, chunk_content in enumerate(chunks):
        chunk = KnowledgeChunk(
            document_id=document.id,
            chunk_index=index,
            content=chunk_content,
        )

        db.add(chunk)

    await db.commit()

    await db.refresh(document)

    return document