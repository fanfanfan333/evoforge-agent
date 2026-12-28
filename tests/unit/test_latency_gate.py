import pytest

from scripts.latency_gate import LATENCY, ROOT, decoder_pair, evaluate, paired, read, trace
from scripts.serve_parallel import command


def test_equal_generation_probes_require_distinct_modes():
    result = decoder_pair(ROOT, "prior", "selected")
    assert result["control"]["median_seconds"] == 5.0516
    assert result["candidate"]["median_seconds"] == 4.6893
    with pytest.raises(ValueError, match="decoder mismatch"):
        decoder_pair(ROOT, "prior", "prior")


def test_archived_first_use_counts_each_confirmation_task_once():
    report = evaluate()
    assert report["fixed"]["limit_seconds"] == 0.4375
    assert len(report["fixed"]["rounds_seconds"]) == 3
    assert report["initial"]["speedups"] == [None] * 4
    assert not report["speed_passed"] and not report["passed"]
    assert report["confirm"]["candidate"] == report["matched"]["candidate"]
    assert report["confirm"]["speedups"] == [None, None]
    assert report["matched_quality_passed"] and not report["historical"]["losses"]
    assert report["matched"]["by_task"]["ref"] == [4, 6, 6]
    assert report["matched"]["by_task"]["record-review"] == [4, 6, 6]
    prompts = set()
    for key, stem, batches in (("retest", "tuned", 4), ("matched", "confirm-candidate", 2)):
        comparison = report[key]
        assert sum(row[2] for row in comparison["by_task"].values()) == 18 * batches
        assert not comparison["candidate"]["nonzero_cache"]
        assert not comparison["candidate"]["incomplete_phases"]
        for index in range(1, batches + 1):
            run = read(ROOT, f"{stem}{index}")
            assert all(row["reused"] is False for row in run["rows"])
            prompts.update(row["prompt"] for row in run["rows"])
    assert len(prompts) == 108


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


def test_full_gpu_fp16_only_changes_active_attention_storage_and_offload(tmp_path):
    server, model = tmp_path / "server", tmp_path / "model"
    server.touch()
    model.touch()
    settings = dict(pool=16384, low_latency=True, direct_decode=True)
    args = (server, model, 11517, 8, 4096, "local")
    base = command(*args, **settings)
    changed = command(*args, **settings, gpu_fp16_kv=True)
    for option in ("--cache-type-k", "--cache-type-v"):
        assert changed.count(option) == 1
        idx = changed.index(option) + 1
        assert changed[idx] == "f16"
        assert base[idx] == "q8_0"
        changed[idx] = "q8_0"
    idx = changed.index("--gpu-layers")
    assert changed.pop(idx) == "--gpu-layers" and changed.pop(idx) == "all"
    assert changed == base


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
