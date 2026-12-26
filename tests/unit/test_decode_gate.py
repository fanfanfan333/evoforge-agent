"""Pin model settings, held-out sources, and no-cache acceptance independently."""

import json
from pathlib import Path

import pytest

from scripts.concurrent_study import cases
from scripts.decode_gate import compare, evaluate, model_probe
from scripts.decode_holdout import ROOT, SEALED
from scripts.inference_probe import looping
from scripts.serve_parallel import command


def test_gpu_sampling_is_opt_in_and_never_enables_reuse(tmp_path: Path) -> None:
    model = tmp_path / "server"
    model.touch()
    params = (model, model, 11517, 8, 4096, "test")
    normal = command(*params, pool=16384, prompt_draft=True)
    gpu = command(*params, pool=16384, prompt_draft=True, gpu_greedy=True)
    assert "--backend-sampling" not in normal
    assert "--backend-sampling" in gpu
    for key, expected in {
        "--temp": "0",
        "--samplers": "temperature",
        "--batch-size": "8192",
        "--ubatch-size": "1536",
        "--spec-type": "ngram-simple",
        "--spec-ngram-simple-size-n": "4",
        "--spec-ngram-simple-size-m": "10",
        "--parallel": "8",
        "--ctx-size": "16384",
        "--kv-unified-per-slot": "4096",
        "--cache-ram": "0",
    }.items():
        assert gpu[gpu.index(key) + 1] == expected
    assert "--no-cache-prompt" in gpu and "--no-cache-idle-slots" in gpu
    assert normal[normal.index("--spec-ngram-simple-size-n") + 1] == "6"
    assert normal[normal.index("--spec-ngram-simple-size-m") + 1] == "8"


def test_inputs_are_distinct_across_frozen_sets() -> None:
    original = {j[1] for group in ("mixed", "extended", "extra") for j in cases(group)}
    fresh = [j[1] for group in SEALED for j in cases(group)]
    assert len(set(fresh)) == len(fresh) == 360 + 108
    assert not original.intersection(fresh)
    seen = set()
    for name in ("inputs", "supplement"):
        for record in json.loads((ROOT / f"{name}.json").read_bytes()):
            domain, a, b = record["writing"]["source"].split("/")
            ids = [(domain, int(a)), (domain, int(b))]
            ids.extend(("gapminder", i) for i in record.get("population_rows", []))
            for key in ids:
                assert key not in seen
                seen.add(key)


def test_degenerate_output_is_distinct_from_formatting() -> None:
    assert not looping("|------|----------|\nhtml5lib 0.999999999")
    assert looping("重复，" * 9)
    rejected = json.loads((ROOT / "cuda-dev.json").read_bytes())
    assert any(looping(row["answer"]) for row in rejected["rows"])


def test_incomplete_evidence_cannot_pass() -> None:
    result = compare(ROOT)
    assert result["scores"] == {"writing": [16, 16], "repair": [12, 12], "stats": [13, 13]}
    assert result["speedups"] == [None, None, None]
    assert not result["speed_passed"] and not result["quality_passed"]
    assert not evaluate(ROOT)["passed"]


@pytest.mark.parametrize("key", ["cache_n", "predicted_n"])
def test_altered_model_probes_rejected(tmp_path: Path, key: str) -> None:
    for i in range(1, 4):
        name = f"large-control{i}.json"
        data = json.loads((ROOT / name).read_bytes())
        if i == 2:
            data["rows"][0]["timings"][key] += 1
        (tmp_path / name).write_text(json.dumps(data))
    with pytest.raises(ValueError, match="inconsistent fixed-length probe"):
        model_probe(tmp_path)
