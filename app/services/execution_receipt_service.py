import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.execution_receipt import ExecutionReceipt


async def create_execution_receipt(
    db: AsyncSession,
    agent_action_id: UUID,
    approval_id: UUID,
    action_type: str,
    customer_id: UUID,
    resource_id: UUID,
    result_data: dict,
) -> ExecutionReceipt:

    if result_data.get("success") is not True:
        raise ValueError(
            "Execution receipts require a successful operation."
        )

    receipt = ExecutionReceipt(
        agent_action_id=agent_action_id,
        approval_id=approval_id,
        action_type=action_type,
        customer_id=customer_id,
        resource_id=resource_id,
        result_data=json.dumps(
            result_data,
            default=str,
        ),
    )

    db.add(receipt)

    await db.flush()

    return receipt


async def get_execution_receipt(
    db: AsyncSession,
    agent_action_id: UUID,
) -> ExecutionReceipt | None:

    result = await db.execute(
        select(ExecutionReceipt).where(
            ExecutionReceipt.agent_action_id
            == agent_action_id
        )
    )

    return result.scalar_one_or_none()
