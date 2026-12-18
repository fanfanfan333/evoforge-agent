"""Visible reproduction examples. The private contract runs only after patch selection."""
from forgeflow.codeplane.tests_verdict import evaluate_test_output as evaluate


def test_exit_unavailable_even_if_stdout_reports_success():
    assert not evaluate("2 passed", None).measured


def test_nonzero_exit_overrides_passed_structured_result():
    assert evaluate("", 2, [{"status": "ok"}]).verdict == "failed"


def test_only_unknown_statuses_do_not_count_as_measured():
    assert not evaluate("", 0, [{"status": "unknown"}]).measured


def test_keep_existing_failure_precedence():
    assert evaluate("", 0, [{"status":"failed"}, {"status":"passed"}]).verdict == "failed"
