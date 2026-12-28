"""A short local retry must still produce one safe, testable replacement body."""

import ast

import pytest

from forgeflow.runtime.function_repair import propose

SOURCE = {"a.py": b'def ratio(x, y):\n    """Return the adjusted ratio."""\n    pass\n'}
OUTER = "def ratio(x, y): return x / scale(x, y)\n"
UTILITY = """def scale(a, b):
    while b:
        a, b = b, a % b
    return a
"""


def retry(monkeypatch, result, *, enabled=True):
    monkeypatch.setenv("FF_LOCAL_BATCHING", "1")
    monkeypatch.setenv("FF_WORKSPACE_COMPACT_REPAIR", str(int(enabled)))
    sent = []
    tree, cost = propose(
        SOURCE,
        {"test": "AssertionError: hidden details"},
        "rewrite",
        lambda p: (sent.append(p) or result, 15),
    )
    assert cost == 15 and len(sent) == 1 and "hidden details" not in sent[0]
    return tree, sent[0]


@pytest.mark.parametrize("answer", [OUTER + UTILITY, UTILITY + OUTER])
def test_private_helper_can_be_eliminated_before_running_the_original_checks(monkeypatch, answer):
    tree, prompt = retry(monkeypatch, answer)
    assert tree and set(tree) == set(SOURCE)
    assert "short" in prompt.lower()
    output = ast.parse(tree["a.py"])
    assert ast.dump(output) == ast.dump(
        ast.parse('''def ratio(x, y):
    """Return the adjusted ratio."""
    a, b = x, y
    while b:
        a, b = b, a % b
    return x / a
''')
    )


def test_default_path_keeps_the_single_definition_contract(monkeypatch):
    tree, _ = retry(monkeypatch, OUTER + UTILITY, enabled=False)
    assert tree is None


@pytest.mark.parametrize(
    "answer",
    [
        OUTER + UTILITY + "print(1)",
        OUTER + "def scale(a, b): return missing(a)",
        OUTER + "def scale(a, b): return a.__class__",
        OUTER + "def scale(a, b): return scale(b, a)",
        OUTER + "def scale(x, b): return b",
        OUTER + "def scale(a, b):\n    x = a + b\n    return x",
        OUTER + "def scale(a, b):\n    if a: return a\n    return b",
        OUTER + "@wrap\ndef scale(a, b): return a",
        OUTER + "def scale(a, b=2): return a",
        OUTER + "def scale(a, b):\n    import os\n    return a",
        OUTER + "def scale(a, b):\n    global a\n    return b",
        OUTER + "def scale(a, b):\n    a[0] = b\n    return b",
        OUTER + "def scale(a, b): return open('x')",
        OUTER.replace("scale(x, y)", "scale(x, y) + scale(y, x)") + UTILITY,
        OUTER.replace("scale(x, y)", "scale(x(), y)") + UTILITY,
        OUTER.replace("ratio(x, y)", "ratio(y, x)") + UTILITY,
        OUTER.replace("x /", "x and") + UTILITY,
    ],
)
def test_untrusted_or_ambiguous_helpers_are_rejected(monkeypatch, answer):
    assert retry(monkeypatch, answer)[0] is None


@pytest.mark.parametrize("allowed,partial", [(True, True), (False, True), (True, False)])
def test_only_verified_improvements_can_teach_a_boundary_edit(allowed, partial):
    import json

    from forgeflow.runtime.verified_repairs import recover
    from forgeflow.skills.import_migration import Library

    original = {"a.py": b"def accepts(item, limit=10): pass\n", "other.py": b"unchanged = 'yes'\n"}
    tried = []

    def check(files):
        assert files["other.py"] == original["other.py"]
        text = files["a.py"]
        assert b"limit=10" in text
        tried.append(text)
        ok = b"item <= limit" in text
        return {
            "first": "" if ok or (partial and b"item < limit" in text) else "AssertionError",
            "other": "" if ok else "AssertionError",
        }

    result, state = recover(
        original,
        check,
        lambda *_: pytest.fail(),
        Library().to_json(),
        lambda *_: (),
        suggest=lambda p: ("def accepts(item, limit=10): return item < limit", 4),
        can_refine=lambda: allowed,
    )
    assert result.report["calls"] == 2
    if partial and allowed:
        assert result.report["attempts"][-1]["outcome"] == "verified"
        assert result.report["attempts"][-1]["action"] == "Lt>LtE"
        assert b"item <= limit" in result.files["a.py"]
        assert list(json.loads(state)["edits"].values()) == ["Lt>LtE"]
        assert "item" not in state
    else:
        assert result.files == original and not json.loads(state).get("edits")
        assert not any(b"item <= limit" in candidate for candidate in tried)


