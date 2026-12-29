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


def test_early_draft_decoder_can_veto_a_regression_but_cannot_replace_direct_replay():
    from scripts.generation_gate import ROOT, compare_known

    original = read(ROOT, "common4")
    latest = read(ROOT, "candidate4")
    controls = (latest, read(ROOT, "previous4"))
    assert compare_known("generation4", latest, controls, early=original) == ["generation4/6"]
    with pytest.raises(ValueError, match="unexpected cache or draft"):
        compare_known("generation4", original, controls, early=original)
    with pytest.raises(ValueError, match="unexpected cache or draft"):
        compare_known("generation4", latest, (*controls, original))
    for what in ("nonzero_cache", "missing_trace"):
        invalid = copy.deepcopy(original)
        row = next(r for r in invalid["rows"] if r["kind"] == "repair")
        if what == "nonzero_cache":
            row["report"]["inference"][0]["cache_n"] = 1
        else:
            row["report"]["inference"].clear()
        with pytest.raises(ValueError):
            compare_known("generation4", latest, controls, early=invalid)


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


@pytest.mark.parametrize("checkpoint,count", [(False, 37), (True, 41)])
def test_archived_measurements_account_for_every_inference_and_single_use_request(
    checkpoint, count
):
    import json
    from collections import Counter

    from scripts.dispatch_inputs import CHECKPOINT_MANIFEST
    from scripts.generation_gate import ROOT

    folder = CHECKPOINT_MANIFEST.parent if checkpoint else ROOT
    gpu = json.loads((folder / "gpu.json").read_bytes())["runs"]
    assert len(gpu) == count
    assert set(gpu) == {p.stem for p in folder.glob("*.json")} - {"gpu", "inputs"}
    for name, samples in gpu.items():
        group = read(folder, name)
        traces = [
            entry
            for row in group["rows"]
            for entry in (row["report"] or row["review"] or {}).get("inference", [])
        ]
        assert len(group["rows"]) == 18 and group["first"] and group["clients"] == 8
        assert not any(row["reused"] for row in group["rows"])
        assert not any(e["cache_n"] for e in traces)
        assert samples["shared"] == samples["context_rejections"] == 0
        assert samples["launched"] == len(traces)
        assert Counter(samples["server_prompt_lengths"]) == Counter(e["prompt_n"] for e in traces)
        assert samples["client_ms"] + 1 >= group["seconds"] * 1000
        assert samples["samples"] and all(
            0 <= frame[0] <= samples["client_ms"] for frame in samples["samples"]
        )


def test_checkpoint_preserves_history_but_does_not_meet_the_new_workload_target():
    from scripts.generation_gate import evaluate

    result = evaluate(checkpoint=True)
    assert not result["passed"] and not result["quality_passed"] and not result["speed_passed"]
    assert result["fixed"]["rounds_seconds"] == [0.552, 0.553, 0.531]
    assert result["fixed"]["accepted"] == 54
    assert result["historical"]["passed"] and not result["historical"]["losses"]
    scores = result["historical"]["scores"]
    assert len(scores) == 23
    assert [sum(values) for values in zip(*scores.values(), strict=True)] == [387, 388]
    assert result["common"]["regressed"] == ["checkpoint1/3"]
    assert result["common"]["gained"] == [
        "checkpoint2/12",
        "checkpoint2/18",
        "checkpoint3/12",
        "checkpoint4/18",
    ]
    assert not result["previous"]["regressed"]
    assert result["previous"]["gained"] == ["checkpoint3/9"]
    assert result["common"]["candidate"] == result["previous"]["candidate"]
    assert result["common"]["candidate"]["successes"] == 63
    assert result["common"]["candidate"]["seconds"] == 8.095
    assert result["common"]["speedups"] == [2.1499, 3.8215, 2.6893, 2.6806]
    assert result["common"]["combined_speedup"] == 2.7358


def test_short_rewrite_results_include_every_known_regression():
    from scripts.generation_gate import evaluate

    result = evaluate()
    assert result["fixed"]["passed"] and result["fixed"]["accepted"] == 54
    assert result["fixed"]["rounds_seconds"] == [0.435, 0.414, 0.382]
    assert not result["passed"] and not result["quality_passed"] and not result["speed_passed"]
    assert len(result["historical"]["scores"]) == 19
    assert result["historical"]["losses"] == [
        "latency5/9",
        "latency6/3",
        "stream3/12",
        "stream4/6",
    ]
    assert result["common"]["regressed"] == ["generation4/6"]
    assert result["common"]["gained"] == ["generation1/18", "generation2/10"]
    assert not result["previous"]["regressed"] and not result["previous"]["gained"]
    assert result["common"]["candidate"]["successes"] == 61
    assert result["common"]["candidate"]["seconds"] == 10.272
    assert result["common"]["candidate"] == result["previous"]["candidate"]


def test_equal_length_probes_and_development_repair_are_separate():
    from scripts.first_request_gate import load
    from scripts.generation_gate import ROOT
    from scripts.long_gate import probe

    folder = ROOT / "probes"
    direct = probe(load(folder, "direct"))
    loading = probe(load(folder, "loading"))
    assert direct["proposed"] == loading["proposed"] == 0
    assert direct["median_seconds"] == 4.4333
    assert loading["median_seconds"] == 4.4724
    before = read(folder, "repair-before")
    after = read(folder, "repair-after")
    assert before["expected"] == after["expected"]
    assert not before["ok"] and after["ok"]
    assert before["calls"] == after["calls"] == 2
    assert before["report"]["attempts"] == after["report"]["attempts"][:-1]
    final = after["report"]["attempts"][-1]
    assert final["action"] == "Lt>LtE"
    assert final["result"] == {"example_test": "passed", "test": "passed"}


def test_precision_and_physical_batch_size_comparisons_have_equal_work():
    from scripts.dispatch_inputs import CHECKPOINT_MANIFEST
    from scripts.first_request_gate import load
    from scripts.long_gate import probe

    folder = CHECKPOINT_MANIFEST.parent / "probes"
    rates = {}
    for arm in ("q8", "value", "key", "half", "width", "medium", "small", "plain"):
        result = probe(load(folder, arm))
        assert result["accepted"] == result["proposed"] == 0
        rates[arm] = result["tokens_per_second"]
    assert list(rates.values()) == [443.26, 488.14, 485.48, 523.70, 537.53, 528.63, 516.12, 452.55]
