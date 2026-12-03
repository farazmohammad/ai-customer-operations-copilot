import asyncio

from uuid import uuid4

from fastapi import HTTPException

from app.database.models import User

from app.api.auth_dependencies.permissions import (
    require_roles,
    authorization_error,
    AdminUser,
    SupportOrAdminUser,
    CustomerUser,
    StaffUser,
)


# ---------------------------------------------------------
# Create synthetic in-memory user accounts
# ---------------------------------------------------------

def make_user(role: str) -> User:

    return User(
        id=uuid4(),
        email=f"{uuid4().hex}@example.com",
        password_hash="synthetic-test-hash",
        role=role,
        customer_id=(
            uuid4()
            if role == "customer"
            else None
        ),
        is_active=True,
    )


# ---------------------------------------------------------
# Verify authorization rejection
# ---------------------------------------------------------

async def expect_forbidden(checker, user):

    try:

        await checker(user)

    except HTTPException as exc:

        assert exc.status_code == 403

        assert exc.detail == (
            "Insufficient permissions."
        )

        return

    raise AssertionError(
        "Unauthorized role was incorrectly allowed."
    )


# ---------------------------------------------------------
# Verify invalid permission configuration
# ---------------------------------------------------------

def expect_invalid_configuration(*roles):

    try:

        require_roles(*roles)

    except ValueError:

        return

    raise AssertionError(
        "Invalid role configuration was accepted."
    )


# ---------------------------------------------------------
# Execute RBAC tests
# ---------------------------------------------------------

async def main():

    admin = make_user("admin")

    support = make_user("support")

    customer = make_user("customer")

    admin_checker = require_roles("admin")

    staff_checker = require_roles(
        "support",
        "admin",
    )

    customer_checker = require_roles(
        "customer"
    )


    # TEST 1: Administrator access.

    assert await admin_checker(admin) is admin

    print("PASS: Administrator access allowed")


    # TEST 2: Customer cannot access admin operations.

    await expect_forbidden(
        admin_checker,
        customer,
    )

    print("PASS: Customer denied admin access")


    # TEST 3: Support cannot access admin operations.

    await expect_forbidden(
        admin_checker,
        support,
    )

    print("PASS: Support denied admin access")


    # TEST 4: Support access.

    assert await staff_checker(support) is support

    print("PASS: Support access allowed")


    # TEST 5: Administrator access to staff operations.

    assert await staff_checker(admin) is admin

    print("PASS: Administrator allowed staff access")


    # TEST 6: Customer denied staff operations.

    await expect_forbidden(
        staff_checker,
        customer,
    )

    print("PASS: Customer denied staff access")


    # TEST 7: Customer access.

    assert await customer_checker(customer) is customer

    print("PASS: Customer role access allowed")


    # TEST 8: Administrator denied customer-only access.

    await expect_forbidden(
        customer_checker,
        admin,
    )

    print("PASS: Admin denied customer-only access")


    # TEST 9: Support denied customer-only access.

    await expect_forbidden(
        customer_checker,
        support,
    )

    print("PASS: Support denied customer-only access")


    # TEST 10: Unknown role rejected.

    unknown_user = make_user("superuser")

    await expect_forbidden(
        admin_checker,
        unknown_user,
    )

    print("PASS: Unknown account role rejected")


    # TEST 11: Empty permission configuration.

    expect_invalid_configuration()

    print("PASS: Empty role configuration rejected")


    # TEST 12: Unsupported configured role.

    expect_invalid_configuration("superuser")

    print("PASS: Unsupported role configuration rejected")


    # TEST 13: Mixed valid and invalid roles.

    expect_invalid_configuration(
        "admin",
        "superuser",
    )

    print("PASS: Mixed invalid configuration rejected")


    # TEST 14: Invalid role types.

    for role in (None, 123, [], {}):

        expect_invalid_configuration(role)

    print("PASS: Invalid role types rejected")


    # TEST 15: Role matching is explicit.

    expect_invalid_configuration("ADMIN")

    expect_invalid_configuration(" admin ")

    print("PASS: Explicit role matching verified")


    # TEST 16: Duplicate allowed roles.

    duplicate_checker = require_roles(
        "admin",
        "admin",
    )

    assert await duplicate_checker(admin) is admin

    await expect_forbidden(
        duplicate_checker,
        customer,
    )

    print("PASS: Duplicate roles handled safely")


    # TEST 17: Allow all supported roles.

    all_roles_checker = require_roles(
        "admin",
        "support",
        "customer",
    )

    for user in (admin, support, customer):

        assert await all_roles_checker(user) is user

    await expect_forbidden(
        all_roles_checker,
        unknown_user,
    )

    print("PASS: Explicit multi-role access verified")


    # TEST 18: Independent permission configurations.

    await expect_forbidden(
        admin_checker,
        support,
    )

    assert await staff_checker(support) is support

    print("PASS: Permission configurations remain isolated")


    # TEST 19: Standard authorization error.

    error = authorization_error()

    assert error.status_code == 403

    assert error.detail == "Insufficient permissions."

    assert error.headers["Cache-Control"] == "no-store"

    print("PASS: Standard authorization error verified")


    # TEST 20: Reusable dependency aliases.

    assert AdminUser is not None

    assert SupportOrAdminUser is not None

    assert CustomerUser is not None

    assert StaffUser is SupportOrAdminUser

    print("PASS: Reusable role dependencies available")


    print("\nALL 20 RBAC UNIT TESTS PASSED")


if __name__ == "__main__":

    asyncio.run(main())
