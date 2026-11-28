import argparse
import asyncio
import io
import json

from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from scripts import manage_recovery as cli


ACTION_ID = uuid4()

OPERATOR = "test-admin"

REASON = "Verified execution receipt"


# ---------------------------------------------------------
# Build a synthetic recovery assessment
# ---------------------------------------------------------

def make_assessment(eligible=True):

    return {
        "mode": "read_only",
        "action_id": str(ACTION_ID),
        "action_type": "cancel_order",
        "action_status": "executing",
        "classification": (
            "receipt_verified"
            if eligible
            else "receipt_missing"
        ),
        "recommendation": (
            "eligible_for_reconciliation"
            if eligible
            else "manual_review"
        ),
        "reason": "Synthetic recovery assessment",
        "evidence": {},
        "automatic_retry_allowed": False,
        "automatic_resolution_allowed": False,
    }


# ---------------------------------------------------------
# Build CLI arguments
# ---------------------------------------------------------

def parse_args(*arguments):

    return cli.build_parser().parse_args(
        list(arguments)
    )


# ---------------------------------------------------------
# Mock an asynchronous database session
# ---------------------------------------------------------

def mock_session_factory():

    session = MagicMock()

    context = MagicMock()

    context.__aenter__ = AsyncMock(
        return_value=session
    )

    context.__aexit__ = AsyncMock(
        return_value=False
    )

    factory = MagicMock(
        return_value=context
    )

    return factory, session


# ---------------------------------------------------------
# Test read-only recovery preview
# ---------------------------------------------------------

async def test_preview():

    args = parse_args(
        "reconcile",
        str(ACTION_ID),
        "--json",
    )

    with patch.object(
        cli,
        "inspect_action",
        new_callable=AsyncMock,
    ) as inspect_action, patch.object(
        cli,
        "reconcile_interrupted_action",
        new_callable=AsyncMock,
    ) as reconcile:

        inspect_action.return_value = (
            make_assessment(),
            cli.EXIT_SUCCESS,
        )

        result, exit_code = (
            await cli.reconcile_action(args)
        )

        assert exit_code == cli.EXIT_SUCCESS

        assert result["mode"] == (
            "reconciliation_preview"
        )

        assert (
            result["eligible_for_reconciliation"]
            is True
        )

        assert result["changes_applied"] is False

        inspect_action.assert_awaited_once_with(
            ACTION_ID
        )

        reconcile.assert_not_called()

    print("PASS: Default reconciliation is read-only")


# ---------------------------------------------------------
# Test ineligible recovery preview
# ---------------------------------------------------------

async def test_ineligible_preview():

    args = parse_args(
        "reconcile",
        str(ACTION_ID),
    )

    with patch.object(
        cli,
        "inspect_action",
        new_callable=AsyncMock,
    ) as inspect_action, patch.object(
        cli,
        "reconcile_interrupted_action",
        new_callable=AsyncMock,
    ) as reconcile:

        inspect_action.return_value = (
            make_assessment(eligible=False),
            cli.EXIT_SUCCESS,
        )

        result, exit_code = (
            await cli.reconcile_action(args)
        )

        assert exit_code == cli.EXIT_SUCCESS

        assert (
            result["eligible_for_reconciliation"]
            is False
        )

        assert result["changes_applied"] is False

        reconcile.assert_not_called()

    print("PASS: Ineligible preview remains read-only")


# ---------------------------------------------------------
# Test missing operator
# ---------------------------------------------------------

async def test_missing_operator():

    args = parse_args(
        "reconcile",
        str(ACTION_ID),
        "--reason",
        REASON,
        "--apply",
    )

    with patch.object(
        cli,
        "SessionLocal",
    ) as session_factory, patch.object(
        cli,
        "reconcile_interrupted_action",
        new_callable=AsyncMock,
    ) as reconcile:

        result, exit_code = (
            await cli.reconcile_action(args)
        )

        assert exit_code == cli.EXIT_REJECTED

        assert result["success"] is False

        assert result["classification"] == (
            "invalid_reconciler"
        )

        session_factory.assert_not_called()

        reconcile.assert_not_called()

    print("PASS: Apply without operator rejected")


# ---------------------------------------------------------
# Test missing reason
# ---------------------------------------------------------

async def test_missing_reason():

    args = parse_args(
        "reconcile",
        str(ACTION_ID),
        "--operator",
        OPERATOR,
        "--apply",
    )

    with patch.object(
        cli,
        "SessionLocal",
    ) as session_factory, patch.object(
        cli,
        "reconcile_interrupted_action",
        new_callable=AsyncMock,
    ) as reconcile:

        result, exit_code = (
            await cli.reconcile_action(args)
        )

        assert exit_code == cli.EXIT_REJECTED

        assert result["classification"] == (
            "invalid_reconciliation_reason"
        )

        session_factory.assert_not_called()

        reconcile.assert_not_called()

    print("PASS: Apply without reason rejected")


# ---------------------------------------------------------
# Test reconciliation result and exit-code mapping
# ---------------------------------------------------------

