from enum import Enum

from pydantic import BaseModel, Field


# ================================================================
# REQUEST TYPE
# ================================================================

class RequestType(str, Enum):
    INFORMATION = "information"
    RAG = "rag"
    ACTION = "action"
    MULTI_INTENT = "multi_intent"
    AMBIGUOUS = "ambiguous"
    SENSITIVE = "sensitive"
    ESCALATION = "escalation"


# ================================================================
# CUSTOMER INTENT
# ================================================================

class Intent(str, Enum):
    PRODUCT_INFORMATION = "product_information"
    ACCOUNT_MANAGEMENT = "account_management"

    ORDER_STATUS = "order_status"
    ORDER_CANCELLATION = "order_cancellation"
    ORDER_MODIFICATION = "order_modification"

    SHIPPING_DELIVERY = "shipping_delivery"

    RETURN_REQUEST = "return_request"
    REFUND_REQUEST = "refund_request"

    PAYMENT_BILLING = "payment_billing"

    SUBSCRIPTION_MANAGEMENT = "subscription_management"

    TECHNICAL_SUPPORT = "technical_support"

    COMPLAINT = "complaint"

    SALES_INQUIRY = "sales_inquiry"
    LEAD_QUALIFICATION = "lead_qualification"

    FOLLOW_UP_AUTOMATION = "follow_up_automation"

    BUSINESS_INFORMATION = "business_information"

    PRIVACY_REQUEST = "privacy_request"
    SECURITY_SENSITIVE = "security_sensitive"

    CONFIRMATION = "confirmation"
    ACTION_VERIFICATION = "action_verification"

    HUMAN_ESCALATION = "human_escalation"

    UNKNOWN = "unknown"


# ================================================================
# CUSTOMER ENTITIES
# ================================================================

class CustomerEntities(BaseModel):
    """
    Structured entities extracted from the customer's message.

    Important distinction:

    order_number:
        Customer-facing order reference.
        Examples: 4832, 1001, ORD-4832

    order_id:
        Internal database identifier.
        Usually a UUID.
    """

    # ------------------------------------------------------------
    # Order identifiers
    # ------------------------------------------------------------

    order_number: str | None = Field(
        default=None,
        description=(
            "Customer-facing order number such as 4832, 1001, "
            "ORD-4832, or #4832. Do not place UUIDs here."
        ),
    )

    order_id: str | None = Field(
        default=None,
        description=(
            "Internal order identifier, usually a UUID, "
            "only when explicitly provided."
        ),
    )

    # ------------------------------------------------------------
    # Other identifiers
    # ------------------------------------------------------------

    customer_id: str | None = Field(
        default=None,
        description="Customer identifier if explicitly provided.",
    )

    ticket_id: str | None = Field(
        default=None,
        description="Support ticket identifier if explicitly provided.",
    )

    # ------------------------------------------------------------
    # General entities
    # ------------------------------------------------------------

    product: str | None = Field(
        default=None,
        description="Product mentioned by the customer.",
    )

    amount: float | None = Field(
        default=None,
        description="Monetary amount explicitly mentioned.",
    )

    currency: str | None = Field(
        default=None,
        description="Currency associated with the amount.",
    )

    email: str | None = Field(
        default=None,
        description="Email address explicitly provided.",
    )

    phone: str | None = Field(
        default=None,
        description="Phone number explicitly provided.",
    )

    company: str | None = Field(
        default=None,
        description="Company or organization mentioned.",
    )

    plan: str | None = Field(
        default=None,
        description="Subscription or service plan mentioned.",
    )

    date: str | None = Field(
        default=None,
        description="Date explicitly mentioned.",
    )

    time: str | None = Field(
        default=None,
        description="Time explicitly mentioned.",
    )


# ================================================================
# AGENT ANALYSIS
# ================================================================

class AgentAnalysis(BaseModel):
    """
    Structured analysis produced by the intent layer.

    This object describes what the customer wants.
    It does NOT authorize or execute business actions.
    """

    primary_intent: Intent = Field(
        default=Intent.UNKNOWN,
        description="Main intent of the customer's request.",
    )

    secondary_intents: list[Intent] = Field(
        default_factory=list,
        description="Additional intents detected in the request.",
    )

    request_type: RequestType = Field(
        default=RequestType.INFORMATION,
        description=(
            "High-level classification of the request: "
            "information, RAG, action, sensitive, escalation, etc."
        ),
    )

    action_required: bool = Field(
        default=False,
        description=(
            "True when the customer wants the system to perform "
            "an operation rather than only provide information."
        ),
    )

    escalation_required: bool = Field(
        default=False,
        description=(
            "True when the request should be transferred to "
            "a human support agent."
        ),
    )

    entities: CustomerEntities = Field(
        default_factory=CustomerEntities,
        description="Entities extracted from the request.",
    )

    missing_information: list[str] = Field(
        default_factory=list,
        description=(
            "Information required to safely continue the request "
            "but not currently available."
        ),
    )

    requires_confirmation: bool = Field(
        default=False,
        description=(
            "True when the customer must explicitly confirm "
            "before a sensitive action can proceed."
        ),
    )