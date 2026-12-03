from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
)


class LoginRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
    )

    email: EmailStr

    password: SecretStr = Field(
        min_length=1,
        max_length=128,
    )


class AuthenticatedUserResponse(BaseModel):

    id: UUID

    email: EmailStr

    role: Literal[
        "customer",
        "support",
        "admin",
    ]

    customer_id: UUID | None


class LoginResponse(BaseModel):

    access_token: str

    token_type: Literal["bearer"] = "bearer"

    expires_in: int = Field(gt=0)

    user: AuthenticatedUserResponse