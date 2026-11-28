import argparse
import asyncio
import json
import logging

from collections import Counter
from uuid import UUID

from app.database.models import AgentAction

from app.database.session import SessionLocal, engine

from app.services.execution_recovery_service import (
    get_recovery_candidates,
    assess_interrupted_action,
)

from app.services.execution_reconciliation_service import (
    reconcile_interrupted_action,
)


# ---------------------------------------------------------
# Exit codes
# ---------------------------------------------------------

EXIT_SUCCESS = 0
EXIT_REJECTED = 1
EXIT_ERROR = 2
EXIT_UNKNOWN = 3


# ---------------------------------------------------------
# Argument validation
# ---------------------------------------------------------

def parse_uuid(value):

    try:
        return UUID(value)

    except (ValueError, TypeError, AttributeError):

        raise argparse.ArgumentTypeError(
            "A valid action UUID is required."
        )


def parse_limit(value):

    try:
        limit = int(value)

    except ValueError:

        raise argparse.ArgumentTypeError(
            "Limit must be an integer."
        )

    if not 1 <= limit <= 500:

        raise argparse.ArgumentTypeError(
            "Limit must be between 1 and 500."
        )

    return limit


# ---------------------------------------------------------
# Configure command-line arguments
# ---------------------------------------------------------

def build_parser():

    parser = argparse.ArgumentParser(
        description=(
            "Inspect interrupted executions and "
            "perform controlled reconciliation."
        )
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    # List interrupted actions.

    list_parser = subparsers.add_parser(
        "list",
        help="List interrupted execution candidates.",
    )

    list_parser.add_argument(
        "--limit",
        type=parse_limit,
        default=50,
    )

    # Inspect one action.

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="Inspect a specific agent action.",
    )

    inspect_parser.add_argument(
        "action_id",
        type=parse_uuid,
    )

    # Preview or apply reconciliation.

    reconcile_parser = subparsers.add_parser(
        "reconcile",
        help="Preview or apply controlled reconciliation.",
    )

    reconcile_parser.add_argument(
        "action_id",
        type=parse_uuid,
    )

    reconcile_parser.add_argument(
        "--operator",
        help="Identity of the reconciliation operator.",
    )

    reconcile_parser.add_argument(
        "--reason",
        help="Reason for performing reconciliation.",
    )

    reconcile_parser.add_argument(
        "--apply",
        action="store_true",
        help="Explicitly enable database modification.",
    )

    # Support JSON output for every command.

    for command_parser in (
        list_parser,
        inspect_parser,
        reconcile_parser,
    ):

        command_parser.add_argument(
            "--json",
            action="store_true",
            help="Return machine-readable JSON.",
        )

    return parser


# ---------------------------------------------------------
# Print command output
# ---------------------------------------------------------

def print_output(data, json_mode=False):

    if json_mode:

        print(
            json.dumps(
                data,
                indent=2,
                default=str,
            )
        )

        return

    print("\n" + "=" * 60)

    print(
        "MODE:",
        data.get("mode", "unknown"),
    )

    print("=" * 60)

    if "assessments" in data:

        print(
            "Total assessed:",
            data["total_assessed"],
        )

        print("\nClassification summary:")

        for classification, count in (
            data["summary"].items()
        ):

            print(
                f"  {classification}: {count}"
            )

        for assessment in data["assessments"]:

            print("-" * 60)

            print(
                "Action ID:",
                assessment["action_id"],
            )

            print(
                "Action type:",
                assessment["action_type"],
            )

            print(
                "Classification:",
                assessment["classification"],
            )

            print(
                "Recommendation:",
                assessment["recommendation"],
            )

            print(
                "Reason:",
                assessment["reason"],
            )

        if data["batch_limit_reached"]:

            print(
                "\nNOTICE: Batch limit reached. "
                "Additional candidates may exist."
            )

    else:

        print(
            json.dumps(
                data,
                indent=2,
                default=str,
            )
        )

    print("=" * 60)


# ---------------------------------------------------------
# List recovery candidates
# ---------------------------------------------------------

