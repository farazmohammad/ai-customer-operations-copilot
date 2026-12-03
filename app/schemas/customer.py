from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)


class CustomerCreate(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    name: str = Field(
        min_length=1,
        max_length=100,
    )

    email: EmailStr = Field(
        max_length=255,
    )

    phone: str = Field(
        min_length=7,
        max_length=16,
        pattern=r"^\+?[0-9]{7,15}$",
    )

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):

        return value.lower()


class CustomerResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True,
    )

    id: UUID

    name: str

    email: EmailStr

    phone: str
