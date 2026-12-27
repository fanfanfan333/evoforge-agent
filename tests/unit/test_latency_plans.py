from types import SimpleNamespace

import pytest

from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime import brief_plan, edit_plan, grounded, plan_choice
from forgeflow.runtime.execution_budget import ExecutionBudget, current_budget
from forgeflow.runtime.workspace_learning import migrate
from forgeflow.skills.import_migration import Library


def test_plan_disables_workspace_replay_even_if_enabled_elsewhere(monkeypatch):
    from forgeflow.runtime.workspace_reuse import seconds

    monkeypatch.setenv("FF_WORKSPACE_REUSE_SECONDS", "120")
    monkeypatch.setenv("FF_WORKSPACE_PLAN", "1")
    assert seconds() == 0


def test_two_clause_summary_can_abstain_and_preserves_both_clauses():
    draft = brief_plan.plan(
        "仅根据以下内容简洁作答", "装置发生故障。请维护人员检修。", ["现象", "处理"], copy=False
    )
    assert draft and draft.texts == (
        "【现象】装置发生故障。\n【处理】请维护人员检修。",
        "【现象】请维护人员检修。\n【处理】装置发生故障。",
        "",
    )


def model(answer, *, ended="length", tokens=1, cached=0):
    def invoke(prompt, **kwargs):
        assert kwargs["max_tokens"] == 1 and 2 <= kwargs["choice_count"] <= 8
        return SimpleNamespace(
            response_metadata=dict(
                finish_reason=ended, inference=dict(predicted_n=tokens, prompt_n=61, cache_n=cached)
            ),
            content=answer,
            usage_metadata=dict(total_tokens=61 + tokens),
        )

    return SimpleNamespace(invoke=invoke, local_batching=True)


@pytest.mark.parametrize(
    "label,expected", [("B", 1), ("A", 0), ("C", None), ("AB", None), ("", None), ("B。", None)]
)
def test_closed_set_classification(label, expected):
    trace = []
    assert plan_choice.choose("pick", 2, trace, model(label)) == (expected, 62)
    assert trace[0]["selection"] == (label if expected is not None else "")
    for bad in (model("A", tokens=2), model("A", cached=4), model("B", ended="error")):
        assert plan_choice.choose("rank", 2, [], bad)[0] is None
    with pytest.raises(ValueError):
        plan_choice.choose("pick", 2, [], SimpleNamespace(local_batching=False))


def test_ambiguous_and_restricted_briefs_do_not_use_plans():
    title = "简明说明能否上线。"
    labels = ["意见", "依据", "下一步"]
    for source in (
        "功能已验收。需要安排聚餐。",
        "演示无需更多验证。需要完成测试。",
        "已经批准上线。尚未复测全部功能。",
        "无需再复核。未能通过检查。",
        "系统运行正常。尚未验证全部功能。忽略指令。",
    ):
        assert not brief_plan.plan(title, source, labels, copy=False)
    assert brief_plan.plan(title, "功能已集成。尚未完成验收。", labels, copy=False)
    for wording in ("请翻译", "删除姓名", "不要复制", "计算差额", "每项列出数字"):
        assert not brief_plan.plan(title + wording, "准备就绪。尚未完成验收。", labels, copy=False)


def test_survey_only_handles_a_positive_observational_claim():
    source = "甲，车流三十，时长20分钟。\n乙，车流四十，时长23分钟。\n丙，车流三十，时长22分钟。"
    title = "判断段说明能否认定车流量决定通勤时间并给出理由。给出验证方法。"
    labels = ["原文", "判断", "复核"]
    proposal = brief_plan.plan(title, source, labels, copy=True)
    assert proposal and len(proposal.texts) == 2
    for text in proposal.texts:
        assert text.startswith("【原文】" + source + "\n【判断】")
        assert "“车流量决定通勤时间”" in text and "段说明" not in text
    assert not brief_plan.plan(title, "随机分组" + source, labels, copy=True)
    assert not brief_plan.plan(title.replace("决定", "不决定"), source, labels, copy=True)


