import json

from sqlalchemy import select

from app.core.security import ActionDecision

from app.database.models.agent_action import AgentAction
from app.database.models.approval import Approval
from app.database.models.conversation import Conversation
from app.database.models.order import Order

from app.database.session import SessionLocal

from app.services.safety_service import evaluate_action
from app.services.tool_registry import get_tool

from app.services.tool_input_security import (
    normalize_uuid,
    normalize_order_number,
)


async def create_pending_order_approval(
    *,
    customer_id,
    conversation_id,
    action,
    order_id,
    order_number,
):

    if action != "cancel_order":

        return None

    if get_tool(action) is None:

        return None

    safety = evaluate_action(action)

    if (
        safety.decision
        != ActionDecision.REQUIRE_APPROVAL
    ):

        return None

    customer_uuid = normalize_uuid(customer_id)

    conversation_uuid = normalize_uuid(
        conversation_id
    )

    order_uuid = normalize_uuid(order_id)

    number = normalize_order_number(
        order_number
    )

    if (
        customer_uuid is None
        or conversation_uuid is None
        or order_uuid is None
        or number is None
    ):

        return None

    async with SessionLocal() as db:

        async with db.begin():

            conversation = await db.scalar(
                select(Conversation.id)
                .where(
                    Conversation.id
                    == conversation_uuid,
                    Conversation.customer_id
                    == customer_uuid,
                )
                .with_for_update()
            )

            if conversation is None:

                return None

            order = await db.scalar(
                select(Order)
                .where(
                    Order.id == order_uuid,
                    Order.order_number == number,
                    Order.customer_id == customer_uuid,
                )
                .with_for_update()
            )

            if order is None:

                return None

            if order.status not in {
                "pending",
                "confirmed",
                "processing",
            }:

                return None

            agent_action = AgentAction(
                conversation_id=conversation_uuid,
                action_type=action,
                risk_level=safety.risk_level.value,
                status="pending",
                input_data=json.dumps({
                    "customer_id": str(customer_uuid),
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "reason": safety.reason,
                }),
            )

            db.add(agent_action)

            await db.flush()

            approval = Approval(
                agent_action_id=agent_action.id,
                status="pending",
                reason=safety.reason,
            )

            db.add(approval)

            await db.flush()

            result = {
                "agent_action_id": str(
                    agent_action.id
                ),
                "approval_id": str(approval.id),
                "order_id": str(order.id),
                "order_number": order.order_number,
            }

        # The transaction has committed successfully
        # before the identifiers are returned.

        return result
