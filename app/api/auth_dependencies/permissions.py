from typing import Annotated

from fastapi import (
    Depends,
    HTTPException,
    status,
)

from app.database.models import User

from app.api.auth_dependencies.auth import CurrentUser

from app.services.auth_service import VALID_ROLES


# ---------------------------------------------------------
# Standard authorization error
# ---------------------------------------------------------

def authorization_error() -> HTTPException:

    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions.",
        headers={
            "Cache-Control": "no-store",
        },
    )


# ---------------------------------------------------------
# Reusable role-based authorization dependency
# ---------------------------------------------------------

def require_roles(*allowed_roles: str):

    # Reject empty permission configurations.

    if not allowed_roles:

        raise ValueError(
            "At least one allowed role is required."
        )

    # Reject unsupported roles.

    for role in allowed_roles:

        if (
            not isinstance(role, str)
            or role not in VALID_ROLES
        ):

            raise ValueError(
                "Invalid authorization role."
            )

    # Create an immutable role allowlist.

    permitted_roles = frozenset(
        allowed_roles
    )

    # Dependency executed for incoming requests.

    async def role_checker(
        current_user: CurrentUser,
    ) -> User:

        if current_user.role not in permitted_roles:

            raise authorization_error()

        return current_user

    return role_checker


# ---------------------------------------------------------
# Reusable role-specific dependencies
# ---------------------------------------------------------

AdminUser = Annotated[
    User,
    Depends(require_roles("admin")),
]


SupportOrAdminUser = Annotated[
    User,
    Depends(require_roles("support", "admin")),
]


CustomerUser = Annotated[
    User,
    Depends(require_roles("customer")),
]


StaffUser = SupportOrAdminUser

CustomerOrAdminUser = Annotated[
    User,
    Depends(require_roles("customer", "admin")),
]
