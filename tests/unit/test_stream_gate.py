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


def test_archived_first_use_panel_counts_the_same_72_requests_once():
    from scripts.stream_gate import ROOT, STREAM, evaluate, read

    result = evaluate()
    common, previous = result["common"], result["previous"]
    assert common["candidate"] == previous["candidate"]
    assert len(STREAM) == len(common["speedups"]) == len(previous["speedups"]) == 4
    assert sum(v[2] for v in common["by_task"].values()) == 72
    assert result["fixed"]["limit_seconds"] == 0.4375
    assert result["fixed"]["rounds_seconds"] == [0.368, 0.382, 0.401]
    assert result["fixed"]["accepted"] == result["prior"]["accepted"] == 54
    assert result["fixed"]["passed"]
    for name in ("common", "previous", "candidate"):
        batches = [read(ROOT, f"{name}{i + 1}") for i in range(len(STREAM))]
        assert [b["mode"] for b in batches] == list(STREAM)
        assert len({r["prompt"] for b in batches for r in b["rows"]}) == 72
        assert all(r["reused"] is False for b in batches for r in b["rows"])
    assert not result["historical"]["losses"]
    assert not result["passed"] and not result["speed_passed"]
    assert not common["regressed"] and not previous["regressed"]
    assert common["by_task"]["ref"] == [8, 11, 12]
    assert common["by_task"]["stats"] == [19, 19, 24]
    for pair in (common, previous):
        assert len(pair["incomplete"]) == 4
        assert pair["speedups"] == [None] * 4
        assert pair["combined_speedup"] is None


def test_aligned_replay_never_replaces_first_results():
    from scripts.stream_gate import ROOT, STREAM, evaluate, read

    folder = ROOT / "aligned"
    evidence = evaluate(folder)
    assert evidence["historical"]["passed"]
    assert evidence["fixed"]["passed"]
    for pair in ("common", "previous"):
        assert not evidence[pair]["incomplete"]
    for i, mode in enumerate(STREAM, 1):
        original = read(ROOT, f"candidate{i}")
        replay = read(folder, f"candidate{i}")
        assert original["mode"] == replay["mode"] == mode
        for a, b in zip(original["rows"], replay["rows"], strict=True):
            assert a["prompt"] == b["prompt"]
            if a["ok"]:
                assert b["ok"]
            if b["kind"] == "stats":
                assert b["calls"] == 0 and b["phases_ms"]["execute"] is not None
                if not b["ok"]:
                    assert b["status"] == "failed" and "无法核算" in b["answer"]
    assert evidence["common"]["by_task"]["stats"] == [22, 22, 24]
    assert evidence["common"]["combined_speedup"] == 1.709
    assert evidence["previous"]["combined_speedup"] == 1.134
    assert evidence["quality_passed"] and not evidence["passed"]
