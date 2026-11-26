from uuid import UUID

from pydantic import BaseModel


class KnowledgeDocumentResponse(BaseModel):
    id: UUID
    title: str
    source: str
    content: str

    model_config = {
        "from_attributes": True,
    }


class KnowledgeChunkResponse(BaseModel):
    id: UUID
    document_id: UUID
    chunk_index: int
    content: str

    model_config = {
        "from_attributes": True,
    }