def test_search_preserves_decorators_signatures_and_return_annotations():
    from forgeflow.experience.edit_search import candidates

    code = b"@register(1)\ndef level(x: int = 3) -> T[2]:\n    return x > 4\n"
    edits = candidates({"a.py": code}, {}, limit=10)
    assert edits
    assert all(edit.data.splitlines()[:2] == code.splitlines()[:2] for edit in edits)


@pytest.mark.parametrize("limit", [2, 3])
def test_workspace_only_refines_with_room_for_another_real_check(tmp_path, monkeypatch, limit):
    from forgeflow.experience.workspace_examples import Notebook
    from forgeflow.runtime.execution_budget import ExecutionBudget, current_budget
    from forgeflow.runtime.workspace_learning import migrate
    from forgeflow.skills.import_migration import Library

    for flag in ("LOCAL_BATCHING", "WORKSPACE_FUNCTION_REPAIR", "WORKSPACE_COMPACT_REPAIR"):
        monkeypatch.setenv("FF_" + flag, "1")
    monkeypatch.setenv("FF_WORKSPACE_PLAN", "0")
    inputs = {"p.py": b"def within(a, b): pass\n"}
    prompts = []

    def generate(prompt, events):
        prompts.append(prompt)
        events.append({"predicted_n": 9})
        return "def within(a, b): return a < b", 16

    def check(files, checks, image):
        src = files["p.py"]
        return {
            "example": "" if b"return a" in src else "AssertionError",
            "extra": "" if b"a <= b" in src else "AssertionError: hidden",
        }

    monkeypatch.setattr("forgeflow.runtime.local_inference.complete", generate)
    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.check_sources", check)
    budget = ExecutionBudget(tool_limit=limit, model_limit=2)
    token = current_budget.set(budget)
    try:
        _, report, _ = migrate(
            tmp_path,
            Library().to_json(),
            "run",
            Notebook(tmp_path, "t", "owner"),
            (inputs, {}, {"example": "secret", "extra": "secret"}, "image"),
        )
    finally:
        current_budget.reset(token)
    assert budget.model_calls == report["calls"] == len(report["inference"]) == 2
    assert budget.tool_calls == limit
    assert (report["outcome"] == "verified") == (limit == 3)
    assert "smallest correction" in prompts[0] and "shortest" in prompts[1]
    assert all("secret" not in p and "hidden" not in p for p in prompts)


@pytest.mark.parametrize("sign", ["+", "-"])
def test_repeated_failed_formula_can_reuse_its_own_scale_only_after_partial_success(sign):
    from forgeflow.runtime.verified_repairs import recover
    from forgeflow.skills.import_migration import Library

    initial = {"a.py": b"def adjust(q): pass\n"}
    first = {"a.py": b"def adjust(q): return q - 1\n"}
    wanted = f"return q * 7 {sign} 7".encode()

    def check(tree):
        passed = wanted in tree["a.py"]
        return {
            "one": "" if passed or tree == first else "AssertionError",
            "two": "" if passed else "AssertionError",
        }

    result, _ = recover(
        initial,
        check,
        lambda *_: pytest.fail(),
        Library().to_json(),
        lambda *_: (),
        suggest=lambda p: ("def adjust(q): return q * 7 + 1", 10),
        select_edits=lambda: [("expression", first)],
        can_refine=lambda: True,
    )
    assert result.report["outcome"] == "verified"
    assert wanted in result.files["a.py"]
    assert result.report["calls"] == 2 and len(result.report["attempts"]) <= 5
