import pytest

from forgeflow.experience.adaptive_repair import choose, compact_prompt, fit


def test_compact_input_retains_imports_and_examples_once():
    src = 'import math\ndef f(x):\n    """Round up. f(0.5) == 1"""\n    return math.floor(x)\n'
    prompt = compact_prompt(src, "f", "Round up. f(0.5) == 1")
    assert prompt.count("f(0.5)") == 1
    assert "import math" in prompt and "math.floor" in prompt
    assert "missing inputs" not in prompt


def test_only_distinct_complete_training_pairs_change_policy():
    rows = [
        dict(
            id=str(i),
            purpose="training",
            results={
                "baseline": ["verified", 500],
                "compact": ["verified", 250],
                "reproduce_first": ["failed", 200],
            },
        )
        for i in range(8)
    ]
    assert choose(fit([], set())) == "baseline"
    assert choose(fit(rows, set())) == "compact"
    with pytest.raises(ValueError):
        fit(rows, {"0"})
    with pytest.raises(ValueError):
        fit(rows + rows, set())
    rows[0]["purpose"] = "evaluation_only"
    with pytest.raises(ValueError):
        fit(rows, set())
    rows[0]["purpose"] = "training"
    rows[1]["results"]["compact"][0] = "unmeasured"
    assert choose(fit(rows, set())) == "baseline"
    rows[1]["results"]["compact"][0] = "regression"
    assert choose(fit(rows, set())) == "baseline"


def test_invalid_model_changes_never_escape_target():
    from scripts.adaptive_experiment import apply_function

    src = "import math\ndef f(x):\n    return x\n"
    assert apply_function(src, "f", "def f(x):\n    return -x\n").startswith("import math\n")
    assert apply_function(src, "f", "import math\ndef f(x): return -x").count("import math") == 1
    with pytest.raises(ValueError):
        apply_function(src, "f", "import os\ndef f(x): return -x")
    for output in ("def f(y): return 1", "def f(x): return 1\nrun()", "def g(x): return x"):
        with pytest.raises(ValueError):
            apply_function(src, "f", output)


def test_split_learns_to_abstain_when_one_context_regresses():
    from forgeflow.experience.adaptive_repair import features, route_for, train_policy

    inputs = [features("def f(x): return x + 1"), features("def f(x): return sorted(x)")]
    rows = [
        dict(
            id=str(i),
            purpose="training",
            features=inputs[i % 2],
            results={
                "baseline": ["verified", 500],
                "compact": ["verified" if i % 2 == 0 else "regression", 250],
                "reproduce_first": ["failed", 200],
            },
        )
        for i in range(16)
    ]
    assert route_for(train_policy([], set()), inputs[0]) == "baseline"
    policy = train_policy(rows, set())
    assert [route_for(policy, x) for x in inputs] == ["compact", "baseline"]
    assert train_policy(list(reversed(rows)), set()) == policy
    with pytest.raises(ValueError):
        train_policy(rows, {"8"})
    with pytest.raises(ValueError):
        route_for(policy, {"identity": "Python/8"})


def test_frozen_plan_excludes_every_previous_task_and_duplicate_name():
    from scripts.adaptive_study import confirm, split
    from scripts.repair_continual import HELD, TRAIN

    metadata = [dict(task_id=f"Python/{i}", entry_point=f"f{i}") for i in range(164)]
    chosen = split(metadata)
    assert len(chosen) == 60 and not set(chosen) & set(TRAIN + HELD)
    assert split(metadata) == chosen
    metadata[chosen[0]]["entry_point"] = metadata[TRAIN[0]]["entry_point"]
    assert chosen[0] not in split(metadata)
    plan = {"ids": ["a"], "routes": [["baseline", "compact", "compact"]]}
    confirm(plan, plan)
    with pytest.raises(ValueError):
        confirm(plan, dict(plan, routes=[["baseline"] * 3]))


def test_cost_gate_keeps_missing_tasks_and_charges_failed_work():
    from scripts.adaptive_report import compare_cost

    base = [("verified", 100)] * 59 + [("failed", 200)]
    trial = [("verified", 50)] * 59 + [("failed", 100)]
    result = compare_cost(base, trial)
    assert result["tokens_per_success"] == 3050 / 59
    assert result["saving_ci95"] == [0.5, 0.5]
    assert result["passes_cost_test"] and result["quality_ci95"] == [0, 0]
    trial[0] = ("unmeasured", 50)
    result = compare_cost(base, trial)
    assert result["solved"] == 58 and result["total"] == 60
    assert not result["passes_cost_test"] and result["quality_ci95"] is None
    trial[0] = ("verified", None)
    result = compare_cost(base, trial)
    assert not result["passes_cost_test"] and result["saving"] is None
    with pytest.raises(ValueError):
        compare_cost(base, trial[:-1])


def test_missing_measurement_has_no_quality_claim_but_accounts_for_inference_cost():
    from scripts.adaptive_report import compare_cost

    base = [("verified", 100)] * 60
    trial = [("verified", 50)] * 59 + [("unmeasured", 50)]
    stats = compare_cost(base, trial)
    assert stats["quality_ci95"] is None
    assert stats["saving_ci95"] is None
    assert stats["observed_saving_ci95"][0] > 0
    assert stats["observed_saving_ci95"][1] == 0.5
    assert not stats["passes_cost_test"]


def test_frozen_experiment_can_be_recalculated_without_model_or_dataset(tmp_path):
    import hashlib
    import json
    import zipfile
    from pathlib import Path

    from scripts.adaptive_report import report

    root = Path(__file__).resolve().parents[2] / "docs/quality/evolution/adaptive"
    archive = root / "receipts.zip"
    assert (
        hashlib.sha256(archive.read_bytes()).hexdigest()
        == (root / "sha256.txt").read_text().strip()
    )
    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp_path)
    assert (
        hashlib.sha256((tmp_path / "plan.json").read_bytes()).hexdigest()
        == "c5e25f7815761393faffd5604e3a631bd058096743df3b33c62616514f963a07"
    )
    assert report(tmp_path) == json.loads((root / "report.json").read_bytes())
    plan = json.loads((tmp_path / "plan.json").read_bytes())
    plan["routes"][0][0] = "compact"
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    with pytest.raises(ValueError):
        report(tmp_path)
