import argparse
import asyncio
import getpass
import logging
import warnings

from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.database.session import SessionLocal, engine

from app.core.password_security import validate_password

from app.services.auth_service import (
    create_user,
    normalize_email,
    AccountProvisioningError,
)


def build_parser():

    parser = argparse.ArgumentParser(
        description="Secure internal user provisioning."
    )

    parser.add_argument(
        "--email",
        required=True,
    )

    parser.add_argument(
        "--role",
        choices=["customer", "support", "admin"],
        required=True,
    )

    parser.add_argument(
        "--customer-id",
        type=UUID,
        default=None,
    )

    parser.add_argument(
        "--activate",
        action="store_true",
        help="Explicitly activate the new account.",
    )

    return parser


async def provision_account(args, password):

    try:

        async with SessionLocal() as db:

            async with db.begin():

                user = await create_user(
                    db,
                    email=args.email,
                    password=password,
                    role=args.role,
                    customer_id=args.customer_id,
                    is_active=args.activate,
                )

                result = {
                    "id": str(user.id),
                    "email": user.email,
                    "role": user.role,
                    "customer_id": (
                        str(user.customer_id)
                        if user.customer_id
                        else None
                    ),
                    "is_active": user.is_active,
                }

        # Print only after successful commit.

        print("\nACCOUNT CREATED SUCCESSFULLY")

        for key, value in result.items():

            print(f"{key}: {value}")

        return 0

    except (AccountProvisioningError, ValueError) as exc:

        print(f"Account creation rejected: {exc}")

        return 1

    except IntegrityError:

        print(
            "Account creation rejected by a "
            "database integrity constraint."
        )

        return 1

    except Exception:

        print(
            "Account creation outcome requires verification. "
            "Check whether the account exists before retrying."
        )

        return 2

    finally:

        await engine.dispose()


def main():

    parser = build_parser()

    args = parser.parse_args()

    # Validate account metadata before requesting a password.

    try:

        args.email = normalize_email(args.email)

    except ValueError as exc:

        parser.error(str(exc))

    if args.role == "customer":

        if args.customer_id is None:

            parser.error(
                "Customer accounts require --customer-id."
            )

    elif args.customer_id is not None:

        parser.error(
            "Staff accounts cannot use --customer-id."
        )

    # Prevent SQL statements and password hashes
    # from being displayed in debug logs.

    engine.echo = False

    logging.getLogger(
        "sqlalchemy.engine"
    ).setLevel(logging.WARNING)

    print("\nNEW ACCOUNT")
    print(f"Email: {args.email}")
    print(f"Role: {args.role}")
    print(f"Customer ID: {args.customer_id}")
    print(f"Active: {args.activate}")

    try:

        with warnings.catch_warnings():

            warnings.simplefilter(
                "error",
                getpass.GetPassWarning,
            )

            password = getpass.getpass(
                "\nEnter password: "
            )

            validate_password(password)

            confirmation = getpass.getpass(
                "Confirm password: "
            )

        if password != confirmation:

            print("Passwords do not match.")

            return 1

        del confirmation

        confirmation = input(
            "\nType CREATE to provision this account: "
        )

        if confirmation != "CREATE":

            print("Account creation cancelled.")

            return 1

        return asyncio.run(
            provision_account(args, password)
        )

    except ValueError as exc:

        print(f"Invalid password: {exc}")

        return 1

    except getpass.GetPassWarning:

        print("Secure password input is unavailable.")

        return 1

    except (KeyboardInterrupt, EOFError):

        print("\nAccount creation cancelled.")

        return 1


if __name__ == "__main__":

    raise SystemExit(main())