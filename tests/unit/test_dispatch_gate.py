import pytest

from scripts.dispatch_gate import REFERENCE, history, qualify


def test_history_includes_all_previous_mixed_requests():
    results = history(REFERENCE, replay="candidate")
    assert results["passed"]
    assert len(results["scores"]) == 15
    assert sum(score[0] for score in results["scores"].values()) == 258
    assert all(a == b for a, b in results["scores"].values())


@pytest.mark.parametrize("missing", ["reference", "matched", "previous"])
def test_additional_controls_cannot_erase_original_losses(missing):
    def result(ok):
        return dict(quality_passed=ok, speed_passed=ok, passed=ok)

    first = result(missing != "reference")
    combined = qualify(first, result(missing != "matched"), result(missing != "previous"))
    assert not combined["passed"]
    assert combined["original_passed"] == first["passed"]
    assert combined["matched_passed"] == (missing == "reference")
