from uuid import UUID

from sqlalchemy import select

from app.database.models.order import Order


def _parse_customer_uuid(customer_id: str | UUID) -> UUID | None:
    """
    Convert customer ID into UUID.
    """

    try:
        return UUID(str(customer_id))
    except (ValueError, TypeError, AttributeError):
        return None


def _parse_order_reference(order_id: str | int):
    """
    Convert customer-supplied order reference.

    Supports:

    1001
    "#1001"
    UUID
    """

    if order_id is None:
        return None, None

    value = str(order_id).strip()

    if value.startswith("#"):
        value = value[1:].strip()

    # Customer-facing order number
    if value.isdigit():
        return "order_number", int(value)

    # Internal UUID
    try:
        return "uuid", UUID(value)
    except ValueError:
        return None, None


async def cancel_order(
    db,
    order_id: str | int,
    customer_id: str | UUID,
) -> dict:
    """
    Cancel an order after validating:

    1. Customer identity
    2. Order reference
    3. Order ownership
    4. Current order state
    """

    # ---------------------------------------------------------
    # Validate customer
    # ---------------------------------------------------------

    customer_uuid = _parse_customer_uuid(customer_id)

    if customer_uuid is None:
        return {
            "success": False,
            "message": "Invalid customer ID.",
        }

    # ---------------------------------------------------------
    # Validate order reference
    # ---------------------------------------------------------

    reference_type, reference_value = _parse_order_reference(order_id)

    if reference_type is None:
        return {
            "success": False,
            "message": "Invalid order ID.",
        }

    # ---------------------------------------------------------
    # Find customer's order
    # ---------------------------------------------------------

    if reference_type == "order_number":

        result = await db.execute(
            select(Order)
            .where(
                 Order.order_number == reference_value,
                 Order.customer_id == customer_uuid,
             )
             .with_for_update()
        )

    else:

       result = await db.execute(
            select(Order)
            .where(
                 Order.id == reference_value,
                 Order.customer_id == customer_uuid,
            )
            .with_for_update()
        )
    order = result.scalar_one_or_none()

    # ---------------------------------------------------------
    # Safe failure
    # ---------------------------------------------------------

    if order is None:
        return {
            "success": False,
            "message": "No matching order was found.",
        }

    # ---------------------------------------------------------
    # Already cancelled
    # ---------------------------------------------------------

    if order.status == "cancelled":
        return {
            "success": False,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "status": "cancelled",
            "message": (
                f"Order #{order.order_number} "
                "is already cancelled."
            ),
        }

    # ---------------------------------------------------------
    # Delivered orders cannot be cancelled
    # ---------------------------------------------------------

    if order.status == "delivered":
        return {
            "success": False,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "status": order.status,
            "message": (
                f"Order #{order.order_number} "
                "cannot be cancelled because it has already been delivered."
            ),
        }

    # ---------------------------------------------------------
    # Allowed states for cancellation
    # ---------------------------------------------------------

    cancellable_statuses = {
        "pending",
        "confirmed",
        "processing",
    }

    if order.status not in cancellable_statuses:
        return {
            "success": False,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "status": order.status,
            "message": (
                f"Order #{order.order_number} "
                f"cannot be cancelled while it is {order.status}."
            ),
        }

    # ---------------------------------------------------------
    # Perform cancellation
    # ---------------------------------------------------------

    previous_status = order.status

    order.status = "cancelled"

    await db.commit()
    await db.refresh(order)

    # ---------------------------------------------------------
    # Return verified result
    # ---------------------------------------------------------

    return {
        "success": True,
        "order_id": str(order.id),
        "order_number": order.order_number,
        "previous_status": previous_status,
        "status": order.status,
        "message": (
            f"Order #{order.order_number} "
            "has been cancelled successfully."
        ),
    }