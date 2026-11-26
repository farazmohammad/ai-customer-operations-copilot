import re
from typing import TypedDict
from uuid import UUID

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.core.security import ActionDecision
from app.database.session import SessionLocal
from app.schemas.agent import AgentAnalysis

from app.services.agent_action_service import create_agent_action
from app.services.approval_service import create_approval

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
    """
    Deterministic fallback for customer-facing order numbers.

    Examples:
        order 1001
        order number 1001
        #1001
    """

    patterns = [
        r"\border\s+number\s*#?\s*(\d+)\b",
        r"\border\s*#\s*(\d+)\b",
        r"\border\s+(\d+)\b",
    ]

    for pattern in patterns:
        match = re.search(
            pattern,
            message,
            flags=re.IGNORECASE,
        )

        if match:
            return int(match.group(1))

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
    """
    Determine the business action.

    Responsibilities:

    1. Determine action.
    2. Resolve order identifiers.
    3. Validate required parameters.
    4. Evaluate safety.
    5. Route high-risk actions to safety_review_node.
    6. Execute low-risk actions through execute_tool().

    IMPORTANT:

    This node does NOT create Approval records.

    Persistent approval creation belongs to
    safety_review_node.
    """

    analysis = state["analysis"]

    # ---------------------------------------------------------------
    # 1. Determine application action
    # ---------------------------------------------------------------

    action = determine_action(
        analysis
    )

    if action is None:
        return {
            "success": False,
            "action": None,
            "route": "fallback",
            "response": (
                "I understand your request, but that operation "
                "is not currently supported."
            ),
        }

    # ---------------------------------------------------------------
    # 2. Resolve order identifiers from LLM analysis
    # ---------------------------------------------------------------

    order_number = analysis.entities.order_number
    order_id = analysis.entities.order_id

    # ---------------------------------------------------------------
    # 3. Deterministic fallbacks
    # ---------------------------------------------------------------

    if order_number is None:
        order_number = extract_order_number_from_message(
            state["message"]
        )

    if not order_id:
        order_id = extract_uuid_from_message(
            state["message"]
        )

    # ---------------------------------------------------------------
    # 4. Determine usable business reference
    # ---------------------------------------------------------------

    if order_number is not None:
        order_reference = str(order_number)
    else:
        order_reference = order_id

    # ---------------------------------------------------------------
    # DEBUG
    # ---------------------------------------------------------------

    print(
        "DEBUG MESSAGE:",
        state["message"],
    )

    print(
        "DEBUG ORDER NUMBER:",
        order_number,
    )

    print(
        "DEBUG ORDER UUID:",
        order_id,
    )

    print(
        "DEBUG ORDER REFERENCE:",
        order_reference,
    )

    # ---------------------------------------------------------------
    # 5. Get verified customer ID
    # ---------------------------------------------------------------

    customer_id = state.get(
        "customer_id"
    )

    if not customer_id:
        return {
            "success": False,
            "action": action,
            "order_id": order_id,
            "order_number": order_number,
            "route": "clarification",
            "response": (
                "I need verified customer information before "
                "I can continue with this request."
            ),
        }

    # ---------------------------------------------------------------
    # 6. Validate order-related actions
    # ---------------------------------------------------------------

    order_actions = {
        "get_order_status",
        "cancel_order",
        "update_order",
        "return_order",
        "issue_refund",
    }

    if (
        action in order_actions
        and not order_reference
    ):
        return {
            "success": False,
            "action": action,
            "order_id": order_id,
            "order_number": order_number,
            "route": "clarification",
            "response": (
                "Please provide your order number so I can "
                "continue with your request."
            ),
        }

    # ---------------------------------------------------------------
    # 7. Safety evaluation
    # ---------------------------------------------------------------

    safety = evaluate_action(
        action
    )

    print(
        "DEBUG SAFETY DECISION:",
        safety.decision,
    )

    print(
        "DEBUG SAFETY RISK:",
        safety.risk_level,
    )

    # ---------------------------------------------------------------
    # 8. Explicit deny
    # ---------------------------------------------------------------

    if safety.decision == ActionDecision.DENY:

        return {
            "success": False,
            "action": action,
            "order_id": order_id,
            "order_number": order_number,
            "route": "fallback",
            "approval_required": False,
            "response": (
                "I cannot perform that operation."
            ),
        }

    # ---------------------------------------------------------------
    # 9. Approval required
    # ---------------------------------------------------------------

    if (
        safety.decision
        == ActionDecision.REQUIRE_APPROVAL
    ):
        """
        IMPORTANT:

        Do NOT create Approval here.

        Instead, return the information required by
        safety_review_node.

        safety_review_node will persist:

            AgentAction
            Approval

        in PostgreSQL.
        """

        return {
            "success": False,
            "action": action,
            "order_id": order_id,
            "order_number": order_number,
            "route": "safety_review",
            "approval_required": True,
            "response": (
                "Your request requires human approval "
                "before it can be completed."
            ),
        }

    # ---------------------------------------------------------------
    # 10. LOW-RISK TOOL EXECUTION
    # ---------------------------------------------------------------

    async with SessionLocal() as db:

        tool_result = await execute_tool(
            db=db,
            action=action,
            order_id=order_reference,
            customer_id=customer_id,
        )

    # ---------------------------------------------------------------
    # 11. Generate customer response
    # ---------------------------------------------------------------

    response = await generate_action_response(
        customer_message=state["message"],
        tool_result=tool_result,
    )

    return {
        "success": tool_result.get(
            "success",
            False,
        ),
        "action": action,
        "order_id": order_id,
        "order_number": order_number,
        "tool_result": tool_result,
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
    """
    Persistent human-approval workflow.

    This node assumes that action_node has already:

        - determined the action
        - resolved order identifiers
        - validated required parameters
        - confirmed that the action requires approval

    This node then:

        1. Re-evaluates safety.
        2. Creates AgentAction in PostgreSQL.
        3. Creates Approval in PostgreSQL.
        4. Stores both UUIDs in graph state.
        5. Ends the graph.

    The graph does NOT wait for human approval.
    """

    print(
        "\n=============================="
    )

    print(
        "DEBUG: SAFETY REVIEW NODE"
    )

    print(
        "ACTION:",
        state.get("action"),
    )

    print(
        "ORDER ID:",
        state.get("order_id"),
    )

    print(
        "ORDER NUMBER:",
        state.get("order_number"),
    )

    print(
        "CUSTOMER ID:",
        state.get("customer_id"),
    )

    print(
        "==============================\n"
    )

    # ---------------------------------------------------------------
    # 1. Get action
    # ---------------------------------------------------------------

    action = state.get(
        "action"
    )

    if not action:

        return {
            "success": False,
            "route": "clarification",
            "approval_required": False,
            "response": (
                "I could not determine which action "
                "requires approval."
            ),
        }

    # ---------------------------------------------------------------
    # 2. Conversation ID
    # ---------------------------------------------------------------

    conversation_id = state.get(
        "conversation_id"
    )

    if not conversation_id:

        return {
            "success": False,
            "route": "fallback",
            "approval_required": False,
            "response": (
                "I could not identify the conversation "
                "for this approval request."
            ),
        }

    try:

        conversation_uuid = UUID(
            conversation_id
        )

    except ValueError:

        return {
            "success": False,
            "route": "fallback",
            "approval_required": False,
            "response": (
                "The conversation identifier is invalid."
            ),
        }

    # ---------------------------------------------------------------
    # 3. Get business identifiers
    # ---------------------------------------------------------------

    order_id = state.get(
        "order_id"
    )

    order_number = state.get(
        "order_number"
    )

    customer_id = state.get(
        "customer_id"
    )

    # ---------------------------------------------------------------
    # 4. Safety evaluation
    # ---------------------------------------------------------------

    safety = evaluate_action(
        action
    )

    print(
        "DEBUG SAFETY REVIEW DECISION:",
        safety.decision,
    )

    print(
        "DEBUG SAFETY REVIEW RISK:",
        safety.risk_level,
    )

    print(
        "DEBUG SAFETY REVIEW REASON:",
        safety.reason,
    )

    # ---------------------------------------------------------------
    # 5. DENY
    # ---------------------------------------------------------------

    if safety.decision == ActionDecision.DENY:

        return {
            "success": False,
            "route": "fallback",
            "action": action,
            "order_id": order_id,
            "order_number": order_number,
            "approval_required": False,
            "response": (
                "The requested operation is not permitted."
            ),
        }

    # ---------------------------------------------------------------
    # 6. Safety must actually require approval
    # ---------------------------------------------------------------

    if (
        safety.decision
        != ActionDecision.REQUIRE_APPROVAL
    ):

        return {
            "success": False,
            "route": "action",
            "action": action,
            "order_id": order_id,
            "order_number": order_number,
            "approval_required": False,
            "response": (
                "This operation no longer requires "
                "human approval."
            ),
        }

    # ---------------------------------------------------------------
    # 7. Create AgentAction
    # ---------------------------------------------------------------

    print(
        "DEBUG: Creating AgentAction..."
    )

    agent_action = await create_agent_action(
        conversation_id=conversation_uuid,
        action_type=action,
        risk_level=safety.risk_level.value,
        input_data={
            "customer_id": customer_id,
            "order_id": order_id,
            "order_number": order_number,
            "reason": safety.reason,
        },
    )

    print(
        "DEBUG AGENT ACTION ID:",
        agent_action.id,
    )

    # ---------------------------------------------------------------
    # 8. Create Approval
    # ---------------------------------------------------------------

    print(
        "DEBUG: Creating Approval..."
    )

    approval = await create_approval(
        agent_action_id=agent_action.id,
        reason=safety.reason,
    )

    print(
        "DEBUG APPROVAL ID:",
        approval.id,
    )

    # ---------------------------------------------------------------
    # 9. Return persistent approval information
    # ---------------------------------------------------------------

    return {
        "success": False,
        "route": "human_approval",

        "action": action,

        "order_id": order_id,

        "order_number": order_number,

        "approval_required": True,

        "approval_id": str(
            approval.id
        ),

        "agent_action_id": str(
            agent_action.id
        ),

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
    """
    Final graph node.

    IMPORTANT:

    This node intentionally returns an empty dictionary.

    It must NOT reconstruct or overwrite graph state.

    This prevents approval_id / agent_action_id from
    accidentally being lost before the graph result is
    returned to copilot_service.py.
    """

    print(
        "\n=============================="
    )

    print(
        "DEBUG: FINAL GRAPH STATE"
    )

    print(
        "ROUTE:",
        state.get("route"),
    )

    print(
        "ACTION:",
        state.get("action"),
    )

    print(
        "APPROVAL REQUIRED:",
        state.get("approval_required"),
    )

    print(
        "APPROVAL ID:",
        state.get("approval_id"),
    )

    print(
        "AGENT ACTION ID:",
        state.get("agent_action_id"),
    )

    print(
        "ORDER NUMBER:",
        state.get("order_number"),
    )

    print(
        "==============================\n"
    )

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

memory = MemorySaver()

copilot_graph = build_copilot_graph().compile(
    checkpointer=memory
)