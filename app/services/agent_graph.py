import re
from typing import TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from app.core.security import ActionDecision
from app.database.session import SessionLocal
from app.schemas.agent import AgentAnalysis

from app.services.approval_creation_service import (
    create_pending_order_approval,
)

from app.services.intent_service import analyze_customer_message
from app.services.response_service import (
    generate_action_response,
    generate_rag_response,
)
from app.services.retrieval_service import search_knowledge
from app.services.router_service import (
    determine_action,
    determine_route,
)
from app.services.safety_service import evaluate_action
from app.services.tool_executor import execute_tool
from app.services.tool_registry import get_tool
from app.services.tool_input_security import (
    normalize_order_number,
    normalize_uuid,
    owns_conversation,
    resolve_owned_order,
    public_tool_result,
    inspect_order_references,
    resolve_history_reference,
)


# -------------------------------------------------------------------
# GRAPH STATE
# -------------------------------------------------------------------


class CopilotState(TypedDict, total=False):

    # ---------------------------------------------------------------
    # Customer request
    # ---------------------------------------------------------------

    message: str

    # ---------------------------------------------------------------
    # Identity
    # ---------------------------------------------------------------

    conversation_id: str
    customer_id: str

    # ---------------------------------------------------------------
    # Context
    # ---------------------------------------------------------------

    conversation_history: list[dict[str, str]]
    conversation_context: dict

    # ---------------------------------------------------------------
    # LLM analysis
    # ---------------------------------------------------------------

    analysis: AgentAnalysis
    intent: str

    # ---------------------------------------------------------------
    # Routing
    # ---------------------------------------------------------------

    route: str

    # ---------------------------------------------------------------
    # Business action
    # ---------------------------------------------------------------

    action: str | None

    # Internal UUID
    order_id: str | None

    # Customer-facing order number
    order_number: int | None

    # ---------------------------------------------------------------
    # Human approval
    # ---------------------------------------------------------------

    agent_action_id: str | None
    approval_id: str | None
    approval_required: bool

    # ---------------------------------------------------------------
    # Execution
    # ---------------------------------------------------------------

    tool_result: dict
    response: str
    success: bool


# -------------------------------------------------------------------
# HELPERS
# -------------------------------------------------------------------


