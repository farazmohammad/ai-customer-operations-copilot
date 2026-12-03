from pwdlib import PasswordHash

from pwdlib.exceptions import (
    UnknownHashError,
    HashVerificationError,
)


password_hasher = PasswordHash.recommended()

MIN_PASSWORD_LENGTH = 15
MAX_PASSWORD_LENGTH = 128


def validate_password(password: str) -> None:

    if not isinstance(password, str):
        raise ValueError("Password must be a string.")

    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must contain at least "
            f"{MIN_PASSWORD_LENGTH} characters."
        )

    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"Password cannot exceed "
            f"{MAX_PASSWORD_LENGTH} characters."
        )

    if not password.strip():
        raise ValueError(
            "Password cannot contain only whitespace."
        )


def hash_password(password: str) -> str:

    validate_password(password)

    return password_hasher.hash(password)


def verify_password(
    password: str,
    stored_hash: str,
) -> bool:

    if not isinstance(password, str):
        return False

    if not 1 <= len(password) <= MAX_PASSWORD_LENGTH:
        return False

    if not isinstance(stored_hash, str):
        return False

    if not stored_hash.startswith("$argon2id$"):
        return False

    try:

        return password_hasher.verify(
            password,
            stored_hash,
        )

    except (
        UnknownHashError,
        HashVerificationError,
        ValueError,
    ):

        return False