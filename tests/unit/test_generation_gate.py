import copy

import pytest

from scripts.dispatch_gate import ROOT as PREVIOUS
from scripts.latency_gate import read


def test_both_previous_versions_can_veto_a_regression():
    from scripts.generation_gate import compare_known

    before = read(PREVIOUS, "candidate3")
    other = read(PREVIOUS, "routed3")
    assert compare_known("dispatch3", before, (before, other)) == ["dispatch3/15"]
    assert compare_known("dispatch3", before, (other, other)) == ["dispatch3/15"]
    assert compare_known("dispatch3", other, (before, other)) == []


@pytest.mark.parametrize("tamper", ["cached", "lost-test", "changed-input"])
def test_replay_evidence_cannot_be_reused_or_incomplete(tamper):
    from scripts.generation_gate import compare_known

    before = read(PREVIOUS, "candidate1")
    after = copy.deepcopy(before)
    row = next(r for r in after["rows"] if r["kind"] == "repair" and r["ok"])
    if tamper == "cached":
        row["report"]["inference"][0]["cache_n"] = 1
    elif tamper == "lost-test":
        del row["report"]["attempts"][-1]["result"]["test"]
    else:
        row["prompt"] = "another"
    with pytest.raises(ValueError):
        compare_known("dispatch1", after, (before,))
