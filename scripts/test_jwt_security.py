from datetime import datetime, timezone
from uuid import uuid4

import jwt

from app.core.config import settings

from app.core.jwt_security import (
    JWT_ALGORITHM,
    MAX_TOKEN_LENGTH,
    AccessTokenError,
    create_access_token,
    decode_access_token,
)


USER_ID = uuid4()


# ---------------------------------------------------------
# Create a synthetic token payload
# ---------------------------------------------------------

def make_payload():

    now = int(
        datetime.now(timezone.utc).timestamp()
    )

    return {
        "sub": str(USER_ID),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "nbf": now,
        "exp": now + (
            settings.jwt_access_token_expire_minutes * 60
        ),
        "jti": str(uuid4()),
        "token_type": "access",
    }


# ---------------------------------------------------------
# Sign a synthetic token
# ---------------------------------------------------------

def sign_token(payload, secret=None, algorithm="HS256"):

    if secret is None:

        secret = (
            settings.jwt_secret_key.get_secret_value()
        )

    return jwt.encode(
        payload,
        secret,
        algorithm=algorithm,
    )


# ---------------------------------------------------------
# Assert that an invalid token is rejected
# ---------------------------------------------------------

def expect_invalid_token(token):

    try:

        decode_access_token(token)

    except AccessTokenError as exc:

        assert str(exc) == (
            "Invalid or expired access token."
        )

        return

    raise AssertionError(
        "Invalid access token was accepted."
    )


# ---------------------------------------------------------
# Execute JWT tests
# ---------------------------------------------------------

def main():

    # TEST 1: Valid token.

    token = create_access_token(USER_ID)

    assert isinstance(token, str)

    assert decode_access_token(token) == USER_ID

    print("PASS: Valid access token")


    # TEST 2: JWT structure.

    assert len(token.split(".")) == 3

    header = jwt.get_unverified_header(token)

    assert header["alg"] == JWT_ALGORITHM

    print("PASS: JWT structure and algorithm")


    # TEST 3: Verify token lifetime.

    payload = jwt.decode(
        token,
        settings.jwt_secret_key.get_secret_value(),
        algorithms=[JWT_ALGORITHM],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
    )

    assert (
        payload["exp"] - payload["iat"]
        == settings.jwt_access_token_expire_minutes * 60
    )

    print("PASS: Token lifetime verified")


    # TEST 4: Unique token IDs.

    another_token = create_access_token(USER_ID)

    assert token != another_token

    assert decode_access_token(another_token) == USER_ID

    print("PASS: Unique access tokens")


    # TEST 5: Expired token.

    payload = make_payload()

    payload["iat"] -= 3600
    payload["nbf"] -= 3600
    payload["exp"] = payload["iat"] + 30

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Expired token rejected")


    # TEST 6: Invalid signature.

    expect_invalid_token(
        sign_token(
            make_payload(),
            secret="incorrect-signing-key-" * 4,
        )
    )

    print("PASS: Invalid signature rejected")


    # TEST 7: Incorrect issuer.

    payload = make_payload()

    payload["iss"] = "incorrect-issuer"

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Incorrect issuer rejected")


    # TEST 8: Incorrect audience.

    payload = make_payload()

    payload["aud"] = "incorrect-audience"

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Incorrect audience rejected")


    # TEST 9: Incorrect token type.

    payload = make_payload()

    payload["token_type"] = "refresh"

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Incorrect token type rejected")


    # TEST 10: Missing required claims.

    for claim in (
        "sub",
        "iss",
        "aud",
        "iat",
        "nbf",
        "exp",
        "jti",
        "token_type",
    ):

        payload = make_payload()

        del payload[claim]

        expect_invalid_token(
            sign_token(payload)
        )

    print("PASS: Missing required claims rejected")


    # TEST 11: Invalid user UUID.

    payload = make_payload()

    payload["sub"] = "invalid-user-uuid"

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Invalid subject rejected")


    # TEST 12: Invalid JWT ID.

    payload = make_payload()

    payload["jti"] = "invalid-token-id"

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Invalid JWT ID rejected")


    # TEST 13: Future token validity.

    payload = make_payload()

    payload["nbf"] += 120

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Premature token rejected")


    # TEST 14: Unsupported signing algorithm.

    expect_invalid_token(
        sign_token(
            make_payload(),
            algorithm="HS512",
        )
    )

    print("PASS: Unsupported algorithm rejected")


    # TEST 15: Unsigned token.

    unsigned_token = jwt.encode(
        make_payload(),
        key="",
        algorithm="none",
    )

    expect_invalid_token(unsigned_token)

    print("PASS: Unsigned token rejected")


    # TEST 16: Invalid token input.

    for value in (
        None,
        "",
        12345,
        [],
        {},
        "invalid-token",
        "a" * (MAX_TOKEN_LENGTH + 1),
    ):

        expect_invalid_token(value)

    print("PASS: Invalid token inputs rejected")


    # TEST 17: Excessive token lifetime.

    payload = make_payload()

    payload["exp"] += 86400

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Excessive token lifetime rejected")


    # TEST 18: Invalid timestamp type.

    payload = make_payload()

    payload["iat"] = str(payload["iat"])

    expect_invalid_token(
        sign_token(payload)
    )

    print("PASS: Invalid timestamp type rejected")


    # TEST 19: Tampered payload.

    parts = token.split(".")

    first_character = (
        "A" if parts[1][0] != "A" else "B"
    )

    parts[1] = first_character + parts[1][1:]

    tampered_token = ".".join(parts)

    expect_invalid_token(tampered_token)

    print("PASS: Tampered token rejected")


    # TEST 20: Sensitive information excluded.

    payload = jwt.decode(
        token,
        settings.jwt_secret_key.get_secret_value(),
        algorithms=[JWT_ALGORITHM],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
    )

    assert set(payload) == {
        "sub",
        "iss",
        "aud",
        "iat",
        "nbf",
        "exp",
        "jti",
        "token_type",
    }

    print("PASS: Token contains only intended claims")


    print("\nALL 20 JWT SECURITY TESTS PASSED")


if __name__ == "__main__":

    main()