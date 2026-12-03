from uuid import UUID

from fastapi import HTTPException, status

from app.database.models import User


# ---------------------------------------------------------
# Standard resource access error
# ---------------------------------------------------------

def resource_not_found_error() -> HTTPException:

    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found.",
        headers={
            "Cache-Control": "no-store",
        },
    )


# ---------------------------------------------------------
# Check customer resource ownership
# ---------------------------------------------------------

def can_access_customer_resource(
    user: User,
    resource_customer_id: UUID,
    *,
    allow_admin: bool = False,
) -> bool:

    # Reject invalid resource ownership information.

    if not isinstance(resource_customer_id, UUID):
        return False

    # Reject inactive accounts.

    if user.is_active is not True:
        return False

    # Reject invalid policy configuration.

    if type(allow_admin) is not bool:
        return False

    # Administrators require explicit permission.

    if user.role == "admin":

        return (
            allow_admin
            and user.customer_id is None
        )

    # Customers can access only their own resources.

    if user.role == "customer":

        if not isinstance(user.customer_id, UUID):
            return False

        return (
            user.customer_id == resource_customer_id
        )

    # Support and unsupported roles are denied
    # until explicit policies are implemented.

    return False


# ---------------------------------------------------------
# Enforce customer resource ownership
# ---------------------------------------------------------

def ensure_customer_resource_access(
    user: User,
    resource_customer_id: UUID,
    *,
    allow_admin: bool = False,
) -> None:

    if not can_access_customer_resource(
        user,
        resource_customer_id,
        allow_admin=allow_admin,
    ):

        raise resource_not_found_error()