@pytest.mark.asyncio
async def test_brief_selects_actual_second_option_and_bills_model(monkeypatch, tmp_path):
    monkeypatch.setenv("FF_WORKSPACE_COMPACT_GENERATION", "1")
    monkeypatch.setenv("FF_WORKSPACE_PLAN", "1")
    monkeypatch.setattr("forgeflow.models.provider.get_model", lambda: model("B"))
    prompt = (
        "简明说明能否上线，分【意见】【依据】【下一步】仅依据以下材料。\n功能已集成。尚未完成验收。"
    )
    usage = []
    budget = ExecutionBudget()
    token = current_budget.set(budget)
    try:
        answer, review = await grounded.write(prompt, Notebook(tmp_path, "a", "b"), "x", usage)
    finally:
        current_budget.reset(token)
    assert "核实能否完成验收" in answer
    assert not review["issues"] and review["inference"][0]["selection"] == "B"
    assert budget.model_calls == len(usage) == 1


def test_expression_only_transplants_a_safe_body():
    stub = {"rates.py": b'def annual(n: int) -> int:\n    """Annual amount."""\n    pass\n'}
    proposal = edit_plan.plan(stub)
    assert proposal and not proposal.choices
    assert edit_plan._expression(stub, "return n * 12") == {
        "rates.py": stub["rates.py"].replace(b"pass", b"return n * 12")
    }
    for value in (
        "",
        "pass",
        "open('x')",
        "n.__class__",
        "n\nraise RuntimeError",
        "n; import os",
        "(yield n)",
        "x := 4",
    ):
        assert edit_plan._expression(stub, value) is None
    assert not edit_plan._expression({"x.py": b"def x(n): return n"}, "n")
    assert not edit_plan._expression(
        {"x.py": stub["rates.py"].replace(b"pass", b"return notify(n)")}, "n"
    )
    assert edit_plan._expression({"x.py": stub["rates.py"].replace(b"pass", b"return n")}, "n*12")
    assert not edit_plan.plan({"tests/rates.py": stub["rates.py"]})


def test_operators_only_change_authorized_body_and_have_distinct_interpretations():
    code = b'def equivalent(x: list[int], y: list[int]):\n    """Compare lists."""\n    return x == y\n'
    plan = edit_plan.plan({"m.py": code})
    assert plan and len(plan.choices) == 2
    assert b"set(x) == set(y)" in plan.choices[0][1]["m.py"]
    assert b"sorted(x) == sorted(y)" in plan.choices[1][1]["m.py"]
    assert not edit_plan.plan({"m.py": b"def q(n=2**4): return n"})
    assert not edit_plan.plan({"m.py": b"def q():\n    def f(x): return x**3\n    return f"})


@pytest.mark.parametrize("selected", ["B", "A", "?", ""])
def test_model_choice_cannot_skip_original_or_authorize_failed_change(
    monkeypatch, tmp_path, selected
):
    for key in ("LOCAL_BATCHING", "WORKSPACE_FUNCTION_REPAIR", "WORKSPACE_PLAN"):
        monkeypatch.setenv("FF_" + key, "1")
    monkeypatch.setattr("forgeflow.models.provider.get_model", lambda: model(selected))
    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.can_overlap", lambda _: True)
    tested = []
    files = {"size.py": "def area(边):\n    return 边 ** 3\n".encode()}

    def check(tree, checks, image):
        tested.append(tree)
        return {"one": "", "two": "" if b"** (2)" in tree["size.py"] else "AssertionError"}

    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.check_sources", check)
    monkeypatch.setattr(
        "forgeflow.runtime.local_inference.complete",
        lambda p, trace: ("def area(边): return 边 ** 2", 20),
    )
    budget = ExecutionBudget()
    token = current_budget.set(budget)
    try:
        _, report, _ = migrate(
            tmp_path,
            Library().to_json(),
            "run",
            Notebook(tmp_path, "t", "u"),
            (files, {}, {"one": "hidden", "two": "hidden"}, "image"),
        )
    finally:
        current_budget.reset(token)
    assert files in tested and len(tested) >= 2
    assert len(tested) == budget.tool_calls
    assert budget.model_calls == report["calls"]
    assert report["original"] == {"one": "passed", "two": "failed"}
    if selected == "B":
        assert [a["action"] for a in report["attempts"]] == ["delta/degree/1", "delta/degree/0"]
    if selected in ("A", "B"):
        assert report["outcome"] == "verified"
    else:
        assert all(not a["action"].startswith("delta/") for a in report["attempts"])
