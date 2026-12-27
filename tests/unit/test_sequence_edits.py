import ast
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from pydantic import SecretStr

from forgeflow.models.provider import OpenAICompatibleChatModel
from forgeflow.runtime import edit_plan
from forgeflow.runtime.input_scope import InputReferenceError, prepare_input_scope


def test_local_label_grammar_is_bounded():
    model = OpenAICompatibleChatModel(
        base_url="http://127.0.0.1:8080/v1",
        api_key=SecretStr("example"),
        model="local",
        local_batching=True,
    )
    for width in (2, 3, 8):
        payload = model._payload(
            [HumanMessage(content="A顺序 B逆序。只答字母")],
            None,
            {"choice_count": width, "max_tokens": 1},
        )
        assert payload["prompt"] == "A顺序 B逆序\n答：" and "messages" not in payload
        assert payload["grammar"] == f"root ::= [A-{chr(64 + width)}]"
        assert payload["cache_prompt"] is False
    for invalid in (0, 9, True, "2", 1.5):
        with pytest.raises(ValueError):
            model._payload(
                [HumanMessage(content="choose")], None, {"choice_count": invalid, "max_tokens": 1}
            )
    with pytest.raises(ValueError):
        model._payload([], None, {"choice_count": 4, "max_tokens": 8})
    model.local_batching = False
    assert "grammar" not in model._payload([], None, {"choice_count": 2, "max_tokens": 1})


def test_worker_pool_does_not_keep_the_callers_context():
    from contextvars import ContextVar

    from forgeflow.runtime.workspace_learning import _candidates, serve_candidates

    caller = ContextVar("current-user", default="unknown")
    caller.set("user")
    with serve_candidates(2):
        with _candidates(2) as first, _candidates(1) as second:
            assert first is second
            assert first.submit(caller.get).result(timeout=2) == "unknown"
        with pytest.raises(RuntimeError), serve_candidates(2):
            pass
    with pytest.raises(RuntimeError):
        first.submit(str, "closed")


@pytest.mark.asyncio
async def test_preparation_is_private_to_one_authorized_request(monkeypatch, tmp_path):
    from forgeflow.runtime import workspace_learning as work

    principal = SimpleNamespace(tenant_id="team", user_id="owner", role="viewer")
    task = SimpleNamespace(intent="private", context={"_workspace_practice": "migration"})
    calls = []
    monkeypatch.setattr(work, "notebook", lambda *a: tmp_path)
    monkeypatch.setattr(work, "projects", lambda role, key: calls.append((role, key)) or {})
    monkeypatch.setattr(work, "load_project", lambda path: pytest.fail("read denied project"))
    assert work.prepare(task, principal) is None
    with work.serve_candidates(2):
        opening = work.prepare(task, principal)
        assert opening.book.result(2) == tmp_path
        assert calls == []
        with pytest.raises(ValueError, match="项目不可用"):
            await work.execute(task, principal, "run", opening=opening)
        for field in ("tenant_id", "user_id", "role"):
            changed = SimpleNamespace(**{**vars(principal), field: "another"})
            with pytest.raises(ValueError, match="输入范围"):
                await work.execute(task, changed, "run", opening=opening)
        task.intent = "changed"
        with pytest.raises(ValueError, match="输入范围"):
            await work.execute(task, principal, "run", opening=opening)
    assert calls == [("viewer", "private")]
    assert task.context == {"_workspace_practice": "migration"}


@pytest.mark.parametrize(
    "signature,doc,ops",
    [
        ("readings", "Check whether a sequence is strictly descending.", (b" < ", b" > ")),
        ("temps", "Check whether a tuple is monotonic.", (b" <= ", b" >= ")),
        ("data, size", "Count equal unordered pairs in the array.", (b" != ", b" == ")),
    ],
)
def test_pairwise_quantifiers_leave_the_relation_to_the_selector(signature, doc, ops):
    code = f'def metric({signature}):\n    """{doc}"""\n    pass\n'.encode()
    plan = edit_plan.plan({"values.py": code})
    assert plan and len(plan.choices) == 2
    for (_, tree), op in zip(plan.choices, ops, strict=True):
        candidate = tree["values.py"]
        assert candidate.startswith(code.split(b"pass")[0]) and op in candidate
        if "size" in signature:
            assert b"range(_i + 1, size)" in candidate
        else:
            assert b"zip(" in candidate


@pytest.mark.parametrize(
    "signature,doc",
    [
        ("seq", "Check whether a list is sorted by key."),
        ("seq, threshold", "Count equal unordered pairs in a list."),
        ("items, n", "Count ordered pairs of items from this list."),
        ("seq, n", "Count unordered pairs of values whose sum is positive in the array."),
        ("zip", "Check whether a list is sorted."),
    ],
)
def test_ambiguous_comparisons_keep_expression_fallback(signature, doc):
    code = f'def metric({signature}):\n    """{doc}"""\n    pass\n'.encode()
    plan = edit_plan.plan({"metric.py": code})
    assert plan and not plan.choices


