from fastapi import APIRouter

from app.schemas.safety import (
    SafetyCheckRequest,
    SafetyCheckResponse,
)
from app.services.safety_service import evaluate_action


router = APIRouter(
    prefix="/safety",
    tags=["Safety"],
)


@router.post(
    "/check",
    response_model=SafetyCheckResponse,
)
async def check_action_safety(
    request: SafetyCheckRequest,
):
    result = evaluate_action(
        request.action_type
    )

    return SafetyCheckResponse(
        action_type=request.action_type,
        decision=result.decision.value,
        risk_level=result.risk_level.value,
        reason=result.reason,
    )