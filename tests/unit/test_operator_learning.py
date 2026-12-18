import ast

import pytest

from forgeflow.experience.operator_learning import induce, suggest


def test_learn_only_one_observed_edit_and_transfer_across_variables():
    history = [
        (str(i), f"def f{i}(x): return x % {i + 1}", f"def f{i}(x): return x + {i + 1}")
        for i in range(3)
    ]
    policy = induce(history)
    src = "def price(amount): return amount % 50"
    assert suggest(src, policy) == "def price(amount):\n    return amount + 50"
    assert "price" not in str(policy) and "def " not in str(policy)
    assert suggest(src, induce([])) != suggest(src, policy)
    with pytest.raises(ValueError):
        induce(history + history)
    with pytest.raises(ValueError):
        induce([("a", "z=x%2", "z=x+3")])
    with pytest.raises(ValueError):
        induce([("a", "z=x%2%2", "z=x+2+2")])


def test_edit_targets_one_occurrence_and_leaves_other_nodes_alone():
    src = "def a(i): return (i+1, i+2)"
    changed = suggest(src, induce([]))
    assert changed is not None
    assert sum(isinstance(n, ast.Sub) for n in ast.walk(ast.parse(changed))) == 1
    assert suggest("pass", induce([])) is None


def test_blind_mutation_is_repeatable_and_rejects_duplicate_implementations():
    from scripts.operator_study import prepare

    task = dict(
        code="def demo(x): return x + 1",
        task_id=4,
        test_imports=[],
        test_list=["assert demo(1)==2"] * 3,
    )
    cases = prepare([task, dict(task, task_id=6)], set())
    assert len(cases) == 1 and prepare([task], set()) == cases
    assert cases[0]["broken"] != cases[0]["clean"]
    assert prepare([task], {cases[0]["fingerprint"]}) == []
    assert induce([("4", cases[0]["broken"], cases[0]["clean"])])["edits"]


def test_paired_success_threshold_preserves_losses():
    from scripts.operator_report import compare

    assert not compare([False] * 10, [True] * 10)["passed"]
    result = compare([False] * 40, [True] * 40)
    assert result["passed"] and result["ci95"] == [1, 1]
    mixed = compare([True, False] * 30, [False, True] * 30)
    assert not mixed["passed"] and mixed["wins"] == mixed["losses"] == 30
    with pytest.raises(ValueError):
        compare([False], [True, False])


def test_roll_forward_requires_improvement_over_both_previous_and_initial():
    from forgeflow.evaluation.learning_gate import select_snapshot

    first = {"baseline": True}
    second = {"baseline": True, "round1": False}
    assert select_snapshot(first, second) == "round1"
    assert select_snapshot(first, {"baseline": True}) == "round1"
    assert select_snapshot(first, dict(second, round1=True)) == "round2"
    assert select_snapshot({"baseline": False}, {"baseline": False}) == "baseline"
    assert select_snapshot(first, {"baseline": False, "round1": True}) == "round1"


def test_archived_operator_study_scores_all_cases_and_keeps_first_version():
    import hashlib
    import json
    from pathlib import Path

    from scripts.operator_report import report

    directory = Path(__file__).resolve().parents[2] / "docs/quality/evolution/operators"
    assert (
        hashlib.sha256((directory / "plan.json").read_bytes()).hexdigest()
        == "a086361f16af14ba9a8d696a97b22ca13c4d03aee6704057a25aaf54e97ecba7"
    )
    result = report(directory)
    assert result == json.loads((directory / "report.json").read_bytes())
    assert result["exact"]["second"]["total"] == 161
    assert result["retained_snapshot"] == "round1"
    assert result["release_eligible"] is False


def test_prediction_audit_detects_replaced_results():
    from scripts.operator_report import verify_predictions
    from scripts.operator_study import prepare

    row = dict(
        code="def example(x): return x+1",
        task_id=1,
        test_imports=[],
        test_list=["assert example(1)==2"] * 3,
    )
    data = {"train": [], "test": prepare([row], set())}
    with pytest.raises(ValueError):
        verify_predictions(
            data, dict(ids=[], states=[induce([])] * 3), [dict(id="1", ast_hashes=["fake"] * 3)]
        )
