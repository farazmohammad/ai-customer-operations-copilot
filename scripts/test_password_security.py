from app.core.password_security import (
    hash_password,
    verify_password,
    validate_password,
    MIN_PASSWORD_LENGTH,
    MAX_PASSWORD_LENGTH,
)


PASSWORD = "SyntheticTestPassword123!"


def expect_invalid_password(password):

    try:
        hash_password(password)

    except ValueError:
        return

    raise AssertionError("Invalid password was accepted.")


def main():

    # TEST 1: Password hashing.

    stored_hash = hash_password(PASSWORD)

    assert isinstance(stored_hash, str)
    assert stored_hash != PASSWORD
    assert PASSWORD not in stored_hash

    print("PASS: Password hashing")


    # TEST 2: Argon2id algorithm.

    assert stored_hash.startswith("$argon2id$")

    print("PASS: Argon2id algorithm verified")


    # TEST 3: Correct password.

    assert verify_password(
        PASSWORD,
        stored_hash,
    ) is True

    print("PASS: Correct password accepted")


    # TEST 4: Incorrect password.

    assert verify_password(
        "IncorrectPassword123!",
        stored_hash,
    ) is False

    print("PASS: Incorrect password rejected")


    # TEST 5: Random salt.

    second_hash = hash_password(PASSWORD)

    assert stored_hash != second_hash

    assert verify_password(
        PASSWORD,
        second_hash,
    ) is True

    print("PASS: Unique salted password hashes")


    # TEST 6: Short password.

    expect_invalid_password("short")

    print("PASS: Short password rejected")


    # TEST 7: Oversized password.

    expect_invalid_password(
        "a" * (MAX_PASSWORD_LENGTH + 1)
    )

    print("PASS: Oversized password rejected")


    # TEST 8: Empty password.

    expect_invalid_password("")

    print("PASS: Empty password rejected")


    # TEST 9: Whitespace-only password.

    expect_invalid_password(" " * 20)

    print("PASS: Whitespace-only password rejected")


    # TEST 10: Invalid password types.

    for value in (None, 12345, [], {}):

        expect_invalid_password(value)

        assert verify_password(
            value,
            stored_hash,
        ) is False

    print("PASS: Invalid password types rejected")


    # TEST 11: Malformed hashes.

    for invalid_hash in (
        "",
        "invalid-hash",
        "$argon2id$invalid",
        None,
        12345,
    ):

        assert verify_password(
            PASSWORD,
            invalid_hash,
        ) is False

    print("PASS: Malformed hashes rejected")


    # TEST 12: Case sensitivity.

    assert verify_password(
        PASSWORD.lower(),
        stored_hash,
    ) is False

    print("PASS: Password case sensitivity preserved")


    # TEST 13: Whitespace preservation.

    password_with_spaces = f" {PASSWORD} "

    whitespace_hash = hash_password(
        password_with_spaces
    )

    assert verify_password(
        password_with_spaces,
        whitespace_hash,
    ) is True

    assert verify_password(
        PASSWORD,
        whitespace_hash,
    ) is False

    print("PASS: Password whitespace preserved")


    # TEST 14: Unicode support.

    unicode_password = "SecurePassword123!\u0c24\u0c46\u0c32\u0c41\u0c17\u0c41"

    unicode_hash = hash_password(
        unicode_password
    )

    assert verify_password(
        unicode_password,
        unicode_hash,
    ) is True

    print("PASS: Unicode password supported")


    # TEST 15: Password length boundaries.

    for length in (
        MIN_PASSWORD_LENGTH,
        MAX_PASSWORD_LENGTH,
    ):

        password = "a" * length

        validate_password(password)

        boundary_hash = hash_password(password)

        assert verify_password(
            password,
            boundary_hash,
        ) is True

    print("PASS: Password length boundaries verified")


    # TEST 16: Oversized login password.

    assert verify_password(
        "a" * (MAX_PASSWORD_LENGTH + 1),
        stored_hash,
    ) is False

    print("PASS: Oversized login password rejected")


    print("\nALL 16 PASSWORD SECURITY TESTS PASSED")


if __name__ == "__main__":

    main()