async def test_apply_result(
    classification,
    success,
    expected_exit_code,
):

    args = parse_args(
        "reconcile",
        str(ACTION_ID),
        "--operator",
        OPERATOR,
        "--reason",
        REASON,
        "--apply",
    )

    factory, session = mock_session_factory()

    service_result = {
        "success": success,
        "classification": classification,
        "business_operation_repeated": False,
    }

    with patch.object(
        cli,
        "SessionLocal",
        new=factory,
    ), patch.object(
        cli,
        "reconcile_interrupted_action",
        new_callable=AsyncMock,
    ) as reconcile:

        reconcile.return_value = service_result

        result, exit_code = (
            await cli.reconcile_action(args)
        )

        assert exit_code == expected_exit_code

        assert result["mode"] == (
            "reconciliation_apply"
        )

        assert result["classification"] == (
            classification
        )

        assert result["success"] is success

        assert (
            result["business_operation_repeated"]
            is False
        )

        factory.assert_called_once_with()

        reconcile.assert_awaited_once_with(
            db=session,
            action_id=ACTION_ID,
            reconciled_by=OPERATOR,
            reason=REASON,
        )

    print(
        f"PASS: {classification} "
        f"returns exit code {exit_code}"
    )


# ---------------------------------------------------------
# Test candidate listing
# ---------------------------------------------------------

async def test_list():

    args = parse_args(
        "list",
        "--limit",
        "2",
        "--json",
    )

    factory, session = mock_session_factory()

    assessments = [
        make_assessment(eligible=True),
        make_assessment(eligible=False),
    ]

    with patch.object(
        cli,
        "SessionLocal",
        new=factory,
    ), patch.object(
        cli,
        "get_recovery_candidates",
        new_callable=AsyncMock,
    ) as candidates:

        candidates.return_value = assessments

        result, exit_code = (
            await cli.list_candidates(args)
        )

        assert exit_code == cli.EXIT_SUCCESS

        assert result["mode"] == "read_only"

        assert result["total_assessed"] == 2

        assert result["batch_limit_reached"] is True

        assert result["summary"] == {
            "receipt_verified": 1,
            "receipt_missing": 1,
        }

        candidates.assert_awaited_once_with(
            db=session,
            limit=2,
        )

    print("PASS: Candidate listing and summary verified")


# ---------------------------------------------------------
# Test action inspection
# ---------------------------------------------------------

async def test_inspect():

    factory, session = mock_session_factory()

    action = MagicMock()

    session.get = AsyncMock(
        return_value=action
    )

    assessment = make_assessment()

    with patch.object(
        cli,
        "SessionLocal",
        new=factory,
    ), patch.object(
        cli,
        "assess_interrupted_action",
        new_callable=AsyncMock,
    ) as assess:

        assess.return_value = assessment

        result, exit_code = (
            await cli.inspect_action(ACTION_ID)
        )

        assert exit_code == cli.EXIT_SUCCESS

        assert result["mode"] == "read_only"

        assert result["classification"] == (
            "receipt_verified"
        )

        session.get.assert_awaited_once_with(
            cli.AgentAction,
            ACTION_ID,
        )

        assess.assert_awaited_once_with(
            db=session,
            action=action,
        )

    print("PASS: Action inspection verified")


# ---------------------------------------------------------
# Test nonexistent action
# ---------------------------------------------------------

async def test_missing_action():

    factory, session = mock_session_factory()

    session.get = AsyncMock(
        return_value=None
    )

    with patch.object(
        cli,
        "SessionLocal",
        new=factory,
    ), patch.object(
        cli,
        "assess_interrupted_action",
        new_callable=AsyncMock,
    ) as assess:

        result, exit_code = (
            await cli.inspect_action(ACTION_ID)
        )

        assert exit_code == cli.EXIT_REJECTED

        assert result["classification"] == (
            "action_not_found"
        )

        assess.assert_not_called()

    print("PASS: Nonexistent action rejected")


# ---------------------------------------------------------
# Test invalid command-line arguments
# ---------------------------------------------------------

def test_argument_validation():

    invalid_arguments = [
        ("inspect", "invalid-uuid"),
        ("list", "--limit", "0"),
        ("list", "--limit", "501"),
        ("list", "--limit", "invalid"),
    ]

    for arguments in invalid_arguments:

        with redirect_stderr(io.StringIO()):

            try:

                parse_args(*arguments)

            except SystemExit as exc:

                assert exc.code == 2

            else:

                raise AssertionError(
                    f"Invalid arguments accepted: "
                    f"{arguments}"
                )

    print("PASS: Invalid CLI arguments rejected")


# ---------------------------------------------------------
# Test machine-readable JSON output
# ---------------------------------------------------------

def test_json_output():

    data = {
        "mode": "read_only",
        "total_assessed": 0,
        "assessments": [],
    }

    output = io.StringIO()

    with redirect_stdout(output):

        cli.print_output(
            data,
            json_mode=True,
        )

    parsed = json.loads(
        output.getvalue()
    )

    assert parsed == data

    print("PASS: JSON output is machine-readable")


# ---------------------------------------------------------
# Execute all tests
# ---------------------------------------------------------

async def main():

    await test_preview()

    await test_ineligible_preview()

    await test_missing_operator()

    await test_missing_reason()

    await test_apply_result(
        "reconciled",
        True,
        cli.EXIT_SUCCESS,
    )

    await test_apply_result(
        "already_completed",
        True,
        cli.EXIT_SUCCESS,
    )

    await test_apply_result(
        "receipt_missing",
        False,
        cli.EXIT_REJECTED,
    )

    await test_apply_result(
        "reconciliation_outcome_unknown",
        False,
        cli.EXIT_UNKNOWN,
    )

    await test_apply_result(
        "reconciliation_failed",
        False,
        cli.EXIT_ERROR,
    )

    await test_list()

    await test_inspect()

    await test_missing_action()

    test_argument_validation()

    test_json_output()

    print(
        "\nALL RECOVERY CLI SAFETY TESTS PASSED"
    )


if __name__ == "__main__":

    asyncio.run(main())