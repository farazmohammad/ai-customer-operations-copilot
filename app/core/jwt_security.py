from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import jwt

from jwt.exceptions import InvalidTokenError

from app.core.config import settings


JWT_ALGORITHM = "HS256"

MAX_TOKEN_LENGTH = 4096


# ---------------------------------------------------------
# Custom authentication exception
# ---------------------------------------------------------

class AccessTokenError(ValueError):
    pass


# ---------------------------------------------------------
# Generate a signed access token
# ---------------------------------------------------------

def create_access_token(user_id: UUID) -> str:

    if not isinstance(user_id, UUID):

        raise ValueError(
            "A valid user UUID is required."
        )

    now = datetime.now(timezone.utc)

    expires_at = now + timedelta(
        minutes=settings.jwt_access_token_expire_minutes
    )

    payload = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "nbf": now,
        "exp": expires_at,
        "jti": str(uuid4()),
        "token_type": "access",
    }

    return jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=JWT_ALGORITHM,
    )


# ---------------------------------------------------------
# Validate a signed access token
# ---------------------------------------------------------

def decode_access_token(token: str) -> UUID:

    if (
        not isinstance(token, str)
        or not token
        or len(token) > MAX_TOKEN_LENGTH
    ):

        raise AccessTokenError(
            "Invalid or expired access token."
        )

    try:

        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[JWT_ALGORITHM],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={
                "require": [
                    "sub",
                    "iss",
                    "aud",
                    "iat",
                    "nbf",
                    "exp",
                    "jti",
                    "token_type",
                ],
                "strict_aud": True,
            },
        )

        # Reject tokens intended for other purposes.

        if payload["token_type"] != "access":

            raise AccessTokenError(
                "Invalid or expired access token."
            )

        # Require integer NumericDate claims.

        for claim in ("iat", "nbf", "exp"):

            if type(payload[claim]) is not int:

                raise AccessTokenError(
                    "Invalid or expired access token."
                )

        # Validate timestamp consistency.

        if not (
            payload["iat"]
            <= payload["nbf"]
            < payload["exp"]
        ):

            raise AccessTokenError(
                "Invalid or expired access token."
            )

        # Reject tokens exceeding the configured lifetime.

        maximum_lifetime = (
            settings.jwt_access_token_expire_minutes * 60
        )

        if (
            payload["exp"] - payload["iat"]
            > maximum_lifetime
        ):

            raise AccessTokenError(
                "Invalid or expired access token."
            )

        # Validate the unique token identifier.

        UUID(payload["jti"])

        # Return the authenticated subject identifier.

        return UUID(payload["sub"])

    except (
        InvalidTokenError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
    ):

        raise AccessTokenError(
            "Invalid or expired access token."
        ) from None