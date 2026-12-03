from uuid import uuid4

from fastapi import HTTPException

from app.database.models import User

from app.api.auth_dependencies.ownership import (
    can_access_customer_resource,
    ensure_customer_resource_access,
    resource_not_found_error,
)


CUSTOMER_A_ID = uuid4()
CUSTOMER_B_ID = uuid4()


def make_user(
    role,
    customer_id=None,
    is_active=True,
):

    return User(
        id=uuid4(),
        email=f"{uuid4().hex}@example.com",
        password_hash="synthetic-test-hash",
        role=role,
        customer_id=customer_id,
        is_active=is_active,
    )


def expect_denied(
    user,
    resource_customer_id,
    **kwargs,
):

    assert can_access_customer_resource(
        user,
        resource_customer_id,
        **kwargs,
    ) is False

    try:

        ensure_customer_resource_access(
            user,
            resource_customer_id,
            **kwargs,
        )

    except HTTPException as exc:

        assert exc.status_code == 404

        assert exc.detail == "Resource not found."

        return

    raise AssertionError(
        "Unauthorized resource access was allowed."
    )


def main():

    customer_a = make_user(
        "customer",
        CUSTOMER_A_ID,
    )

    customer_b = make_user(
        "customer",
        CUSTOMER_B_ID,
    )

    admin = make_user("admin")

    support = make_user("support")


    # TEST 1: Customer owns the resource.

    assert can_access_customer_resource(
        customer_a,
        CUSTOMER_A_ID,
    ) is True

    print("PASS: Customer can access own resource")


    # TEST 2: Customer accesses another customer's resource.

    expect_denied(
        customer_a,
        CUSTOMER_B_ID,
    )

    print("PASS: Cross-customer access rejected")


    # TEST 3: Reverse ownership isolation.

    expect_denied(
        customer_b,
        CUSTOMER_A_ID,
    )

    print("PASS: Reverse ownership isolation verified")


    # TEST 4: Second customer's own resource.

    assert can_access_customer_resource(
        customer_b,
        CUSTOMER_B_ID,
    ) is True

    print("PASS: Second customer's own resource allowed")


    # TEST 5: Administrator access denied by default.

    expect_denied(
        admin,
        CUSTOMER_A_ID,
    )

    print("PASS: Admin access denied by default")


    # TEST 6: Explicit administrator permission.

    assert can_access_customer_resource(
        admin,
        CUSTOMER_A_ID,
        allow_admin=True,
    ) is True

    print("PASS: Explicit admin access allowed")


    # TEST 7: Support access denied.

    expect_denied(
        support,
        CUSTOMER_A_ID,
    )

    print("PASS: Unassigned support access rejected")


    # TEST 8: Admin permission does not allow support.

    expect_denied(
        support,
        CUSTOMER_A_ID,
        allow_admin=True,
    )

    print("PASS: Support cannot inherit admin permission")


    # TEST 9: Inactive customer rejected.

    inactive_customer = make_user(
        "customer",
        CUSTOMER_A_ID,
        is_active=False,
    )

    expect_denied(
        inactive_customer,
        CUSTOMER_A_ID,
    )

    print("PASS: Inactive customer rejected")


    # TEST 10: Inactive administrator rejected.

    inactive_admin = make_user(
        "admin",
        is_active=False,
    )

    expect_denied(
        inactive_admin,
        CUSTOMER_A_ID,
        allow_admin=True,
    )

    print("PASS: Inactive administrator rejected")


    # TEST 11: Missing customer association.

    invalid_customer = make_user(
        "customer",
        None,
    )

    expect_denied(
        invalid_customer,
        CUSTOMER_A_ID,
    )

    print("PASS: Missing customer association rejected")


    # TEST 12: Invalid administrator association.

    invalid_admin = make_user(
        "admin",
        CUSTOMER_A_ID,
    )

    expect_denied(
        invalid_admin,
        CUSTOMER_A_ID,
        allow_admin=True,
    )

    print("PASS: Invalid administrator context rejected")


    # TEST 13: Unknown role.

    unknown_user = make_user(
        "superuser",
        CUSTOMER_A_ID,
    )

    expect_denied(
        unknown_user,
        CUSTOMER_A_ID,
        allow_admin=True,
    )

    print("PASS: Unknown role rejected")


    # TEST 14: Missing resource owner.

    expect_denied(
        customer_a,
        None,
    )

    print("PASS: Missing resource owner rejected")


    # TEST 15: Invalid resource owner types.

    for invalid_id in (
        str(CUSTOMER_A_ID),
        12345,
        "",
        [],
        {},
    ):

        expect_denied(
            customer_a,
            invalid_id,
        )

    print("PASS: Invalid resource owner types rejected")


    # TEST 16: Invalid admin policy configuration.

    for invalid_flag in (
        "true",
        1,
        None,
        [],
    ):

        expect_denied(
            admin,
            CUSTOMER_A_ID,
            allow_admin=invalid_flag,
        )

    print("PASS: Invalid admin policy rejected")


    # TEST 17: Admin permission cannot bypass
    # customer ownership.

    expect_denied(
        customer_a,
        CUSTOMER_B_ID,
        allow_admin=True,
    )

    print("PASS: Customer isolation preserved")


    # TEST 18: Ownership enforcement succeeds.

    result = ensure_customer_resource_access(
        customer_a,
        CUSTOMER_A_ID,
    )

    assert result is None

    print("PASS: Valid ownership enforcement")


    # TEST 19: Standard resource denial response.

    error = resource_not_found_error()

    assert error.status_code == 404
    assert error.detail == "Resource not found."
    assert error.headers["Cache-Control"] == "no-store"

    print("PASS: Standard resource denial verified")


    # TEST 20: Ownership checks do not mutate identity.

    original_state = (
        customer_a.id,
        customer_a.role,
        customer_a.customer_id,
        customer_a.is_active,
    )

    can_access_customer_resource(
        customer_a,
        CUSTOMER_A_ID,
    )

    expect_denied(
        customer_a,
        CUSTOMER_B_ID,
    )

    current_state = (
        customer_a.id,
        customer_a.role,
        customer_a.customer_id,
        customer_a.is_active,
    )

    assert original_state == current_state

    print("PASS: Ownership checks are read-only")


    print("\nALL 20 RESOURCE OWNERSHIP TESTS PASSED")


if __name__ == "__main__":

    main()
