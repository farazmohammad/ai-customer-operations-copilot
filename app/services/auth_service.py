import secrets

from uuid import UUID

from pydantic import EmailStr, TypeAdapter, ValidationError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from starlette.concurrency import run_in_threadpool

from app.database.models import Customer, User

from app.core.password_security import (
    hash_password,
    verify_password,
    MAX_PASSWORD_LENGTH,
)


VALID_ROLES = frozenset({
    "customer",
    "support",
    "admin",
})


email_adapter = TypeAdapter(EmailStr)


# Used when a login email does not exist.
# Generated once when the module is imported.

DUMMY_PASSWORD_HASH = hash_password(
    secrets.token_urlsafe(32)
)


# ---------------------------------------------------------
# Custom account provisioning exception
# ---------------------------------------------------------

class AccountProvisioningError(ValueError):
    pass


# ---------------------------------------------------------
# Normalize and validate login email
# ---------------------------------------------------------

def normalize_email(email: str) -> str:

    if not isinstance(email, str):

        raise ValueError(
            "A valid email address is required."
        )

    email = email.strip().lower()

    if not email or len(email) > 255:

        raise ValueError(
            "A valid email address is required."
        )

    try:

        normalized = str(
            email_adapter.validate_python(email)
        ).lower()

    except ValidationError:

        raise ValueError(
            "A valid email address is required."
        ) from None

    if len(normalized) > 255:

        raise ValueError(
            "A valid email address is required."
        )

    return normalized


# ---------------------------------------------------------
# Retrieve a user by email
# ---------------------------------------------------------

async def get_user_by_email(
    db: AsyncSession,
    email: str,
) -> User | None:

    normalized_email = normalize_email(email)

    result = await db.execute(
        select(User)
        .where(User.email == normalized_email)
        .execution_options(populate_existing=True)
    )

    return result.scalar_one_or_none()


# ---------------------------------------------------------
# Retrieve a user by UUID
# ---------------------------------------------------------

async def get_user_by_id(
    db: AsyncSession,
    user_id: UUID,
) -> User | None:

    if not isinstance(user_id, UUID):

        raise ValueError(
            "A valid user UUID is required."
        )

    return await db.get(
        User,
        user_id,
        populate_existing=True,
    )


# ---------------------------------------------------------
# Validate account role and customer association
# ---------------------------------------------------------

def has_valid_account_context(user: User) -> bool:

    if user.role not in VALID_ROLES:

        return False

    if user.role == "customer":

        return isinstance(
            user.customer_id,
            UUID,
        )

    return user.customer_id is None


# ---------------------------------------------------------
# Create a user account
# ---------------------------------------------------------

async def create_user(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    role: str,
    customer_id: UUID | None = None,
    is_active: bool = False,
) -> User:
    """
    Provision a user through a trusted internal caller.

    This function flushes database changes but does
    not commit or roll back the caller's transaction.

    It must never be directly exposed as an
    unrestricted public registration endpoint.
    """

    # 1. Validate the login email.

    normalized_email = normalize_email(email)

    # 2. Validate the requested role.

    if (
        not isinstance(role, str)
        or role not in VALID_ROLES
    ):

        raise AccountProvisioningError(
            "Invalid user role."
        )

    # 3. Validate account activation state.

    if type(is_active) is not bool:

        raise AccountProvisioningError(
            "Invalid account activation state."
        )

    # 4. Validate role and customer association.

    if role == "customer":

        if not isinstance(customer_id, UUID):

            raise AccountProvisioningError(
                "Customer accounts require a customer UUID."
            )

    elif customer_id is not None:

        raise AccountProvisioningError(
            "Staff accounts cannot have a customer association."
        )

    # 5. Hash the password outside the event loop.

    stored_hash = await run_in_threadpool(
        hash_password,
        password,
    )

    # 6. Check whether the email is already registered.

    existing_user = await get_user_by_email(
        db,
        normalized_email,
    )

    if existing_user is not None:

        raise AccountProvisioningError(
            "An account with this email already exists."
        )

    # 7. Verify the associated customer.

    if customer_id is not None:

        customer = await db.get(
            Customer,
            customer_id,
        )

        if customer is None:

            raise AccountProvisioningError(
                "Associated customer was not found."
            )

        # Prevent multiple accounts for one customer.

        result = await db.execute(
            select(User).where(
                User.customer_id == customer_id
            )
        )

        if result.scalar_one_or_none() is not None:

            raise AccountProvisioningError(
                "This customer already has a user account."
            )

    # 8. Construct the user.

    user = User(
        email=normalized_email,
        password_hash=stored_hash,
        role=role,
        customer_id=customer_id,
        is_active=is_active,
    )

    # 9. Persist inside the caller's transaction.

    db.add(user)

    await db.flush()

    return user


# ---------------------------------------------------------
# Authenticate a user
# ---------------------------------------------------------

async def authenticate_user(
    db: AsyncSession,
    email: str,
    password: str,
) -> User | None:
    """
    Verify login credentials.

    Returns the authenticated user or None.

    Does not generate tokens or modify database records.
    """

    # 1. Reject invalid password inputs.

    if (
        not isinstance(password, str)
        or not 1 <= len(password) <= MAX_PASSWORD_LENGTH
    ):

        return None

    # 2. Retrieve the user.

    try:

        normalized_email = normalize_email(email)

    except ValueError:

        return None

    user = await get_user_by_email(
        db,
        normalized_email,
    )

    # 3. Perform dummy verification for unknown accounts.

    if user is None:

        await run_in_threadpool(
            verify_password,
            password,
            DUMMY_PASSWORD_HASH,
        )

        return None

    # 4. Verify the actual password.

    password_matches = await run_in_threadpool(
        verify_password,
        password,
        user.password_hash,
    )

    if password_matches is not True:

        return None

    # 5. Reject disabled accounts.

    if user.is_active is not True:

        return None

    # 6. Verify account context.

    if not has_valid_account_context(user):

        return None

    # 7. Return the authenticated user.

    return user