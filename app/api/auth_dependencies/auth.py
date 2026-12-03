from typing import Annotated

from fastapi import (
    Depends,
    HTTPException,
    status,
)

from fastapi.security import (
    HTTPBearer,
    HTTPAuthorizationCredentials,
)

from app.core.jwt_security import (
    AccessTokenError,
    decode_access_token,
)

from app.database.models import User
from app.database.session import SessionLocal

from app.services.auth_service import (
    get_user_by_id,
    has_valid_account_context,
)


# ---------------------------------------------------------
# Bearer authentication scheme
# ---------------------------------------------------------

bearer_scheme = HTTPBearer(
    scheme_name="BearerAuth",
    description="Enter your JWT access token.",
    auto_error=False,
)


# ---------------------------------------------------------
# Standard authentication error
# ---------------------------------------------------------

def authentication_error() -> HTTPException:

    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication credentials.",
        headers={
            "WWW-Authenticate": "Bearer",
            "Cache-Control": "no-store",
        },
    )


# ---------------------------------------------------------
# Retrieve the authenticated user
# ---------------------------------------------------------

async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> User:

    # 1. Verify credentials are present.

    if credentials is None:
        raise authentication_error()

    # 2. Verify authentication scheme.

    if credentials.scheme.lower() != "bearer":
        raise authentication_error()

    # 3. Validate the JWT.

    try:

        user_id = decode_access_token(
            credentials.credentials
        )

    except AccessTokenError:

        raise authentication_error() from None

    # 4. Retrieve the current account.

    async with SessionLocal() as db:

        user = await get_user_by_id(
            db,
            user_id,
        )

        # 5. Reject nonexistent accounts.

        if user is None:
            raise authentication_error()

        # 6. Reject inactive accounts.

        if user.is_active is not True:
            raise authentication_error()

        # 7. Validate account context.

        if not has_valid_account_context(user):
            raise authentication_error()

        # 8. Detach the user from the session.

        db.expunge(user)

        return user


# ---------------------------------------------------------
# Reusable authenticated-user dependency
# ---------------------------------------------------------

CurrentUser = Annotated[
    User,
    Depends(get_current_user),
]
