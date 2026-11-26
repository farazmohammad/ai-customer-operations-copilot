from fastapi import APIRouter, HTTPException

from app.schemas.chat import ChatRequest, ChatResponse
from app.services.copilot_service import handle_customer_message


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
):
    """
    Process one customer message through the Copilot.
    """

    try:
        result = await handle_customer_message(
            message=request.message,
            conversation_id=request.conversation_id,
            customer_id=request.customer_id,
            channel=request.channel,
        )

        return ChatResponse(
            success=result.get(
                "success",
                False,
            ),
            conversation_id=result.get(
                "conversation_id"
            ),
            customer_id=result.get(
                "customer_id"
            ),
            route=result.get("route"),
            intent=result.get("intent"),
            action=result.get("action"),
            response=result.get(
                "response",
                "",
            ),
            tool_result=result.get(
                "tool_result"
            ),
            approval_required=result.get(
                "approval_required",
                False,
            ),
            approval_id=result.get(
                "approval_id"
            ),
            agent_action_id=result.get(
                "agent_action_id"
            ),
        )

    except ValueError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error),
        )

    except PermissionError as error:
        raise HTTPException(
            status_code=403,
            detail=str(error),
        )

    except Exception as exc:
        import traceback

        traceback.print_exc()

        raise HTTPException(
            status_code=500,
            detail=f"Copilot error: {type(exc).__name__}: {exc}",
        )