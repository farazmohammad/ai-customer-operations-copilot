import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.order import Order

from app.services.execution_receipt_service import (
    create_execution_receipt,
    get_execution_receipt,
)


def _parse_customer_uuid(
    customer_id: str | UUID,
) -> UUID | None:

    try:
        return UUID(str(customer_id))

    except (ValueError, TypeError, AttributeError):
        return None


def _parse_order_reference(order_id: str | int):

    if order_id is None:
        return None, None

    value = str(order_id).strip()

    if value.startswith("#"):
        value = value[1:].strip()

    if value.isascii() and value.isdigit():

        if len(value) > 10:
            return None, None

        number = int(value)

        if not 1 <= number <= 2147483647:
            return None, None

        return "order_number", number

    try:
        return "uuid", UUID(value)

    except ValueError:
        return None, None


async def cancel_order(
    db: AsyncSession,
    order_id: str | int,
    customer_id: str | UUID,
    *,
    agent_action_id: UUID,
    approval_id: UUID,
) -> dict:
    """
    Cancel an order and create its execution receipt
    within the same database transaction.

    The caller must validate and lock the Approval
    and AgentAction before invoking this function.

    The caller owns commit and rollback.
    """

    # 1. Validate customer identity.

    customer_uuid = _parse_customer_uuid(customer_id)

    if customer_uuid is None:
        return {
            "success": False,
            "message": "Invalid customer ID.",
        }

    # 2. Validate order reference.

    reference_type, reference_value = (
        _parse_order_reference(order_id)
    )

    if reference_type is None:
        return {
            "success": False,
            "message": "Invalid order ID.",
        }

    # 3. Check for an existing execution receipt.

    existing_receipt = await get_execution_receipt(
        db=db,
        agent_action_id=agent_action_id,
    )

    # 4. Find and lock the customer's order.

    query = select(Order).where(
        Order.customer_id == customer_uuid
    )

    if reference_type == "order_number":

        query = query.where(
            Order.order_number == reference_value
        )

    else:

        query = query.where(
            Order.id == reference_value
        )

    result = await db.execute(
        query
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    order = result.scalar_one_or_none()

    if order is None:

        if existing_receipt is not None:
            raise RuntimeError(
                "Execution receipt resource could not be verified."
            )

        return {
            "success": False,
            "message": "No matching order was found.",
        }

    # 5. Handle an existing receipt without repeating
    #    the business operation.

    if existing_receipt is not None:

        if (
            existing_receipt.approval_id != approval_id
            or existing_receipt.action_type != "cancel_order"
            or existing_receipt.customer_id != customer_uuid
            or existing_receipt.resource_id != order.id
        ):
            raise RuntimeError(
                "Execution receipt context mismatch."
            )

        try:

            saved_result = json.loads(
                existing_receipt.result_data
            )

        except (json.JSONDecodeError, TypeError):

            raise RuntimeError(
                "Invalid execution receipt data."
            )

        if (
            not isinstance(saved_result, dict)
            or saved_result.get("success") is not True
            or saved_result.get("order_id") != str(order.id)
            or saved_result.get("order_number") != order.order_number
            or saved_result.get("status") != "cancelled"
        ):
            raise RuntimeError(
                "Execution receipt result mismatch."
            )

        return {
            **saved_result,
            "receipt_reused": True,
        }

    # 6. Validate current order status.

    if order.status == "cancelled":

        return {
            "success": False,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "status": order.status,
            "message": (
                f"Order #{order.order_number} "
                "is already cancelled."
            ),
        }

    if order.status == "delivered":

        return {
            "success": False,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "status": order.status,
            "message": (
                f"Order #{order.order_number} "
                "cannot be cancelled because it "
                "has already been delivered."
            ),
        }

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

    # 7. Perform the business operation.

    previous_status = order.status

    order.status = "cancelled"

    # 8. Prepare the successful execution result.

    execution_result = {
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

    # 9. Create the execution receipt in the
    #    same database transaction.

    await create_execution_receipt(
        db=db,
        agent_action_id=agent_action_id,
        approval_id=approval_id,
        action_type="cancel_order",
        customer_id=customer_uuid,
        resource_id=order.id,
        result_data=execution_result,
    )

    # 10. Return the result to the transaction owner.
    #     The executor must commit before reporting success.

    return execution_result
