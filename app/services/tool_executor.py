import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import ActionDecision
from app.services.approval_service import get_locked_approval_context
from app.services.execution_receipt_service import get_execution_receipt
from app.services.execution_token_service import verify_execution_token
from app.services.safety_service import evaluate_action
from app.services.tool_registry import get_tool

logger = logging.getLogger(__name__)


def _parse_input_data(value: Any) -> dict | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _normalize_order_reference(value: Any) -> tuple | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.startswith('#'):
        text = text[1:].strip()
    if text.isascii() and text.isdigit():
        if len(text) > 10:
            return None
        number = int(text)
        return ('order_number', number) if 1 <= number <= 2147483647 else None
    normalized = _normalize_uuid(text)
    return ('uuid', normalized) if normalized is not None else None


def _failure(error: str, message: str, **extra) -> dict[str, Any]:
    return {'success': False, 'error': error, 'message': message, **extra}


def _unknown() -> dict[str, Any]:
    return _failure('execution_outcome_unknown',
                    'The execution outcome requires verification.',
                    execution_status='unknown')


async def _validate_locked_context(db, approval_id, action, order_id, customer_id):
    """Return locked records and claim, or a sanitized validation error."""
    context = await get_locked_approval_context(db, approval_id)
    if context is None:
        return _failure('approval_not_found', 'The approval record was not found.')
    approval, agent_action = context
    if approval.status != 'approved':
        return _failure('approval_not_granted', 'The action has not been approved.')
    if approval.agent_action_id != agent_action.id or agent_action.action_type != action:
        return _failure('approval_action_mismatch', 'The approval does not authorize this action.')
    if agent_action.status != 'executing':
        return _failure('action_not_claimed', 'The action has not been claimed or has already been resolved.')
    claim = _parse_input_data(agent_action.result_data)
    if (claim is None or claim.get('execution_status') != 'claimed'
            or _normalize_uuid(claim.get('approval_id')) != approval.id
            or agent_action.completed_at is not None
            or not approval.approved_by or approval.resolved_at is None
            or claim.get('approved_by') != approval.approved_by
            or claim.get('original_approval_reason') != approval.reason):
        return _failure('invalid_execution_claim', 'The saved execution claim could not be verified.', execution_status='unknown')
    parameters = _parse_input_data(agent_action.input_data)
    if parameters is None:
        return _failure('invalid_approved_input', 'The saved approval parameters are invalid.')
    approved_customer = _normalize_uuid(parameters.get('customer_id'))
    if approved_customer is None or approved_customer != _normalize_uuid(customer_id):
        return _failure('approval_customer_mismatch', 'The customer does not match the approved operation.')
    reference = parameters.get('order_number')
    if reference is None:
        reference = parameters.get('order_id')
    approved_order = _normalize_order_reference(reference)
    if approved_order is None or approved_order != _normalize_order_reference(order_id):
        return _failure('approval_order_mismatch', 'The order does not match the approved operation.')
    return approval, agent_action, claim


async def _execute_approved_tool(db, tool, action, order_id, customer_id,
                                 approval_id, execution_token):
    if not approval_id:
        return _failure('approval_required', 'This action requires an approved human authorization.')
    approval_uuid = _normalize_uuid(approval_id)
    if approval_uuid is None:
        return _failure('invalid_approval_id', 'The approval ID is invalid.')
    if db.in_transaction():
        return _failure('transaction_already_active', 'Protected execution requires a dedicated transaction.', execution_status='unknown')
    if action != 'cancel_order':
        return _failure('unsupported_protected_action', 'This protected action is not supported.')

    try:
        # Phase 1: permanently consume the token before any business mutation.
        await db.begin()
        context = await _validate_locked_context(db, approval_uuid, action, order_id, customer_id)
        if isinstance(context, dict):
            return context
        approval, agent_action, claim = context
        if claim.get('execution_token_consumed_at') is not None:
            return _failure('execution_token_consumed', 'The execution authorization has already been used.', execution_status='unknown')
        if not execution_token:
            return _failure('execution_token_required', 'A fresh execution authorization is required.', execution_status='unknown')
        if not verify_execution_token(execution_token, claim.get('execution_token_hash')):
            return _failure('invalid_execution_token', 'The execution authorization is invalid.', execution_status='unknown')
        action_id = agent_action.id
        if await get_execution_receipt(db, action_id) is not None:
            return _unknown()
        consumed_at = datetime.now(timezone.utc).isoformat()
        claim.pop('execution_token_hash', None)
        claim['execution_token_consumed_at'] = consumed_at
        agent_action.result_data = json.dumps(claim, default=str)
        await db.commit()

        # Phase 2: only this successful consumer may proceed to execution.
        # Reacquire locks and check the persisted claim again.
        await db.begin()
        context = await _validate_locked_context(db, approval_uuid, action, order_id, customer_id)
        if isinstance(context, dict):
            return _unknown()
        approval, agent_action, current_claim = context
        if (agent_action.id != action_id or current_claim != claim
                or current_claim.get('execution_token_consumed_at') != consumed_at
                or current_claim.get('execution_token_hash') is not None
                or evaluate_action(action).decision != ActionDecision.REQUIRE_APPROVAL):
            return _unknown()
        if await get_execution_receipt(db, action_id) is not None:
            return _unknown()
        result = await tool.handler(db=db, order_id=order_id, customer_id=customer_id,
                                    agent_action_id=action_id, approval_id=approval_uuid)
        if not isinstance(result, dict) or type(result.get('success')) is not bool:
            return _unknown()
        if result['success'] is not True:
            return result
        await db.commit()
        return result
    except Exception:
        logger.exception('Protected execution could not be confirmed for action %s.', action)
        return _unknown()
    finally:
        if db.in_transaction():
            await db.rollback()


async def execute_tool(db: AsyncSession, action: str, order_id: str | None = None,
                       customer_id: str | None = None, approval_id: str | None = None,
                       *, execution_token: str | None = None) -> dict[str, Any]:
    tool = get_tool(action)
    if tool is None:
        return _failure('unknown_action', f"Action '{action}' is not registered.")
    safety = evaluate_action(action)
    if safety.decision == ActionDecision.DENY:
        return _failure('action_denied', safety.reason, risk_level=safety.risk_level.value)
    parameters = {'order_id': order_id, 'customer_id': customer_id}
    missing = [p for p in tool.required_parameters if parameters.get(p) is None or parameters.get(p) == '']
    if missing:
        return _failure('missing_parameters', 'Required parameters are missing.', missing_parameters=missing)
    if safety.decision == ActionDecision.REQUIRE_APPROVAL:
        return await _execute_approved_tool(db, tool, action, order_id, customer_id, approval_id, execution_token)
    if safety.decision != ActionDecision.ALLOW:
        return _failure('invalid_safety_decision', 'The operation could not be authorized.')
    try:
        result = await tool.handler(db=db, order_id=order_id, customer_id=customer_id)
        if not isinstance(result, dict):
            return _failure('invalid_tool_result', 'The business operation returned an invalid result.')
        return result
    except Exception:
        logger.exception('Tool execution failed for action %s.', action)
        return _failure('tool_execution_failed', 'The business operation could not be completed.')
