import asyncio

from uuid import uuid4

from sqlalchemy import delete, select

from app.database.models import Customer, User
from app.database.session import SessionLocal, engine

from app.services.auth_service import (
    create_user,
    authenticate_user,
    get_user_by_email,
    get_user_by_id,
    AccountProvisioningError,
)


PASSWORD = "SyntheticTestPassword123!"


async def expect_provisioning_error(db, **kwargs):

    try:
        await create_user(db, **kwargs)

    except AccountProvisioningError:
        return

    raise AssertionError(
        "Invalid account provisioning was accepted."
    )


async def main():

    customer_id = uuid4()

    prefix = uuid4().hex

    admin_email = f"{prefix}-admin@example.com"
    customer_email = f"{prefix}-customer@example.com"
    support_email = f"{prefix}-support@example.com"
    inactive_email = f"{prefix}-inactive@example.com"
    extra_email = f"{prefix}-extra@example.com"

    test_emails = [
        admin_email,
        customer_email,
        support_email,
        inactive_email,
        extra_email,
    ]

    try:

        # TEST 1: Create isolated customer fixture.

        async with SessionLocal() as db:

            async with db.begin():

                db.add(
                    Customer(
                        id=customer_id,
                        name="Authentication Test Customer",
                        email=customer_email,
                        phone=customer_id.hex[:20],
                    )
                )

        print("PASS: Customer fixture created")

        # TEST 2: Provision an administrator.

        async with SessionLocal() as db:

            async with db.begin():

                admin = await create_user(
                    db,
                    email=admin_email.upper(),
                    password=PASSWORD,
                    role="admin",
                    is_active=True,
                )

                admin_id = admin.id

                assert admin.email == admin_email
                assert admin.role == "admin"
                assert admin.customer_id is None
                assert admin.is_active is True

                assert admin.password_hash != PASSWORD

                assert admin.password_hash.startswith(
                    "$argon2id$"
                )

        print("PASS: Administrator provisioned securely")

        # TEST 3: Provision a customer account.

        async with SessionLocal() as db:

            async with db.begin():

                customer_user = await create_user(
                    db,
                    email=customer_email,
                    password=PASSWORD,
                    role="customer",
                    customer_id=customer_id,
                    is_active=True,
                )

                customer_user_id = customer_user.id

                assert customer_user.customer_id == customer_id

        print("PASS: Customer account provisioned")

        # TEST 4: Provision a support account.

        async with SessionLocal() as db:

            async with db.begin():

                support = await create_user(
                    db,
                    email=support_email,
                    password=PASSWORD,
                    role="support",
                    is_active=True,
                )

                support_id = support.id

                assert support.role == "support"
                assert support.customer_id is None

        print("PASS: Support account provisioned")

        # TEST 5: Accounts are inactive by default.

        async with SessionLocal() as db:

            async with db.begin():

                inactive = await create_user(
                    db,
                    email=inactive_email,
                    password=PASSWORD,
                    role="admin",
                )

                assert inactive.is_active is False

        print("PASS: Accounts inactive by default")

        # TEST 6: Retrieve account by email.

        async with SessionLocal() as db:

            user = await get_user_by_email(
                db,
                f"  {admin_email.upper()}  ",
            )

            assert user is not None
            assert user.id == admin_id

        print("PASS: Normalized email lookup")

        # TEST 7: Retrieve account by UUID.

        async with SessionLocal() as db:

            user = await get_user_by_id(
                db,
                customer_user_id,
            )

            assert user is not None
            assert user.role == "customer"

        print("PASS: UUID account lookup")

        # TEST 8: Authenticate valid accounts.

        async with SessionLocal() as db:

            for email, expected_id in [
                (admin_email, admin_id),
                (customer_email, customer_user_id),
                (support_email, support_id),
            ]:

                user = await authenticate_user(
                    db,
                    email,
                    PASSWORD,
                )

                assert user is not None
                assert user.id == expected_id

            assert not db.new
            assert not db.dirty
            assert not db.deleted

        print("PASS: Valid credentials accepted")

        # TEST 9: Incorrect password.

        async with SessionLocal() as db:

            user = await authenticate_user(
                db,
                admin_email,
                "IncorrectPassword123!",
            )

            assert user is None

        print("PASS: Incorrect password rejected")

        # TEST 10: Unknown email.

        async with SessionLocal() as db:

            user = await authenticate_user(
                db,
                f"{uuid4().hex}@example.com",
                PASSWORD,
            )

            assert user is None

        print("PASS: Unknown account rejected")

        # TEST 11: Inactive account.

        async with SessionLocal() as db:

            user = await authenticate_user(
                db,
                inactive_email,
                PASSWORD,
            )

            assert user is None

        print("PASS: Inactive account rejected")

        # TEST 12: Invalid login inputs.

        async with SessionLocal() as db:

            for email, password in [
                ("invalid-email", PASSWORD),
                (admin_email, ""),
                (admin_email, "a" * 129),
                (admin_email, None),
            ]:

                assert await authenticate_user(
                    db,
                    email,
                    password,
                ) is None

        print("PASS: Invalid login inputs rejected")

        # TEST 13: Duplicate email.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=admin_email.upper(),
                password=PASSWORD,
                role="admin",
            )

        print("PASS: Duplicate email rejected")

        # TEST 14: Duplicate customer association.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=extra_email,
                password=PASSWORD,
                role="customer",
                customer_id=customer_id,
            )

        print("PASS: Duplicate customer account rejected")

        # TEST 15: Unsupported role.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=extra_email,
                password=PASSWORD,
                role="superuser",
            )

        print("PASS: Unsupported role rejected")

        # TEST 16: Missing customer association.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=extra_email,
                password=PASSWORD,
                role="customer",
            )

        print("PASS: Missing customer association rejected")

        # TEST 17: Nonexistent customer.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=extra_email,
                password=PASSWORD,
                role="customer",
                customer_id=uuid4(),
            )

        print("PASS: Nonexistent customer rejected")

        # TEST 18: Staff account with customer association.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=extra_email,
                password=PASSWORD,
                role="admin",
                customer_id=customer_id,
            )

        print("PASS: Invalid staff association rejected")

        # TEST 19: Invalid activation state.

        async with SessionLocal() as db:

            await expect_provisioning_error(
                db,
                email=extra_email,
                password=PASSWORD,
                role="admin",
                is_active="true",
            )

        print("PASS: Invalid activation state rejected")

        # TEST 20: Caller-controlled transaction rollback.

        async with SessionLocal() as db:

            await create_user(
                db,
                email=extra_email,
                password=PASSWORD,
                role="admin",
            )

            await db.rollback()

        async with SessionLocal() as db:

            user = await get_user_by_email(
                db,
                extra_email,
            )

            assert user is None

        print("PASS: Account provisioning rollback verified")

        # TEST 21: Verify persisted account count.

        async with SessionLocal() as db:

            result = await db.execute(
                select(User).where(
                    User.email.in_(test_emails)
                )
            )

            users = result.scalars().all()

            assert len(users) == 4

            for user in users:

                assert user.password_hash.startswith(
                    "$argon2id$"
                )

                assert user.password_hash != PASSWORD

        print("PASS: Persisted account integrity verified")

        print(
            "\nALL 21 AUTHENTICATION SERVICE TESTS PASSED"
        )

    finally:

        try:

            async with SessionLocal() as db:

                async with db.begin():

                    await db.execute(
                        delete(User).where(
                            User.email.in_(test_emails)
                        )
                    )

                    await db.execute(
                        delete(Customer).where(
                            Customer.id == customer_id
                        )
                    )

            print("PASS: Synthetic test records cleaned up")

        finally:

            await engine.dispose()


if __name__ == "__main__":

    asyncio.run(main())