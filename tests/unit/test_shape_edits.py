"""Small alternatives must be derived from the current function alone."""

import ast

import pytest

from forgeflow.runtime import edit_plan


def source(doc, args="items"):
    return {"example.py": f'def process({args}):\n    """{doc}"""\n    pass\n'.encode()}


@pytest.mark.parametrize(
    ("loop", "want"),
    [
        (
            "for i in range(len(samples)):\n        if samples[i] >= target:\n            return i",
            "_value >= target",
        ),
        (
            "size = len(samples)\n    for j in range(size):\n        level = samples[j]\n        if target < level:\n            return j",
            "target < _value",
        ),
        (
            "for i in len(samples):\n        if samples[i] == target:\n            return i",
            "_value == target",
        ),
    ],
)
def test_reconstruct_index_returning_loops_from_source(loop, want):
    text = f'def locate(samples, target):\n    """Return the first matching position."""\n    {loop}\n    return len(samples) + 1\n'
    plan = edit_plan.plan({"m.py": text.encode()})
    assert plan and len(plan.choices) == 2
    for action, files in plan.choices:
        assert action.startswith("position/")
        code = files["m.py"].decode()
        assert want in code and "enumerate(samples)" in code
        assert "Return the first matching position." in code
        assert ast.parse(code).body[0].args.args[1].arg == "target"


@pytest.mark.parametrize(
    "loop",
    [
        "for i in range(3):\n        if samples[i] >= target:\n            return i",
        "for i in range(len(samples)):\n        if samples[i] > target and target > 0:\n            return i",
        "for i in range(len(samples)):\n        if samples[i] >= target:\n            return samples[i]",
        "for i in range(len(samples)):\n        print(i)\n        if samples[i] >= target:\n            return i",
        "for i in range(len(samples)):\n        if samples[i] >= target:\n            return i + 1",
    ],
)
def test_position_inference_does_not_drop_loop_constraints(loop):
    code = f"def locate(samples, target):\n    {loop}\n    return len(samples)\n"
    option = edit_plan.plan({"m.py": code.encode()})
    assert not option or all(not name.startswith("position/") for name, _ in option.choices)


@pytest.mark.parametrize(
    ("doc", "expression", "wanted"),
    [
        (
            "Remove invalid entries from a list.",
            "tuple([a for a in items if a])",
            "[a for a in items if a]",
        ),
        ("Filter a list of strings.", "tuple(s for s in items if s)", "[s for s in items if s]"),
        (
            "Count negative and positive observations.",
            "sum(v<0 for v in items)+sum(v>0 for v in items)",
            "(sum((v < 0 for v in items)), sum((v > 0 for v in items)))",
        ),
    ],
)
def test_alternative_result_shapes_keep_the_original_proposal(monkeypatch, doc, expression, wanted):
    from forgeflow.runtime import local_inference

    files = source(doc)
    monkeypatch.setattr(local_inference, "complete", lambda *a, **kw: (expression, 11))
    proposals, cost = edit_plan.select(edit_plan.EditPlan("expression", ()), files, [])
    assert cost == 11 and len(proposals) == 2
    assert proposals[0] == ("expression", edit_plan._expression(files, expression))
    assert proposals[1][1] == edit_plan._expression(files, wanted)


@pytest.mark.parametrize(
    ("doc", "expression"),
    [
        ("Filter into a tuple.", "tuple(a for a in items if a)"),
        ("Filter a list into a tuple.", "tuple(a for a in items if a)"),
        ("Sort the list.", "tuple(a for a in items)"),
        (
            "Total count of positives and negatives.",
            "sum(x>0 for x in items)+sum(x<0 for x in items)",
        ),
        ("Count several groups.", "sum(items)+2"),
        ("Count several groups.", "sum(x for x in items)+sum(f(y) for y in items)"),
    ],
)
def test_ambiguous_shapes_stay_unchanged(doc, expression):
    from forgeflow.runtime.sequence_edits import result_shape

    fn = ast.parse(source(doc)["example.py"]).body[0]
    assert not result_shape(fn, ast.parse(expression, mode="eval").body)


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
