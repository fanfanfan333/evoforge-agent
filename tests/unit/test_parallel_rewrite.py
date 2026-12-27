"""Retries must keep ownership, budget accounting and the verification order."""

import threading

import pytest

from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.execution_budget import ExecutionBudget, current_budget
from forgeflow.runtime.workspace_learning import migrate
from forgeflow.skills.import_migration import Library


@pytest.mark.parametrize("budget_size", [1, 2])
def test_existing_single_function_parallelism_respects_available_calls(
    monkeypatch, tmp_path, budget_size
):
    for flag in (
        "LOCAL_BATCHING",
        "WORKSPACE_PLAN",
        "WORKSPACE_FUNCTION_REPAIR",
        "WORKSPACE_PARALLEL_REWRITE",
    ):
        monkeypatch.setenv("FF_" + flag, "1")
    files = {"p.py": b"def normalize(text):\n    value = text.lower()\n    return value\n"}
    budget = ExecutionBudget(model_limit=budget_size)
    sync = threading.Barrier(2, timeout=3)

    def generate(prompt, events):
        assert budget.model_calls == budget_size
        if budget_size > 1:
            sync.wait()
        events.append({"name": "attempt"})
        return "def normalize(text): return text.strip()", 9

    def check(tree, checks, image):
        return {"example": "" if b"strip" in tree["p.py"] else "AssertionError"}

    monkeypatch.setattr("forgeflow.runtime.local_inference.complete", generate)
    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.check_sources", check)
    token = current_budget.set(budget)
    try:
        _, report, _ = migrate(
            tmp_path,
            Library().to_json(),
            "r",
            Notebook(tmp_path, "t", "owner"),
            (files, {}, {"example": "private"}, "image"),
        )
    finally:
        current_budget.reset(token)
    assert report["outcome"] == "verified"
    assert budget.model_calls == report["calls"] == len(report["inference"]) == budget_size
    assert report["tokens"] == 9 * budget_size


@pytest.mark.parametrize(
    ("pair", "passing", "expected", "expected_calls"),
    [
        (True, "short", ["expression"], 1),
        (True, "minimal", ["expression", "minimal"], 3),
        (True, "rewrite", ["expression", "minimal", "rewrite"], 3),
        (True, "spare_error", ["expression", "minimal"], 3),
        (True, "lead_error", ["expression", "minimal", "rewrite"], 3),
        (True, "neither", ["expression", "minimal", "rewrite"], 3),
        (False, "minimal", ["expression", "minimal"], 2),
    ],
)
def test_independent_retries(monkeypatch, tmp_path, pair, passing, expected, expected_calls):
    for flag in ("LOCAL_BATCHING", "WORKSPACE_PLAN", "WORKSPACE_FUNCTION_REPAIR"):
        monkeypatch.setenv("FF_" + flag, "1")
    monkeypatch.setenv("FF_WORKSPACE_PARALLEL_REWRITE", str(int(pair)))
    files = {"p.py": b'def advance(x):\n    """Compute the next valid value."""\n    pass\n'}
    sync = threading.Barrier(2, timeout=3)
    ran = []
    budget = ExecutionBudget(model_limit=3)

    def generate(prompt, events, *, expression=False):
        assert "unpublished" not in prompt
        if expression:
            events.append({"name": "short"})
            return "x+1", 10
        label = "minimal" if "smallest correction" in prompt else "rewrite"
        if pair:
            assert budget.model_calls == 3
            sync.wait()
        if (passing, label) in {("spare_error", "rewrite"), ("lead_error", "minimal")}:
            from forgeflow.models.provider import OpenAICompatibleError

            raise OpenAICompatibleError("provider did not return measurements")
        events.append({"name": label})
        return "def advance(x): return x + " + ("2" if label == "minimal" else "3"), 20

    def check(tree, checks, image):
        body = tree["p.py"]
        ran.append(body)
        ok = {
            "short": b"x + 1",
            "minimal": b"x + 2",
            "rewrite": b"x + 3",
            "neither": b"invalid",
            "lead_error": b"x + 3",
            "spare_error": b"x + 2",
        }[passing] in body
        return {"one": "", "two": "" if ok else "AssertionError"}

    monkeypatch.setattr("forgeflow.runtime.local_inference.complete", generate)
    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.check_sources", check)
    token = current_budget.set(budget)
    try:
        _, report, _ = migrate(
            tmp_path,
            Library().to_json(),
            "r",
            Notebook(tmp_path, "t", "owner"),
            (files, {}, {"one": "unpublished", "two": "unpublished"}, "image"),
        )
    finally:
        current_budget.reset(token)
    assert budget.model_calls == report["calls"] == expected_calls
    if passing.endswith("_error"):
        assert report["tokens"] == 30 and len(report["inference"]) == 2
        assert report["outcome"] == "verified"
        assert report["calls"] > len(report["inference"])
        assert [a["action"] for a in report["attempts"]] == expected
        return
    assert report["tokens"] == 10 + (expected_calls - 1) * 20
    assert [e["name"] for e in report["inference"]] == ["short", "minimal", "rewrite"][
        :expected_calls
    ]
    assert [a["action"] for a in report["attempts"]] == expected
    assert ran[0] == files["p.py"] and len(ran) == budget.tool_calls == 1 + len(expected)
    assert (report["outcome"] == "verified") == (passing != "neither")
