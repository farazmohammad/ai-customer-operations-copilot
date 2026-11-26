from uuid import UUID

from sqlalchemy import select

from app.database.models.order import Order


def _parse_customer_uuid(customer_id: str | UUID) -> UUID | None:
    """
    Convert the supplied customer ID into a UUID.

    Returns None if the value is invalid.
    """

    try:
        return UUID(str(customer_id))
    except (ValueError, TypeError, AttributeError):
        return None


def _parse_order_reference(order_id: str | int):
    """
    Convert a customer-supplied order reference.

    Supported formats:

    1001
    "1001"
    "#1001"
    UUID string
    """

    if order_id is None:
        return None, None

    value = str(order_id).strip()

    # Allow "#1001"
    if value.startswith("#"):
        value = value[1:].strip()

    # Customer-facing order number
    if value.isdigit():
        return "order_number", int(value)

    # Backward-compatible UUID support
    try:
        return "uuid", UUID(value)
    except ValueError:
        return None, None


async def get_order_status(
    db,
    order_id: str | int,
    customer_id: str | UUID,
) -> dict:
    """
    Safely retrieve an order belonging to the authenticated customer.

    The supplied order reference may be:

    - customer-facing order_number
    - internal UUID

    The customer_id ownership check is always applied.
    """

    customer_uuid = _parse_customer_uuid(customer_id)

    if customer_uuid is None:
        return {
            "success": False,
            "message": "Invalid customer ID.",
        }

    reference_type, reference_value = _parse_order_reference(order_id)

    if reference_type is None:
        return {
            "success": False,
            "message": "Invalid order ID.",
        }

    # ---------------------------------------------------------
    # Query by customer-facing order number
    # ---------------------------------------------------------

    if reference_type == "order_number":

        result = await db.execute(
            select(Order).where(
                Order.order_number == reference_value,
                Order.customer_id == customer_uuid,
            )
        )

    # ---------------------------------------------------------
    # Query by internal UUID
    # ---------------------------------------------------------

    else:

        result = await db.execute(
            select(Order).where(
                Order.id == reference_value,
                Order.customer_id == customer_uuid,
            )
        )

    order = result.scalar_one_or_none()

    # ---------------------------------------------------------
    # Do not reveal whether another customer's order exists
    # ---------------------------------------------------------

    if order is None:
        return {
            "success": False,
            "message": "No matching order was found.",
        }

    return {
        "success": True,
        "order_id": str(order.id),
        "order_number": order.order_number,
        "status": order.status,
        "product_name": order.product_name,
        "amount": float(order.amount),
        "order_date": (
            order.order_date.isoformat()
            if order.order_date
            else None
        ),
        "expected_delivery": (
            order.expected_delivery.isoformat()
            if order.expected_delivery
            else None
        ),
        "message": (
            f"Order #{order.order_number} "
            f"is currently {order.status}."
        ),
    }