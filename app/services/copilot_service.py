import re
from uuid import UUID

from app.services.agent_graph import copilot_graph

from app.services.approval_service import (
    get_latest_pending_approval_for_conversation,
)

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

        if customer_id is None:

            return {
                "success": False,
                "route": "invalid_request",
                "response": (
                    "A customer ID is required to start "
                    "a new conversation."
                ),
            }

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

        if (
            customer_id is not None
            and customer_id != resolved_customer_id
        ):

            raise PermissionError(
                "Customer does not own this conversation."
            )

    # ---------------------------------------------------------------
    # 3. Load existing context
    # ---------------------------------------------------------------

    customer_context = await build_customer_context(
        conversation_id=conversation_id,
        history_limit=8,
        order_limit=5,
        ticket_limit=5,
        action_limit=5,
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
    # 7. Read approval information from GRAPH RESULT FIRST
    # ---------------------------------------------------------------

    """
    New persistent approval architecture:

        safety_review_node()
                ↓
        create_agent_action()
                ↓
        create_approval()
                ↓
        graph state
                ↓
        copilot_graph.ainvoke()
                ↓
        result

    Therefore result is the first place we should look.
    """

    approval_id = result.get(
        "approval_id"
    )

    agent_action_id = result.get(
        "agent_action_id"
    )

    approval_required = bool(
        result.get(
            "approval_required",
            False,
        )
    )

    route = result.get(
        "route"
    )

    approval_route = (
        route == "human_approval"
    )

    # If the graph explicitly says human approval is needed,
    # keep that state even before fallback lookup.
    if approval_route:
        approval_required = True

    # ---------------------------------------------------------------
    # 8. Determine whether approval is required
    # ---------------------------------------------------------------

    if (
        approval_required
        or approval_route
        or approval_id
        or agent_action_id
    ):

        # -----------------------------------------------------------
        # Determine action
        # -----------------------------------------------------------

        action = result.get(
            "action"
        )

        # -----------------------------------------------------------
        # Determine order ID
        # -----------------------------------------------------------

        order_id = result.get(
            "order_id"
        )

        if not order_id:
            order_id = extract_order_uuid(
                message
            )

        # -----------------------------------------------------------
        # Determine order number
        # -----------------------------------------------------------

        order_number = result.get(
            "order_number"
        )

        # -----------------------------------------------------------
        # IMPORTANT:
        #
        # The graph-generated IDs are authoritative.
        # Only query PostgreSQL if they are missing.
        # -----------------------------------------------------------

        if (
            approval_id is None
            or agent_action_id is None
        ):

            print(
                "\n=============================="
            )

            print(
                "DEBUG: GRAPH DID NOT RETURN "
                "COMPLETE APPROVAL IDS"
            )

            print(
                "GRAPH APPROVAL ID:",
                approval_id,
            )

            print(
                "GRAPH AGENT ACTION ID:",
                agent_action_id,
            )

            print(
                "GRAPH ACTION:",
                action,
            )

            print(
                "==============================\n"
            )

            # -------------------------------------------------------
            # 8A. Try lookup with action filter
            # -------------------------------------------------------

            approval_context = (
                await get_latest_pending_approval_for_conversation(
                    conversation_id=conversation_id,
                    action_type=action,
                )
            )

            # -------------------------------------------------------
            # 8B. Fallback lookup without action filter
            # -------------------------------------------------------

            if approval_context is None:

                approval_context = (
                    await get_latest_pending_approval_for_conversation(
                        conversation_id=conversation_id,
                    )
                )

            # -------------------------------------------------------
            # 8C. Populate missing identifiers
            # -------------------------------------------------------

            if approval_context is not None:

                approval, agent_action = (
                    approval_context
                )

                if approval_id is None:
                    approval_id = approval.id

                if agent_action_id is None:
                    agent_action_id = agent_action.id

                if not action:
                    action = (
                        agent_action.action_type
                    )

                print(
                    "DEBUG FALLBACK APPROVAL ID:",
                    approval_id,
                )

                print(
                    "DEBUG FALLBACK AGENT ACTION ID:",
                    agent_action_id,
                )

        # -----------------------------------------------------------
        # 9. Customer-facing response
        # -----------------------------------------------------------

        response = (
            result.get(
                "response"
            )
            or
            "Your request requires human approval "
            "before it can be completed."
        )

        # -----------------------------------------------------------
        # Save assistant approval message
        # -----------------------------------------------------------

        await save_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response,
        )

        # -----------------------------------------------------------
        # 10. Final approval response
        # -----------------------------------------------------------

        return {
            "success": False,

            "conversation_id": str(
                conversation_id
            ),

            "customer_id": str(
                resolved_customer_id
            ),

            "route": "human_approval",

            "intent": result.get(
                "intent"
            ),

            "action": action,

            "order_id": order_id,

            "order_number": order_number,

            "response": response,

            "tool_result": None,

            "approval_required": (
                approval_required
                or approval_id is not None
            ),

            "approval_id": (
                str(approval_id)
                if approval_id is not None
                else None
            ),

            "agent_action_id": (
                str(agent_action_id)
                if agent_action_id is not None
                else None
            ),
        }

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