def test_limited_order_preserves_interface_projection_and_restrictions():
    code = b'''def recent(events, count):
    """Return a list of the first count events in ascending order without sorting builtins."""
    return events[0] if events[0][2] < events[1][2] else events[1]
'''
    plan = edit_plan.plan({"m.py": code})
    assert plan and len(plan.choices) == 2
    for label, tree in plan.choices:
        new = tree["m.py"]
        assert new.startswith(code.split(b"    return")[0])
        nodes = list(ast.walk(ast.parse(new)))
        assert not any(isinstance(n, ast.Name) and n.id == "sorted" for n in nodes)
        assert b"_x[2]" in new and b"[:count]" in new
        assert (b" > " in new) == label.endswith("descending")
        assert b"events.insert" not in new


def test_stable_and_singleton_edits_are_distinct_and_keep_neighbours():
    files = {
        "m.py": b'CODE = 3\ndef clean(records):\n    """Return distinct records in a list."""\n    pass\n'
    }
    plan = edit_plan.plan(files)
    assert plan and len(plan.choices) == 2
    first, second = (tree["m.py"] for _, tree in plan.choices)
    assert b"not in" in first and b".count(" in second
    assert first.startswith(b"CODE = 3") and second.startswith(b"CODE = 3")
    assert b"pass" in files["m.py"]


@pytest.mark.parametrize(
    "doc",
    [
        "Sort this list in place.",
        "Check whether a list is sorted.",
        "Print a sorted sequence.",
        "Sort and remove duplicates from a list.",
    ],
)
def test_ambiguous_contracts_keep_normal_repair(doc):
    code = f'def arrange(items):\n    """{doc}"""\n    return items.copy()\n'
    assert not edit_plan.plan({"p.py": code.encode()})


@pytest.mark.parametrize(
    "doc,answer,expected",
    [
        ("Is a contiguous part present?", "pattern in series", b"series[_i:_i + len(pattern)]"),
        (
            "Check contiguous data.",
            "all(c in pattern for c in series)",
            b"len(pattern) - len(series)",
        ),
        ("Split a path into tokens.", "''.join([x for x in series])", b"return [x for x"),
        ("Combine into a flat tuple.", "tuple(zip(series, pattern))", b"for _item in _row"),
    ],
)
def test_shape_alternative_preserves_original_model_result(monkeypatch, doc, answer, expected):
    files = {"f.py": f'def scan(series, pattern):\n    """{doc}"""\n    pass\n'.encode()}
    monkeypatch.setattr("forgeflow.runtime.local_inference.complete", lambda *a, **k: (answer, 18))
    edits, cost = edit_plan.select(edit_plan.EditPlan("prompt", ()), files, [])
    assert cost == 18 and [k for k, _ in edits] == ["expression/shape", "expression"]
    assert expected in edits[0][1]["f.py"]
    assert edits[1][1] == edit_plan._expression(files, answer)
    assert files["f.py"].endswith(b"pass\n")


@pytest.mark.parametrize(
    "doc,answer",
    [
        ("Check non-contiguous membership.", "keys in rows"),
        ("Check contiguous data.", "all(x in rows for x in keys if x)"),
        ("Check contiguous data.", "all(x in rows for y in keys)"),
        ("Check contiguous data.", "all(x in rows for x in rows)"),
        ("Check contiguous data.", "other in rows"),
        ("Return matching pairs.", "list(zip(rows, keys))"),
        ("Split a line into words.", "' '.join([x for x in rows])"),
    ],
)
def test_uncertain_shapes_are_left_to_the_model(doc, answer):
    from forgeflow.runtime.sequence_edits import sequence_shape

    fn = ast.parse(f'def f(rows, keys):\n    """{doc}"""\n    pass').body[0]
    assert sequence_shape(fn, ast.parse(answer, mode="eval").body) is None


@pytest.mark.asyncio
async def test_no_resource_lookup_still_rejects_malformed_inputs_and_missing_lineage(monkeypatch):
    def unexpected():
        raise AssertionError("unrelated document or resource store opened")

    monkeypatch.setattr("forgeflow.documents.store.DocArtifactStore", unexpected)
    monkeypatch.setattr("forgeflow.resources.service.get_resource_service", unexpected)
    ctx = SimpleNamespace(tenant_id="owner", user_id="user")
    for invalid in ({"resources": [1]}, {"skill_ids": [""]}, {"parent_run_id": 33}):
        with pytest.raises(InputReferenceError):
            await prepare_input_scope(SimpleNamespace(context=invalid), ctx)
    scope = await prepare_input_scope(
        SimpleNamespace(context={"continued_from_artifact_ref": "absent"}), ctx
    )
    assert not scope.resources and not scope.inherited_inputs and scope.fingerprint_missing
