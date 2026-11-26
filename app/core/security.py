from enum import Enum


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ActionDecision(str, Enum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


HIGH_RISK_ACTIONS = {
    "issue_refund",
    "cancel_order",
    "delete_customer",
    "change_payment_method",
}


MEDIUM_RISK_ACTIONS = {
    "update_customer",
    "update_ticket",
    "schedule_callback",
    "send_message",
}


LOW_RISK_ACTIONS = {
    "get_customer",
    "get_order",
    "get_order_status",
    "get_customer_orders",
    "search_knowledge_base",
}