def extract_uuid_from_message(
    message: str,
) -> str | None:
    """
    Extract an internal order UUID directly from
    the customer's message.

    This is only a deterministic fallback.
    Customer-facing order numbers are preferred.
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


def extract_order_number_from_message(
    message: str,
) -> int | None:

    patterns = [
        r"\border\s+number\s*#?\s*([0-9]+)\b",
        r"\border\s*#\s*([0-9]+)\b",
        r"\border\s+([0-9]+)\b",
        r"\bORD[- ]?([0-9]+)\b",
        r"#([0-9]+)\b",
    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            message,
            flags=re.IGNORECASE,
        )

        if match:

            return normalize_order_number(
                match.group(1)
            )

    return None


def get_order_reference(
    state: CopilotState,
) -> str | None:
    """
    Determine the business reference that should be
    passed to the tool layer.

    Priority:
        1. Customer-facing order number
        2. Internal UUID
    """

    order_number = state.get("order_number")
    order_id = state.get("order_id")

    if order_number is not None:
        return str(order_number)

    return order_id


# -------------------------------------------------------------------
# NODE 1
# INTENT ANALYSIS
# -------------------------------------------------------------------


async def analyze_intent_node(
    state: CopilotState,
) -> dict:
    """
    Analyze the latest customer message using:

    - recent conversation history
    - customer/business context
    """

    analysis = await analyze_customer_message(
        message=state["message"],
        conversation_history=state.get(
            "conversation_history",
            [],
        ),
        customer_context=state.get(
            "conversation_context",
        ),
    )

    return {
        "analysis": analysis,
        "intent": analysis.primary_intent.value,
    }


# -------------------------------------------------------------------
# NODE 2
# ROUTING
# -------------------------------------------------------------------


def route_request_node(
    state: CopilotState,
) -> dict:
    """
    Determine the application-level route.

    The important design decision here is:

    ACTION requests go to action_node first.

    action_node determines whether the action is:
        - low risk
        - approval required
        - denied

    Approval creation is handled separately by
    safety_review_node.
    """

    analysis = state["analysis"]

    route = determine_route(analysis)

    return {
        "route": route,
        "intent": analysis.primary_intent.value,
    }


# -------------------------------------------------------------------
# ROUTING DECISION AFTER route_request_node
# -------------------------------------------------------------------


def route_after_request(
    state: CopilotState,
) -> str:
    """
    Decide which node should execute after initial routing.

    Business actions must pass through action_node first,
    even when the router initially classifies the request
    as safety_review.

    This guarantees that:
        - action is determined
        - order identifiers are extracted
        - required parameters are validated

    before safety_review_node runs.
    """

    route = state.get("route")

    if route == "action":
        return "action"

    if route == "knowledge":
        return "knowledge"

    if route == "human_escalation":
        return "human_escalation"

    if route == "clarification":
        return "clarification"

    if route == "multi_intent":
        return "multi_intent"

    # IMPORTANT:
    #
    # Do NOT go directly to safety_review.
    #
    # First determine the actual business action.
    if route == "safety_review":
        return "action"

    return "fallback"

# -------------------------------------------------------------------
# NODE 3
# KNOWLEDGE / RAG
# -------------------------------------------------------------------


async def knowledge_node(
    state: CopilotState,
) -> dict:
    """
    Retrieve relevant knowledge and generate
    a grounded response.
    """

    message = state["message"]

    async with SessionLocal() as db:

        retrieved_chunks = await search_knowledge(
            db=db,
            query=message,
            top_k=3,
        )

    response = await generate_rag_response(
        customer_message=message,
        retrieved_chunks=retrieved_chunks,
    )

    return {
        "success": True,
        "route": "knowledge",
        "response": response,
    }


# -------------------------------------------------------------------
# NODE 4
# ACTION
# -------------------------------------------------------------------


async def action_node(
    state: CopilotState,
) -> dict:

    def reject(message, route="fallback"):

        return {
            "success": False,
            "route": route,
            "action": None,
            "order_id": None,
            "order_number": None,
            "approval_required": False,
            "approval_id": None,
            "agent_action_id": None,
            "tool_result": {},
            "response": message,
        }

    analysis = state["analysis"]

    action = determine_action(analysis)

    if (
        action not in {
            "get_order_status",
            "cancel_order",
        }
        or get_tool(action) is None
    ):

        return reject(
            "That operation is not currently supported."
        )

    customer_id = normalize_uuid(
        state.get("customer_id")
    )

    conversation_id = normalize_uuid(
        state.get("conversation_id")
    )

    if customer_id is None or conversation_id is None:

        return reject(
            "Verified customer information is required."
        )

    safety = evaluate_action(action)

    if safety.decision not in {
        ActionDecision.ALLOW,
        ActionDecision.REQUIRE_APPROVAL,
    }:

        return reject(
            "The requested operation is not permitted."
        )

    order_number = analysis.entities.order_number
    order_id = analysis.entities.order_id

    references = inspect_order_references(
        state["message"]
    )

    if not references["valid"]:

        return reject(
            "Please provide one valid order reference.",
            "clarification",
        )

    explicit_number = references["order_number"]

    explicit_id = references["order_id"]

    # Cancellation references inferred from history
    # must match a recognized recent user reference.

    if (
        action == "cancel_order"
        and explicit_number is None
        and explicit_id is None
        and state.get("conversation_history")
    ):

        previous = resolve_history_reference(
            state["conversation_history"]
        )

        if previous is None:

            return reject(
                "Please provide your order number.",
                "clarification",
            )

        explicit_number = previous["order_number"]

        explicit_id = previous["order_id"]

    if order_number is not None:

        order_number = normalize_order_number(
            order_number
        )

        if order_number is None:

            return reject(
                "Please provide a valid order number.",
                "clarification",
            )

    if order_id is not None:

        order_id = normalize_uuid(order_id)

        if order_id is None:

            return reject(
                "Please provide a valid order reference.",
                "clarification",
            )

    if explicit_number is not None:

        if (
            order_number is not None
            and order_number != explicit_number
        ):

            return reject(
                "Please clarify which order you mean.",
                "clarification",
            )

        order_number = explicit_number

    if explicit_id is not None:

        explicit_uuid = normalize_uuid(explicit_id)

        if (
            order_id is not None
            and order_id != explicit_uuid
        ):

            return reject(
                "Please clarify which order you mean.",
                "clarification",
            )

        order_id = explicit_uuid

    if order_number is None and order_id is None:

        return reject(
            "Please provide your order number.",
            "clarification",
        )

    async with SessionLocal() as db:

        if not await owns_conversation(
            db,
            conversation_id=conversation_id,
            customer_id=customer_id,
        ):

            return reject(
                "Unable to process this conversation."
            )

        order = await resolve_owned_order(
            db,
            customer_id=customer_id,
            order_number=order_number,
            order_id=order_id,
        )

        if order is None:

            return reject(
                "No matching order was found."
            )

        # Replace proposed references with canonical
        # identifiers obtained from the database.

        verified_order_id = str(order.id)
        verified_order_number = order.order_number

        if (
            safety.decision
            == ActionDecision.REQUIRE_APPROVAL
        ):

            if action != "cancel_order":

                return reject(
                    "That operation is not supported."
                )

            if order.status not in {
                "pending",
                "confirmed",
                "processing",
            }:

                return reject(
                    "This order cannot currently be cancelled."
                )

            return {
                "success": False,
                "action": action,
                "order_id": verified_order_id,
                "order_number": verified_order_number,
                "route": "safety_review",
                "approval_required": True,
                "response": (
                    "Your request requires human approval."
                ),
            }

        tool_result = await execute_tool(
            db=db,
            action=action,
            order_id=verified_order_id,
            customer_id=str(customer_id),
        )

    safe_result = public_tool_result(
        action,
        tool_result,
    )

    if not safe_result or not safe_result.get("success"):

        return reject(
            "Unable to retrieve a matching order."
        )

    response = await generate_action_response(
        customer_message=state["message"],
        tool_result=safe_result,
    )

    return {
        "success": True,
        "action": action,
        "order_id": verified_order_id,
        "order_number": verified_order_number,
        "tool_result": safe_result,
        "response": response,
        "route": "action",
        "approval_required": False,
    }


# -------------------------------------------------------------------
# NODE 5
# PERSISTENT SAFETY REVIEW
# -------------------------------------------------------------------


async def safety_review_node(
    state: CopilotState,
) -> dict:

    def reject(message):

        return {
            "success": False,
            "route": "fallback",
            "action": None,
            "order_id": None,
            "order_number": None,
            "approval_required": False,
            "approval_id": None,
            "agent_action_id": None,
            "tool_result": {},
            "response": message,
        }

    action = state.get("action")

    if (
        action != "cancel_order"
        or get_tool(action) is None
        or state.get("approval_required") is not True
    ):

        return reject(
            "The requested operation is not supported."
        )

    customer_id = normalize_uuid(
        state.get("customer_id")
    )

    conversation_id = normalize_uuid(
        state.get("conversation_id")
    )

    if customer_id is None or conversation_id is None:

        return reject(
            "Verified customer information is required."
        )

    safety = evaluate_action(action)

    if (
        safety.decision
        != ActionDecision.REQUIRE_APPROVAL
    ):

        return reject(
            "The requested operation cannot be authorized."
        )

    order_id = state.get("order_id")

    order_number = state.get("order_number")

    # The action node must supply both canonical references.

    if order_id is None or order_number is None:

        return reject(
            "Verified order information is required."
        )

    async with SessionLocal() as db:

        if not await owns_conversation(
            db,
            conversation_id=conversation_id,
            customer_id=customer_id,
        ):

            return reject(
                "Unable to process this conversation."
            )

        order = await resolve_owned_order(
            db,
            customer_id=customer_id,
            order_number=order_number,
            order_id=order_id,
        )

        if order is None:

            return reject(
                "No matching order was found."
            )

        if order.status not in {
            "pending",
            "confirmed",
            "processing",
        }:

            return reject(
                "This order cannot currently be cancelled."
            )

        verified_order_id = str(order.id)
        verified_order_number = order.order_number

    created = await create_pending_order_approval(
        customer_id=customer_id,
        conversation_id=conversation_id,
        action=action,
        order_id=verified_order_id,
        order_number=verified_order_number,
    )

    if created is None:

        return reject(
            "The requested order operation is unavailable."
        )

    return {
        "success": False,
        "route": "human_approval",
        "action": action,
        "order_id": verified_order_id,
        "order_number": verified_order_number,
        "approval_required": True,
        "approval_id": created["approval_id"],
        "agent_action_id": created["agent_action_id"],
        "response": (
            "Your request requires human approval "
            "before it can be completed."
        ),
    }


# -------------------------------------------------------------------
# NODE 6
# CLARIFICATION
# -------------------------------------------------------------------


def clarification_node(
    state: CopilotState,
) -> dict:
    """
    Ask the customer for missing information.
    """

    return {
        "success": False,
        "route": "clarification",
        "approval_required": False,
        "response": (
            state.get(
                "response"
            )
            or
            "I need a little more information "
            "before I can continue."
        ),
    }


# -------------------------------------------------------------------
# NODE 7
# HUMAN ESCALATION
# -------------------------------------------------------------------


def human_escalation_node(
    state: CopilotState,
) -> dict:
    """
    Route the conversation to a human.

    This is separate from approval.

    Human escalation means:
        "A human should handle this conversation."

    Approval means:
        "A specific AI-requested action needs authorization."
    """

    return {
        "success": False,
        "route": "human_escalation",
        "approval_required": False,
        "response": (
            "I'll escalate this conversation to a "
            "human support representative."
        ),
    }


# -------------------------------------------------------------------
# NODE 8
# MULTI INTENT
# -------------------------------------------------------------------


def multi_intent_node(
    state: CopilotState,
) -> dict:
    """
    Conservative handling for multi-intent requests.

    We do not execute multiple business actions automatically
    until the individual intents can be safely separated.
    """

    return {
        "success": False,
        "route": "multi_intent",
        "approval_required": False,
        "response": (
            "Your request contains multiple actions. "
            "Please clarify which one you want me to "
            "handle first."
        ),
    }


# -------------------------------------------------------------------
# NODE 9
# FALLBACK
# -------------------------------------------------------------------


def fallback_node(
    state: CopilotState,
) -> dict:
    """
    Safe fallback for unsupported or unknown routes.
    """

    return {
        "success": False,
        "route": "fallback",
        "approval_required": False,
        "response": (
            state.get("response")
            or
            "I'm unable to safely process that request "
            "right now."
        ),
    }


# -------------------------------------------------------------------
# NODE 10
# UPDATE CONVERSATION / FINAL STATE
# -------------------------------------------------------------------


def update_conversation_node(
    state: CopilotState,
) -> dict:

    """Preserve the current invocation's final state."""

    return {}