async def list_candidates(args):

    async with SessionLocal() as db:

        assessments = await get_recovery_candidates(
            db=db,
            limit=args.limit,
        )

    summary = dict(
        Counter(
            item["classification"]
            for item in assessments
        )
    )

    return {
        "mode": "read_only",
        "limit": args.limit,
        "total_assessed": len(assessments),
        "batch_limit_reached": (
            len(assessments) == args.limit
        ),
        "summary": summary,
        "assessments": assessments,
    }, EXIT_SUCCESS


# ---------------------------------------------------------
# Inspect a specific action
# ---------------------------------------------------------

async def inspect_action(action_id):

    async with SessionLocal() as db:

        action = await db.get(
            AgentAction,
            action_id,
        )

        if action is None:

            return {
                "mode": "read_only",
                "success": False,
                "classification": "action_not_found",
                "action_id": str(action_id),
            }, EXIT_REJECTED

        assessment = await assess_interrupted_action(
            db=db,
            action=action,
        )

        return {
            "mode": "read_only",
            **assessment,
        }, EXIT_SUCCESS


# ---------------------------------------------------------
# Preview or perform reconciliation
# ---------------------------------------------------------

async def reconcile_action(args):

    # Default behavior is always read-only.

    if not args.apply:

        assessment, exit_code = await inspect_action(
            args.action_id
        )

        if exit_code != EXIT_SUCCESS:

            return assessment, exit_code

        eligible = (
            assessment.get("classification")
            == "receipt_verified"
            and assessment.get("recommendation")
            == "eligible_for_reconciliation"
        )

        return {
            **assessment,
            "mode": "reconciliation_preview",
            "eligible_for_reconciliation": eligible,
            "changes_applied": False,
            "message": (
                "Preview only. No database changes made."
            ),
        }, EXIT_SUCCESS

    # Validate operator metadata before opening a session.

    if (
        not args.operator
        or not args.operator.strip()
        or len(args.operator.strip()) > 200
    ):

        return {
            "mode": "reconciliation_apply",
            "success": False,
            "classification": "invalid_reconciler",
            "message": (
                "--apply requires a valid --operator."
            ),
        }, EXIT_REJECTED

    if (
        not args.reason
        or not args.reason.strip()
        or len(args.reason.strip()) > 2000
    ):

        return {
            "mode": "reconciliation_apply",
            "success": False,
            "classification": (
                "invalid_reconciliation_reason"
            ),
            "message": (
                "--apply requires a valid --reason."
            ),
        }, EXIT_REJECTED

    # The reconciliation service owns its transaction
    # and independently verifies evidence under locks.

    async with SessionLocal() as db:

        result = await reconcile_interrupted_action(
            db=db,
            action_id=args.action_id,
            reconciled_by=args.operator,
            reason=args.reason,
        )

    output = {
        "mode": "reconciliation_apply",
        **result,
    }

    classification = result.get("classification")

    if classification == "reconciliation_outcome_unknown":

        return output, EXIT_UNKNOWN

    if classification == "reconciliation_failed":

        return output, EXIT_ERROR

    if result.get("success") is True:

        return output, EXIT_SUCCESS

    return output, EXIT_REJECTED


# ---------------------------------------------------------
# Dispatch commands
# ---------------------------------------------------------

async def main(args):

    try:

        if args.command == "list":

            result, exit_code = await list_candidates(
                args
            )

        elif args.command == "inspect":

            result, exit_code = await inspect_action(
                args.action_id
            )

        elif args.command == "reconcile":

            result, exit_code = await reconcile_action(
                args
            )

        else:

            raise ValueError("Unsupported command.")

        print_output(
            result,
            json_mode=args.json,
        )

        return exit_code

    except Exception:

        print_output(
            {
                "mode": args.command,
                "success": False,
                "classification": (
                    "unexpected_cli_error"
                ),
                "message": (
                    "The command could not be completed. "
                    "Verify persisted state before "
                    "repeating a write operation."
                ),
            },
            json_mode=args.json,
        )

        return EXIT_ERROR

    finally:

        await engine.dispose()


# ---------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------

if __name__ == "__main__":

    parser = build_parser()

    args = parser.parse_args()

    # Avoid SQL echo logs contaminating JSON output.

    engine.echo = False

    logging.getLogger(
        "sqlalchemy.engine"
    ).setLevel(logging.WARNING)

    raise SystemExit(
        asyncio.run(main(args))
    )