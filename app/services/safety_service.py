from dataclasses import dataclass

from app.core.security import (
    ActionDecision,
    HIGH_RISK_ACTIONS,
    LOW_RISK_ACTIONS,
    MEDIUM_RISK_ACTIONS,
    RiskLevel,
)


@dataclass
class SafetyDecision:
    decision: ActionDecision
    risk_level: RiskLevel
    reason: str


def evaluate_action(action_type: str) -> SafetyDecision:
    if action_type in LOW_RISK_ACTIONS:
        return SafetyDecision(
            decision=ActionDecision.ALLOW,
            risk_level=RiskLevel.LOW,
            reason="Read-only action.",
        )

    if action_type in MEDIUM_RISK_ACTIONS:
        return SafetyDecision(
            decision=ActionDecision.REQUIRE_APPROVAL,
            risk_level=RiskLevel.MEDIUM,
            reason="Action modifies customer or communication data.",
        )

    if action_type in HIGH_RISK_ACTIONS:
        return SafetyDecision(
            decision=ActionDecision.REQUIRE_APPROVAL,
            risk_level=RiskLevel.HIGH,
            reason="High-impact business action requires human approval.",
        )

    return SafetyDecision(
        decision=ActionDecision.DENY,
        risk_level=RiskLevel.HIGH,
        reason="Unknown action is not allowed.",
    )