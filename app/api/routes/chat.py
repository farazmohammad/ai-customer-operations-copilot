import logging

from fastapi import (
    APIRouter,
    HTTPException,
    Response,
)

from app.api.auth_dependencies.permissions import (
    CustomerUser,
)

from app.api.auth_dependencies.ownership import (
    resource_not_found_error,
)

from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
)

from app.services.copilot_service import (
    handle_customer_message,
)


from app.services.tool_input_security import (
    public_tool_result,
)


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/chat",
    tags=["Chat"],
)


@router.post(
    "",
    response_model=ChatResponse,
)
async def chat(
    request: ChatRequest,
    current_user: CustomerUser,
    response: Response,
):
    """
    Process an authenticated customer's message.
    """

    response.headers["Cache-Control"] = "no-store"

    try:

        result = await handle_customer_message(
            message=request.message,
            conversation_id=request.conversation_id,
            customer_id=current_user.customer_id,
            channel=request.channel,
        )

        return ChatResponse(
            success=result.get("success", False),
            conversation_id=result.get("conversation_id"),
            customer_id=result.get("customer_id"),
            route=result.get("route"),
            intent=result.get("intent"),
            action=result.get("action"),
            order_id=result.get("order_id"),
            response=result.get("response", ""),
            tool_result=public_tool_result(
                result.get("action"),
                result.get("tool_result"),
            ),
            approval_required=result.get(
                "approval_required", False
            ),
            approval_id=result.get("approval_id"),
            agent_action_id=result.get("agent_action_id"),
        )

    except (ValueError, PermissionError):

        raise resource_not_found_error() from None

    except Exception as exc:

        # Do not expose messages, SQL parameters, tokens,
        # model responses, or internal exception details.

        logger.error(
            "Copilot request failed: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to process the request.",
            headers={
                "Cache-Control": "no-store",
            },
        ) from None
