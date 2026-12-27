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


def test_each_frozen_task_has_one_result_per_arm_and_no_loss():
    from scripts.dispatch_gate import DISPATCH, ROOT, evaluate, read

    report = evaluate()
    assert report["historical"]["passed"]
    assert sum(v[1] for v in report["historical"]["scores"].values()) == 258
    assert report["fixed"]["rounds_seconds"] == [0.427, 0.47, 0.492]
    assert report["fixed"]["accepted"] == report["prior"]["accepted"] == 54
    assert not report["fixed"]["passed"]
    assert not report["passed"] and not report["speed_passed"]
    for arm in ("common", "previous", "matched", "routed", "candidate"):
        batches = [read(ROOT, f"{arm}{i}") for i in range(1, 5)]
        assert tuple(b["mode"] for b in batches) == DISPATCH
        assert len({r["prompt"] for b in batches for r in b["rows"]}) == 72
        assert all(r["reused"] is False for b in batches for r in b["rows"])
        if arm == "candidate":
            assert [b["ok"] for b in batches] == [16, 17, 17, 16]
            continue
        pair = report[arm]
        assert pair["candidate"] == report["common"]["candidate"]
        assert pair["candidate"]["successes"] == 66
        if arm == "routed":
            assert pair["regressed"] == ["dispatch3/15"] and not pair["gained"]
            assert pair["by_task"]["mbpp"] == [7, 6, 12]
            assert not pair["quality_passed"]
        else:
            assert not pair["regressed"] and pair["by_task"]["mbpp"] == [6, 6, 12]
        if arm in ("common", "previous"):
            assert sum(bool(r.get("error")) for b in batches for r in b["rows"]) == 12
            assert len(pair["incomplete"]) == 4
            assert pair["speedups"] == [None] * 4 and pair["combined_speedup"] is None
        else:
            assert not pair["incomplete"] and not pair["speed_passed"]
            assert pair["combined_speedup"] == (3.8734 if arm == "matched" else 1.0732)
    assert report["matched"]["quality_passed"]
    assert report["matched"]["by_task"]["record-review"] == [4, 12, 12]
    assert not report["original_passed"] and not report["matched_passed"]


def test_equal_length_probes_keep_all_draft_costs():
    from scripts.dispatch_gate import ROOT
    from scripts.first_request_gate import load
    from scripts.long_gate import probe

    direct = probe(load(ROOT, "probe-direct"))
    draft = probe(load(ROOT, "probe-draft"))
    assert direct["proposed"] == 0
    assert (draft["proposed"], draft["accepted"]) == (9114, 3055)
    assert direct["median_seconds"] == 18.2501
    assert draft["median_seconds"] == 61.9049
