"""Operator-only verification contract for the historical ForgeFlow defect."""

from forgeflow.codeplane.tests_verdict import evaluate_test_output

CASES = [{"outcome": "passed"}]


def test_bad_exit():
    assert evaluate_test_output("", 1, CASES).verdict == "failed"


def test_missing_exit():
    assert evaluate_test_output("1 passed", None).verdict == "unmeasured"


def test_no_result():
    assert not evaluate_test_output("", 0, [{"status": "skipped"}]).measured


def test_existing():
    assert evaluate_test_output("", 0, CASES).verdict == "passed"
    assert evaluate_test_output("3 passed", 0).verdict == "passed"
    assert evaluate_test_output("1 failed", 1).verdict == "failed"


def test_mixed_results():
    for status in ("failed", "error"):
        results = [{"status": "passed"}, {"status": status, "name": "boundary"}]
        verdict = evaluate_test_output("", 0, results)
        assert verdict.verdict == "failed"
        assert verdict.failed_cases == ["boundary"]
