import pytest

from scripts.latency_gate import LATENCY, ROOT, decoder_pair, paired, read, trace
from scripts.serve_parallel import command


def test_equal_generation_probes_require_distinct_modes():
    result = decoder_pair(ROOT, "prior", "selected")
    assert result["control"]["median_seconds"] == 5.0516
    assert result["candidate"]["median_seconds"] == 4.6893
    with pytest.raises(ValueError, match="decoder mismatch"):
        decoder_pair(ROOT, "prior", "prior")


def test_low_latency_keeps_the_same_pool_and_disables_prompt_reuse(tmp_path):
    server, model = tmp_path / "server", tmp_path / "model"
    server.touch()
    model.touch()
    args = (server, model, 11517, 8, 4096, "local")
    with pytest.raises(ValueError):
        command(*args, low_latency=True)
    cmd = command(*args, pool=16384, low_latency=True, direct_decode=True)
    assert "--no-cache-prompt" in cmd and "--no-cache-idle-slots" in cmd
    for key, value in {
        "--threads": "1",
        "--threads-batch": "1",
        "--cache-ram": "0",
        "--slot-prompt-similarity": "0",
        "--parallel": "8",
        "--ctx-size": "16384",
        "--kv-unified-per-slot": "4096",
    }.items():
        assert cmd.count(key) == 1 and cmd[cmd.index(key) + 1] == value


def test_original_rejections_remain_unmeasured_and_in_the_denominator():
    original = paired(ROOT, LATENCY[:4], ("control", "candidate"))
    assert original["by_task"]["stats"] == [7, 7, 24]
    assert original["by_task"]["ref"] == [5, 6, 12]
    assert original["by_task"]["mbpp"] == [11, 11, 12]
    assert original["speedups"] == [None] * 4
    assert original["combined_speedup"] is None
    assert original["candidate"]["label_calls"] > 0
    assert not original["speed_passed"] and not original["quality_passed"]


@pytest.mark.parametrize(
    "change",
    [
        "original",
        "model",
        "image",
        "candidate",
        "check",
        "cache",
        "calls",
        "draft",
        "label",
        "blank",
    ],
)
def test_reject_unverifiable_repairs(change):
    run = read(ROOT, "candidate1")
    row = next(r for r in run["rows"] if r["kind"] == "repair" and r["ok"])
    report = row["report"]
    event = report["inference"][0]
    if change == "original":
        report["original"] = {"test": "passed", "example_test": "passed"}
    elif change in ("model", "image", "candidate"):
        report[change] = "changed"
    elif change == "check":
        report["attempts"][-1]["result"].pop("test")
    elif change == "cache":
        event["cache_n"] = 1
    elif change == "calls":
        row["calls"] = report["calls"] = 0
    elif change == "draft":
        event["draft_n"] = 1
    elif change in ("label", "blank"):
        event.update(options=2, predicted_n=1, selection="C" if change == "label" else "")
    with pytest.raises(ValueError):
        trace(run, direct=True)
