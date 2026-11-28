from app.services.execution_token_service import (
    generate_execution_token,
    hash_execution_token,
    verify_execution_token,
)


def main():

    token = generate_execution_token()

    second_token = generate_execution_token()

    stored_hash = hash_execution_token(token)

    # Test 1: Token generation.

    assert isinstance(token, str)
    assert len(token) >= 43

    print("PASS: Secure token generated")

    # Test 2: Token uniqueness.

    assert token != second_token

    print("PASS: Tokens are different")

    # Test 3: SHA-256 hashing.

    assert len(stored_hash) == 64
    assert stored_hash != token

    print("PASS: Token hashed successfully")

    # Test 4: Valid token.

    assert verify_execution_token(
        token,
        stored_hash,
    )

    print("PASS: Valid token accepted")

    # Test 5: Incorrect token.

    assert not verify_execution_token(
        second_token,
        stored_hash,
    )

    print("PASS: Incorrect token rejected")

    # Test 6: Missing token.

    assert not verify_execution_token(
        None,
        stored_hash,
    )

    print("PASS: Missing token rejected")

    # Test 7: Missing stored hash.

    assert not verify_execution_token(
        token,
        None,
    )

    print("PASS: Missing stored hash rejected")

    # Test 8: Empty token.

    assert not verify_execution_token(
        "",
        stored_hash,
    )

    print("PASS: Empty token rejected")

    print("\nALL EXECUTION TOKEN TESTS PASSED")


if __name__ == "__main__":
    main()