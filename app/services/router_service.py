from app.schemas.agent import (
    AgentAnalysis,
    Intent,
    RequestType,
)


# ================================================================
# ROUTE DETERMINATION
# ================================================================


def determine_route(
    analysis: AgentAnalysis,
) -> str:
    """
    Determine the next stage of the customer operations workflow.

    Important architecture:

    All requests that require a concrete business action
    are sent to `action`.

    The action node is responsible for:

        1. Determining the exact action.
        2. Resolving business identifiers.
        3. Validating required parameters.
        4. Evaluating safety.
        5. Sending high-risk operations to persistent
           human approval.
        6. Executing low-risk operations through the
           controlled tool executor.

    Therefore the router itself does NOT create or enforce
    action-level approval.
    """

    # ------------------------------------------------------------
    # 1. HUMAN ESCALATION
    # ------------------------------------------------------------

    if analysis.escalation_required:
        return "human_escalation"

    if analysis.primary_intent == Intent.HUMAN_ESCALATION:
        return "human_escalation"

    # ------------------------------------------------------------
    # 2. AMBIGUOUS REQUEST
    # ------------------------------------------------------------

    if analysis.request_type == RequestType.AMBIGUOUS:
        return "clarification"

    # ------------------------------------------------------------
    # 3. MULTI-INTENT
    #
    # Handle this before business action routing because we do not
    # want to execute several actions without separating them.
    # ------------------------------------------------------------

    if analysis.request_type == RequestType.MULTI_INTENT:
        return "multi_intent"

    # ------------------------------------------------------------
    # 4. BUSINESS ACTION
    #
    # THIS IS THE IMPORTANT FIX.
    #
    # Any request requiring a business action MUST go through
    # action_node().
    #
    # action_node() will perform the actual safety evaluation.
    # ------------------------------------------------------------

    if analysis.action_required:
        return "action"

    # ------------------------------------------------------------
    # 5. READ-ONLY BUSINESS ACTIONS
    #
    # These also use action_node(), because the action node is
    # responsible for controlled business-system access.
    # ------------------------------------------------------------

    if analysis.primary_intent in {
        Intent.ORDER_STATUS,
        Intent.SHIPPING_DELIVERY,
    }:
        return "action"

    # ------------------------------------------------------------
    # 6. SENSITIVE NON-ACTION REQUESTS
    #
    # No concrete business action exists, so there is nothing
    # meaningful for safety_review_node() to approve.
    #
    # Route these conservatively to human escalation.
    # ------------------------------------------------------------

    if analysis.request_type == RequestType.SENSITIVE:
        return "human_escalation"

    # ------------------------------------------------------------
    # 7. KNOWLEDGE / RAG
    # ------------------------------------------------------------

    if analysis.primary_intent in {
        Intent.PRODUCT_INFORMATION,
        Intent.BUSINESS_INFORMATION,
        Intent.PRIVACY_REQUEST,
        Intent.TECHNICAL_SUPPORT,
        Intent.RETURN_REQUEST,
        Intent.REFUND_REQUEST,
    }:
        return "knowledge"

    # ------------------------------------------------------------
    # 8. NORMAL INFORMATION
    # ------------------------------------------------------------

    if analysis.request_type in {
        RequestType.INFORMATION,
        RequestType.RAG,
    }:
        return "knowledge"

    # ------------------------------------------------------------
    # 9. FALLBACK
    # ------------------------------------------------------------

    return "knowledge"


# ================================================================
# ACTION DETERMINATION
# ================================================================


def determine_action(
    analysis: AgentAnalysis,
) -> str | None:
    """
    Map an intent to a business action/tool.

    This function ONLY identifies the required action.

    It does NOT:

        - execute the tool
        - modify the database
        - approve the action
        - bypass safety controls
    """

    action_map = {

        # --------------------------------------------------------
        # Read-only actions
        # --------------------------------------------------------

        Intent.ORDER_STATUS:
            "get_order_status",

        Intent.SHIPPING_DELIVERY:
            "get_order_status",

        # --------------------------------------------------------
        # High-risk actions
        # --------------------------------------------------------

        Intent.ORDER_CANCELLATION:
            "cancel_order",

        Intent.REFUND_REQUEST:
            "issue_refund",

        # --------------------------------------------------------
        # Medium-risk / future actions
        # --------------------------------------------------------

        Intent.ORDER_MODIFICATION:
            "update_order",

        Intent.ACCOUNT_MANAGEMENT:
            "update_customer",

        Intent.FOLLOW_UP_AUTOMATION:
            "schedule_callback",
    }

    return action_map.get(
        analysis.primary_intent
    )