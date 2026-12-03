import re
from uuid import UUID

from app.services.agent_graph import copilot_graph

from app.services.context_service import (
    build_customer_context,
)

from app.services.conversation_service import (
    create_conversation,
    get_conversation,
    save_message,
)


# -------------------------------------------------------------------
# ORDER UUID EXTRACTION
# -------------------------------------------------------------------


def extract_order_uuid(
    message: str,
) -> str | None:
    """
    Deterministically extract an internal order UUID from
    the customer's message.

    We do this independently from the LLM because business
    identifiers should not depend entirely on LLM extraction.
    """

    matches = re.findall(
        r"\b[0-9a-fA-F]{8}-"
        r"[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{12}\b",
        message,
    )

    if matches:
        return matches[0]

    return None


# -------------------------------------------------------------------
# MAIN COPILOT SERVICE
# -------------------------------------------------------------------


async def handle_customer_message(
    message: str,
    conversation_id: UUID | None = None,
    customer_id: UUID | None = None,
    channel: str = "chat",
) -> dict:
    """
    Main application entry point for the Customer Operations
    Copilot.

    Responsibilities:

        1. Validate the incoming message.
        2. Resolve/create the conversation.
        3. Verify customer ownership.
        4. Load customer context.
        5. Save the incoming user message.
        6. Execute the LangGraph workflow.
        7. Preserve persistent approval information returned
           by the graph.
        8. Fall back to PostgreSQL approval lookup only when
           the graph does not contain approval identifiers.
        9. Save the assistant response.
        10. Return the final structured result.

    IMPORTANT:

    The LangGraph result is the primary source for approval
    identifiers because safety_review_node() creates the
    persistent AgentAction and Approval records and places
    their IDs into graph state.

    PostgreSQL lookup remains a defensive fallback.
    """

    # ---------------------------------------------------------------
    # 1. Validate message
    # ---------------------------------------------------------------

    if not isinstance(customer_id, UUID):

        raise PermissionError(
            "Trusted customer identity is required."
        )

    message = message.strip()

    if not message:

        return {
            "success": False,
            "route": "invalid_input",
            "response": "Please provide a message.",
        }

    # ---------------------------------------------------------------
    # 2. Resolve or create conversation
    # ---------------------------------------------------------------

    if conversation_id is None:

        conversation = await create_conversation(
            customer_id=customer_id,
            channel=channel,
        )

        conversation_id = conversation.id

        resolved_customer_id = (
            conversation.customer_id
        )

    else:

        conversation = await get_conversation(
            conversation_id=conversation_id
        )

        if conversation is None:

            raise ValueError(
                "Conversation not found."
            )

        resolved_customer_id = (
            conversation.customer_id
        )

        # -----------------------------------------------------------
        # Verify ownership
        # -----------------------------------------------------------

        if customer_id != resolved_customer_id:

            raise PermissionError(
                "Customer does not own this conversation."
            )

    # ---------------------------------------------------------------
    # 3. Load existing context
    # ---------------------------------------------------------------

    if resolved_customer_id != customer_id:

        raise PermissionError(
            "Conversation ownership mismatch."
        )

    customer_context = await build_customer_context(
        conversation_id=conversation_id,
        history_limit=8,
        order_limit=5,
        ticket_limit=5,
        action_limit=5,
        expected_customer_id=customer_id,
    )

    if (
        customer_context["customer"]["id"]
        != str(customer_id)
        or customer_context["conversation"]["id"]
        != str(conversation_id)
    ):

        raise PermissionError(
            "Customer context ownership mismatch."
        )

    conversation_history = [
        {
            "role": item["role"],
            "content": item["content"],
        }
        for item in customer_context[
            "recent_messages"
        ]
    ]

    # ---------------------------------------------------------------
    # 4. Save current user message
    # ---------------------------------------------------------------

    await save_message(
        conversation_id=conversation_id,
        role="user",
        content=message,
    )

    # ---------------------------------------------------------------
    # 5. Stable LangGraph thread
    # ---------------------------------------------------------------

    graph_config = {
        "configurable": {
            "thread_id": str(
                conversation_id
            ),
        }
    }

    # ---------------------------------------------------------------
    # 6. Run LangGraph
    # ---------------------------------------------------------------

    result = await copilot_graph.ainvoke(
        {
            "message": message,
            "conversation_id": str(
                conversation_id
            ),
            "customer_id": str(
                resolved_customer_id
            ),
            "conversation_history": conversation_history,
            "conversation_context": customer_context,
        },
        config=graph_config,
    )

    # ---------------------------------------------------------------
    # Validate approval information for the current invocation
    # ---------------------------------------------------------------

    approval_id = result.get("approval_id")
    agent_action_id = result.get("agent_action_id")
    approval_required = result.get("approval_required", False)
    route = result.get("route")

    if route == "human_approval":

        if (
            approval_required is not True
            or not approval_id
            or not agent_action_id
        ):

            raise RuntimeError(
                "Incomplete current-turn approval metadata."
            )

        try:

            approval_uuid = UUID(str(approval_id))
            action_uuid = UUID(str(agent_action_id))

        except (ValueError, TypeError, AttributeError):

            raise RuntimeError(
                "Invalid approval metadata."
            ) from None

        response = (
            result.get("response")
            or "Your request requires human approval."
        )

        await save_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response,
        )

        return {
            "success": False,
            "conversation_id": str(conversation_id),
            "customer_id": str(customer_id),
            "route": "human_approval",
            "intent": result.get("intent"),
            "action": result.get("action"),
            "order_id": result.get("order_id"),
            "order_number": result.get("order_number"),
            "response": response,
            "tool_result": None,
            "approval_required": True,
            "approval_id": str(approval_uuid),
            "agent_action_id": str(action_uuid),
        }

    if approval_required or approval_id or agent_action_id:

        raise RuntimeError(
            "Unexpected approval metadata outside approval route."
        )

    # ---------------------------------------------------------------
    # 11. Normal workflow response
    # ---------------------------------------------------------------

    response = result.get(
        "response",
        "",
    )

    if response:

        await save_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response,
        )

    # ---------------------------------------------------------------
    # 12. Return normal result
    # ---------------------------------------------------------------

    result["conversation_id"] = str(
        conversation_id
    )

    result["customer_id"] = str(
        resolved_customer_id
    )

    return result