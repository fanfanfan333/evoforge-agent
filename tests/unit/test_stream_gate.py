import pytest

from scripts.stream_gate import PREVIOUS, accepted_panel, historical


def test_recheck_prior_panel_against_its_own_archive():
    result = historical(PREVIOUS)
    assert result["passed"]
    assert not result["losses"]
    assert len(result["scores"]) == 11
    assert sum(x[1] for x in result["scores"].values()) == 193
    assert all(a == b for a, b in result["scores"].values())


@pytest.mark.parametrize("issue", ["slow round", "slow batch", "prior", "history", "common"])
def test_each_gate_can_veto_an_otherwise_fast_run(issue):
    fast = {"passed": True, "quality_passed": True}
    common = {"quality_passed": True, "speed_passed": True}
    previous = {"quality_passed": True, "speed_passed": False}
    history = {"passed": True}
    assert accepted_panel(fast, fast, common, previous, history)["passed"]
    if issue == "slow round":
        fast["passed"] = False
    elif issue == "slow batch":
        common["speed_passed"] = False
    elif issue == "prior":
        previous["quality_passed"] = False
    elif issue == "history":
        history["passed"] = False
    else:
        common["quality_passed"] = False
    assert not accepted_panel(fast, fast, common, previous, history)["passed"]
