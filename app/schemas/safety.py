from pydantic import BaseModel


class SafetyCheckRequest(BaseModel):
    action_type: str


class SafetyCheckResponse(BaseModel):
    action_type: str
    decision: str
    risk_level: str
    reason: str