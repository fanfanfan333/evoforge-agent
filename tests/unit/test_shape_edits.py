"""Small alternatives must be derived from the current function alone."""

import ast

import pytest

from forgeflow.runtime import edit_plan


def source(doc, args="items"):
    return {"example.py": f'def process({args}):\n    """{doc}"""\n    pass\n'.encode()}


@pytest.mark.parametrize(
    ("doc", "text"),
    [
        ("Sort numeric strings in descending order in this list.", "int"),
        ("Sort a list of prices stored as decimal strings in numerical order.", "float"),
    ],
)
def test_numeric_order_can_keep_or_convert_representation(doc, text):
    plan = edit_plan.plan(source(doc))
    assert plan and len(plan.choices) == 2
    changes = [tree["example.py"].decode() for _, tree in plan.choices]
    assert any(f"key={text}" in row for row in changes)
    assert any(f"map({text}," in row for row in changes)
    assert all(("reverse=True" in row) == ("descending" in doc) for row in changes)


@pytest.mark.parametrize(
    "doc",
    [
        "Sort strings in a list by length.",
        "Sort numerical strings in a list without sorted().",
        "Return all records from the list in increasing order.",
    ],
)
def test_numeric_order_avoids_unrelated_or_restricted_sorting(doc):
    plan = edit_plan.plan(source(doc))
    if plan:
        assert all(b"map(int," not in tree["example.py"] for _, tree in plan.choices)


@pytest.mark.parametrize("op", ["min", "max", "sum"])
def test_model_can_choose_between_flat_and_per_row_reductions(op):
    plan = edit_plan.plan(source(f"Compute the {op} of all elements in this nested list."))
    assert plan and len(plan.choices) == 2
    for _, tree in plan.choices:
        parsed = ast.parse(tree["example.py"])
        assert isinstance(parsed.body[0].body[-1], ast.Return)
        assert op.encode() + b"(" in tree["example.py"]
        assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(parsed))


def test_reduction_rejects_ambiguous_or_shadowed_inputs():
    for doc, args in [
        ("Find the max of a nested list ignoring negative values.", "values"),
        ("Find the sum of all values in the matrix.", "sum"),
        ("Return the original nested list together with the minimum and the maximum.", "items"),
        ("First sort each list of lists and then return the maximum.", "items"),
    ]:
        plan = edit_plan.plan(source(doc, args))
        assert not plan or not any(name.startswith("reduction/") for name, _ in plan.choices)


@pytest.mark.parametrize(
    "expr",
    [
        "[[a for a, _ in items], [b for _, b in items]]",
        "[[row[0] for row in items], [r[1] for r in items]]",
    ],
)
def test_column_projections_can_handle_an_unknown_number_of_columns(monkeypatch, expr):
    from forgeflow.runtime import local_inference

    files = source("Turn each column of the list of lists into one row.")
    monkeypatch.setattr(local_inference, "complete", lambda *a, **kw: (expr, 24))
    proposals, _ = edit_plan.select(edit_plan.plan(files), files, [])
    assert proposals[0][0] == "expression"
    assert b"zip(*items)" in proposals[1][1]["example.py"]


@pytest.mark.parametrize(
    "expr",
    [
        "[[r[1] for r in items], [r[0] for r in items]]",
        "[[r[0] for r in items if r], [r[1] for r in items]]",
        "[[r[0] for r in items], [r[1] for r in other]]",
    ],
)
def test_no_generalization_after_reordering_filtering_or_mixing_inputs(monkeypatch, expr):
    from forgeflow.runtime import local_inference

    files = source("Turn each column of the list of lists into one row.")
    monkeypatch.setattr(local_inference, "complete", lambda *a, **kw: (expr, 24))
    proposals, _ = edit_plan.select(edit_plan.plan(files), files, [])
    assert len(proposals) == 1


def test_invalid_component_guards_come_from_generated_predicate(monkeypatch):
    from forgeflow.runtime import local_inference

    files = source(
        "Check whether the input contains two numeric fields with up to three trailing digits.",
        "part",
    )
    plan = edit_plan.plan(files)
    expression = (
        "part.count(':') == 1 and part.split(':')[1].isdigit() and len(part.split(':')[1]) == 3"
    )
    monkeypatch.setattr(local_inference, "complete", lambda *a, **kw: (expression, 24))
    proposals, cost = edit_plan.select(plan, files, [])
    assert cost == 24 and proposals[0][0] == "expression"
    assert len(proposals) <= 3
    changes = [tree["example.py"] for _, tree in proposals[1:]]
    assert any(b"<= 3" in code and b"[0]" in code and b"isdigit" in code for code in changes)
    assert all(b".split(':')" in code for code in changes)
