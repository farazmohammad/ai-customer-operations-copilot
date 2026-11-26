import asyncio
import json
from datetime import datetime, timezone

from sqlalchemy import select

from app.database.models.agent_action import AgentAction
from app.database.session import SessionLocal


STALE_AFTER_MINUTES = 15


def parse_execution_start(result_data):
    """Read the execution timestamp from stored audit JSON."""
    if not result_data:
        return None

    try:
        data = (
            result_data
            if isinstance(result_data, dict)
            else json.loads(result_data)
        )
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(data, dict):
        return None

    value = data.get("execution_started_at")
    if not isinstance(value, str):
        return None

    try:
        started_at = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except ValueError:
        return None

    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)

    return started_at


async def main():
    async with SessionLocal() as db:
        result = await db.execute(
            select(AgentAction)
            .where(AgentAction.status == "executing")
            .order_by(AgentAction.created_at.asc())
        )
        actions = list(result.scalars().all())

    print(f"Actions currently marked executing: {len(actions)}")

    now = datetime.now(timezone.utc)

    for action in actions:
        started_at = parse_execution_start(action.result_data)

        print("-" * 60)
        print(f"Action ID: {action.id}")
        print(f"Action type: {action.action_type}")

        if started_at is None:
            print("Classification: MISSING OR INVALID EXECUTION TIMESTAMP")
            print("Next step: inspect manually")
            continue

        age_minutes = (now - started_at).total_seconds() / 60

        print(f"Execution started: {started_at.isoformat()}")
        print(f"Elapsed minutes: {age_minutes:.1f}")

        if age_minutes >= STALE_AFTER_MINUTES:
            print("Classification: REVIEW CANDIDATE")
            print("Next step: verify the operation's actual outcome")
        else:
            print("Classification: RECENT EXECUTION")
            print("Next step: do not retry automatically")


if __name__ == "__main__":
    asyncio.run(main())
