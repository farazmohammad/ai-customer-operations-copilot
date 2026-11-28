import hashlib
import hmac
import secrets


def generate_execution_token() -> str:
    """
    Generate a cryptographically secure execution token.
    """

    return secrets.token_urlsafe(32)


def hash_execution_token(token: str) -> str:
    """
    Convert an execution token into a SHA-256 digest.
    """

    return hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()


def verify_execution_token(
    token: str | None,
    stored_hash: str | None,
) -> bool:
    """
    Verify a supplied token against its stored hash.
    """

    if (
        not isinstance(token, str)
        or not token
        or not isinstance(stored_hash, str)
        or not stored_hash
    ):
        return False

    supplied_hash = hash_execution_token(token)

    return hmac.compare_digest(
        supplied_hash,
        stored_hash,
    )