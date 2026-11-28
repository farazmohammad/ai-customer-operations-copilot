import argparse
import asyncio
import json

from collections import Counter

from app.database.session import SessionLocal, engine

from app.services.execution_recovery_service import (
    get_recovery_candidates,
    DEFAULT_RECOVERY_LIMIT,
    STALE_AFTER_MINUTES,
)


# ---------------------------------------------------------
# Display individual recovery assessment
# ---------------------------------------------------------

def display_assessment(assessment):

    print("-" * 65)

    print(f"Action ID: {assessment['action_id']}")
    print(f"Action type: {assessment['action_type']}")
    print(f"Action status: {assessment['action_status']}")

    print(
        f"Classification: "
        f"{assessment['classification'].upper()}"
    )

    print(
        f"Recommendation: "
        f"{assessment['recommendation'].upper()}"
    )

    print(f"Reason: {assessment['reason']}")

    evidence = assessment.get("evidence", {})

    if evidence:

        print("\nAvailable evidence:")

        for key, value in evidence.items():

            label = key.replace("_", " ").capitalize()

            print(f"  {label}: {value}")

    print(
        "\nAutomatic retry allowed:",
        assessment["automatic_retry_allowed"],
    )

    print(
        "Automatic resolution allowed:",
        assessment["automatic_resolution_allowed"],
    )


# ---------------------------------------------------------
# Display recovery summary
# ---------------------------------------------------------

def display_summary(assessments):

    classifications = Counter(
        assessment["classification"]
        for assessment in assessments
    )

    recommendations = Counter(
        assessment["recommendation"]
        for assessment in assessments
    )

    print("\n" + "=" * 65)
    print("RECOVERY ASSESSMENT SUMMARY")
    print("=" * 65)

    print(f"Actions assessed: {len(assessments)}")

    print("\nClassifications:")

    for classification, count in sorted(
        classifications.items()
    ):

        print(f"  {classification}: {count}")

    print("\nRecommendations:")

    for recommendation, count in sorted(
        recommendations.items()
    ):

        print(f"  {recommendation}: {count}")

    print("\nBusiness operations executed: 0")
    print("Database records modified: 0")
    print("Automatic retries performed: 0")

    print("=" * 65)


# ---------------------------------------------------------
# Main inspection workflow
# ---------------------------------------------------------

async def main(limit, json_output=False):

    try:

        async with SessionLocal() as db:

            assessments = await get_recovery_candidates(
                db=db,
                limit=limit,
            )

        # Machine-readable output

        if json_output:

            print(
                json.dumps(
                    {
                        "mode": "read_only",
                        "stale_after_minutes": STALE_AFTER_MINUTES,
                        "limit": limit,
                        "total_assessed": len(assessments),
                        "batch_limit_reached": (
                            len(assessments) == limit
                        ),
                        "assessments": assessments,
                    },
                    indent=2,
                    default=str,
                )
            )

            return

        # Human-readable output

        print("=" * 65)
        print("AI CUSTOMER OPERATIONS COPILOT")
        print("EXECUTION RECOVERY INSPECTOR")
        print("=" * 65)

        print("Mode: READ ONLY")

        print(
            f"Stale execution threshold: "
            f"{STALE_AFTER_MINUTES} minutes"
        )

        print(f"Maximum actions to assess: {limit}")
        print(f"Actions retrieved: {len(assessments)}")

        if not assessments:

            print("\nNo executing actions found.")

            print(
                "No interrupted execution candidates "
                "were identified."
            )

            return

        for assessment in assessments:

            display_assessment(assessment)

        display_summary(assessments)

        if len(assessments) == limit:

            print(
                "\nNOTICE: Batch limit reached. "
                "Additional executing actions may exist."
            )

    finally:

        await engine.dispose()


# ---------------------------------------------------------
# Command-line arguments
# ---------------------------------------------------------

def parse_arguments():

    parser = argparse.ArgumentParser(
        description=(
            "Inspect potentially interrupted agent actions "
            "without modifying business records."
        )
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_RECOVERY_LIMIT,
        help="Maximum number of actions to assess (1-500).",
    )

    parser.add_argument(
        "--json",
        action="store_true",
        help="Display assessments in JSON format.",
    )

    args = parser.parse_args()

    if not 1 <= args.limit <= 500:

        parser.error(
            "--limit must be between 1 and 500."
        )

    return args


if __name__ == "__main__":

    args = parse_arguments()

    asyncio.run(
        main(
            limit=args.limit,
            json_output=args.json,
        )
    )