# -------------------------------------------------------------------
# CONDITIONAL ROUTING AFTER ACTION NODE
# -------------------------------------------------------------------


def route_after_action(
    state: CopilotState,
) -> str:
    """
    Decide what happens after action_node.

    High-risk:
        action_node
            ↓
        safety_review

    Low-risk:
        action_node
            ↓
        update_conversation

    Clarification:
        action_node
            ↓
        update_conversation
    """

    route = state.get(
        "route"
    )

    if route == "safety_review":
        return "safety_review"

    return "update_conversation"


# -------------------------------------------------------------------
# CONDITIONAL ROUTING AFTER SAFETY REVIEW
# -------------------------------------------------------------------


def route_after_safety_review(
    state: CopilotState,
) -> str:
    """
    Safety review normally ends with update_conversation.

    If safety rejects the operation, it also ends there.

    No interrupt.
    No waiting node.
    """

    return "update_conversation"


# -------------------------------------------------------------------
# GRAPH BUILDER
# -------------------------------------------------------------------


def build_copilot_graph():
    """
    Build the LangGraph orchestration graph.

    Persistent approval architecture:

        START
          ↓
        analyze_intent
          ↓
        route_request
          ↓
        branch
          ↓
        action
          ↓
        safety_review
          ↓
        update_conversation
          ↓
        END

    The graph NEVER waits for human approval.

    PostgreSQL stores the approval state.
    """

    graph = StateGraph(
        CopilotState
    )

    # ---------------------------------------------------------------
    # Register nodes
    # ---------------------------------------------------------------

    graph.add_node(
        "analyze_intent",
        analyze_intent_node,
    )

    graph.add_node(
        "route_request",
        route_request_node,
    )

    graph.add_node(
        "knowledge",
        knowledge_node,
    )

    graph.add_node(
        "action",
        action_node,
    )

    graph.add_node(
        "safety_review",
        safety_review_node,
    )

    graph.add_node(
        "clarification",
        clarification_node,
    )

    graph.add_node(
        "human_escalation",
        human_escalation_node,
    )

    graph.add_node(
        "multi_intent",
        multi_intent_node,
    )

    graph.add_node(
        "fallback",
        fallback_node,
    )

    graph.add_node(
        "update_conversation",
        update_conversation_node,
    )

    # ---------------------------------------------------------------
    # Main flow
    # ---------------------------------------------------------------

    graph.add_edge(
        START,
        "analyze_intent",
    )

    graph.add_edge(
        "analyze_intent",
        "route_request",
    )

    # ---------------------------------------------------------------
    # Initial routing
    # ---------------------------------------------------------------

    graph.add_conditional_edges(
        "route_request",
        route_after_request,
        {
            "action": "action",
            "knowledge": "knowledge",
            "human_escalation": "human_escalation",
            "clarification": "clarification",
            "multi_intent": "multi_intent",
            "safety_review": "safety_review",
            "fallback": "fallback",
        },
    )

    # ---------------------------------------------------------------
    # Action routing
    # ---------------------------------------------------------------

    graph.add_conditional_edges(
        "action",
        route_after_action,
        {
            "safety_review": "safety_review",
            "update_conversation": "update_conversation",
        },
    )

    # ---------------------------------------------------------------
    # Safety review routing
    # ---------------------------------------------------------------

    graph.add_conditional_edges(
        "safety_review",
        route_after_safety_review,
        {
            "update_conversation": "update_conversation",
        },
    )

    # ---------------------------------------------------------------
    # Terminal branches
    # ---------------------------------------------------------------

    graph.add_edge(
        "knowledge",
        "update_conversation",
    )

    graph.add_edge(
        "clarification",
        "update_conversation",
    )

    graph.add_edge(
        "human_escalation",
        "update_conversation",
    )

    graph.add_edge(
        "multi_intent",
        "update_conversation",
    )

    graph.add_edge(
        "fallback",
        "update_conversation",
    )

    # ---------------------------------------------------------------
    # END
    # ---------------------------------------------------------------

    graph.add_edge(
        "update_conversation",
        END,
    )

    return graph


# -------------------------------------------------------------------
# COMPILE GRAPH
# -------------------------------------------------------------------

# Each invocation starts with fresh graph state.
# Durable conversation memory and approvals live in PostgreSQL.
copilot_graph = build_copilot_graph().compile()