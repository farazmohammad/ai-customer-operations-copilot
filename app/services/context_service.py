from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, or_

from app.database.models.agent_action import AgentAction
from app.database.models.conversation import Conversation
from app.database.models.customer import Customer
from app.database.models.message import Message
from app.database.models.order import Order
from app.database.models.ticket import Ticket
from app.database.session import SessionLocal




async def build_customer_context(
    conversation_id: UUID,
    history_limit: int = 8,
    order_limit: int = 5,
    ticket_limit: int = 5,
    action_limit: int = 5,
    *,
    expected_customer_id: UUID | None = None,
) -> dict:
    """
    Build structured business context for a conversation.

    Context includes:

    - Customer profile
    - Conversation metadata
    - Recent conversation messages
    - Recent customer orders
    - Recent customer tickets
    - Recent agent actions for this conversation
    """

    async with SessionLocal() as db:

        # ---------------------------------------------------------
        # 1. Load conversation
        # ---------------------------------------------------------

        statement = select(Conversation).where(
            Conversation.id == conversation_id
        )

        if expected_customer_id is not None:

            if not isinstance(expected_customer_id, UUID):

                raise PermissionError(
                    "Invalid customer identity."
                )

            statement = statement.where(
                Conversation.customer_id
                == expected_customer_id
            )

        conversation_result = await db.execute(statement)

        conversation = (
            conversation_result.scalar_one_or_none()
        )

        if conversation is None:
            raise ValueError(
                "Conversation was not found."
            )

        customer_id = conversation.customer_id

        # ---------------------------------------------------------
        # 2. Load customer
        # ---------------------------------------------------------

        customer_result = await db.execute(
            select(Customer).where(
                Customer.id == customer_id
            )
        )

        customer = (
            customer_result.scalar_one_or_none()
        )

        if customer is None:
            raise ValueError(
                "Customer was not found."
            )

        # ---------------------------------------------------------
        # 3. Load recent messages
        # ---------------------------------------------------------

        message_result = await db.execute(
            select(
                Message.role,
                Message.content,
                Message.created_at,
            )
            .where(
                Message.conversation_id == conversation_id,
                Message.role.in_(("user", "assistant")),
            )
            .order_by(
                Message.created_at.desc(),
                Message.id.desc(),
            )
            .limit(history_limit)
        )

        message_rows = list(
            message_result.all()
        )

        message_rows.reverse()

        # ---------------------------------------------------------
        # 4. Load recent orders belonging to customer
        # ---------------------------------------------------------

        order_result = await db.execute(
            select(Order)
            .where(
                Order.customer_id == customer_id
            )
            .order_by(
                Order.order_date.desc()
            )
            .limit(order_limit)
        )

        orders = list(
            order_result.scalars().all()
        )

        # ---------------------------------------------------------
        # 5. Load recent tickets belonging to customer
        # ---------------------------------------------------------

        ticket_result = await db.execute(
            select(Ticket)
            .where(
                Ticket.customer_id == customer_id,
                or_(
                    Ticket.conversation_id.is_(None),
                    Ticket.conversation_id.in_(
                        select(Conversation.id).where(
                            Conversation.customer_id
                            == customer_id
                        )
                    ),
                ),
            )
            .order_by(
                Ticket.updated_at.desc()
            )
            .limit(ticket_limit)
        )

        tickets = list(
            ticket_result.scalars().all()
        )

        # ---------------------------------------------------------
        # 6. Load recent agent actions for this conversation
        # ---------------------------------------------------------

        action_result = await db.execute(
            select(AgentAction)
            .where(
                AgentAction.conversation_id
                == conversation_id
            )
            .order_by(
                AgentAction.created_at.desc()
            )
            .limit(action_limit)
        )

        actions = list(
            action_result.scalars().all()
        )

    # -------------------------------------------------------------
    # 7. Build safe structured context
    # -------------------------------------------------------------

    return {
        "customer": {
            "id": str(customer.id),
            "name": customer.name,
        },

        "conversation": {
            "id": str(conversation.id),
            "status": conversation.status,
            "channel": conversation.channel,
            "started_at": (
                conversation.started_at.isoformat()
                if conversation.started_at
                else None
            ),
        },

        "recent_messages": [
            {
                "role": role,
                "content": content,
                "created_at": (
                    created_at.isoformat()
                    if created_at
                    else None
                ),
            }
            for role, content, created_at in message_rows
        ],

        "recent_orders": [
            {
                "id": str(order.id),
                "order_number": order.order_number,
                "product_name": order.product_name,
                "amount": str(order.amount),
                "status": order.status,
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
            }
            for order in orders
        ],

        "recent_tickets": [
            {
                "id": str(ticket.id),
                "conversation_id": (
                    str(ticket.conversation_id)
                    if ticket.conversation_id
                    else None
                ),
                "subject": ticket.subject,
                "description": ticket.description,
                "status": ticket.status,
                "priority": ticket.priority,
                "created_at": (
                    ticket.created_at.isoformat()
                    if ticket.created_at
                    else None
                ),
                "updated_at": (
                    ticket.updated_at.isoformat()
                    if ticket.updated_at
                    else None
                ),
            }
            for ticket in tickets
        ],

        "recent_agent_actions": [
            {
                "id": str(action.id),
                "action_type": action.action_type,
                "risk_level": action.risk_level,
                "status": action.status,
                "created_at": (
                    action.created_at.isoformat()
                    if action.created_at
                    else None
                ),
                "completed_at": (
                    action.completed_at.isoformat()
                    if action.completed_at
                    else None
                ),
            }
            for action in actions
        ],
    }


async def build_conversation_context(
    conversation_id: UUID,
    history_limit: int = 8,
) -> dict:
    """
    Backward-compatible conversation context function.

    It now returns the richer customer context as well.
    """

    return await build_customer_context(
        conversation_id=conversation_id,
        history_limit=history_limit,
    )


async def load_conversation_history(
    conversation_id: UUID,
    limit: int = 8,
) -> list[dict[str, str]]:
    """
    Return recent messages in the compact format used by the LLM.
    """

    context = await build_customer_context(
        conversation_id=conversation_id,
        history_limit=limit,
    )

    return [
        {
            "role": message["role"],
            "content": message["content"],
        }
        for message in context["recent_messages"]
    ]