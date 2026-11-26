from uuid import UUID

from pydantic import BaseModel, EmailStr


class CustomerCreate(BaseModel):
    name: str
    email: EmailStr
    phone: str


class CustomerResponse(BaseModel):
    id: UUID
    name: str
    email: EmailStr
    phone: str

    model_config = {
        "from_attributes": True,
    }