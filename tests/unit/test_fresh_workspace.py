"""No model needed for auditing the archived runs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from forgeflow.experience.brief_transfer import prior_conflicts
from forgeflow.experience.strategy import record
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.claim_checks import conflicts
from forgeflow.runtime.function_repair import local_hypothesis
from forgeflow.runtime.grounded import repeats_instructions, violations, write
from forgeflow.runtime.measurements import compare_report, reconcile
from scripts.transfer_study import evaluate

ROOT = Path("docs/quality/evolution")
OUT = ROOT / "fresh"


@pytest.mark.parametrize(
    "source,bad,good",
    [
        ("甲组通过 3 题，乙组通过 8 题。", "甲组通过 8 题，乙组通过 3 题。", "乙组通过 8 题。"),
        (
            "本次测试 61 通过、4 跳过。",
            "测试共执行61项，其中61项通过。",
            "有跳过项，不应据此确定总量。",
        ),
        (
            "原版失败 7 例，回归 2 例。新版失败 5 例，回归 3 例。",
            "失败与回归数量上升",
            "失败数下降，回归数增加。",
        ),
        ("分拣流程均完成 27 件。", "新流程是提升效率的核心因素。", "无法说明哪个流程有显著贡献。"),
        ("共 22 个通过 14 个。", "所有对象均未通过。", "并非所有对象均未通过。"),
        ("业务流程使用模拟数据。", "已通过生产验证。", "不代表已通过生产验证。"),
        ("没有模型调用记录。", "此方案零成本。", "没有记录不等于零成本。"),
        ("发货耗时 6 小时。", "发货耗时可接受。", "无法判断耗时是否可接受。"),
        ("存在失败记录。", "已经查明根因为接口。", "需排查接口是否异常。"),
        ("基线复跑也失败。", "失败与测试环境无关。", "尚不能确定是否与环境有关。"),
        ("未取得有效配对。", "测量系统存在根本性失效。", "建议检查配对是否遗漏。"),
        (
            "延迟达到上限，验收失败。",
            "达到上限，导致验收失败。",
            "尚需排查是否达到上限导致验收失败。",
        ),
        ("教学前答对 5 题。", "未提供基线数据。", "没有独立对照组。"),
        ("Can a 19 year old apply?", "未成年人的申请流程。", "需核实年龄要求。"),
    ],
)
def test_semantic_pairs(source: str, bad: str, good: str) -> None:
    assert conflicts(source, bad)
    assert not conflicts(source, good)


def test_historical_false_positives_blocked() -> None:
    instruction = "原样保留数字、数量词、动作和限定条件，不用同义词替换操作名称"
    leaked = json.loads((OUT / "extended-a.json").read_bytes())["rows"][0]
    assert repeats_instructions("摘取原句，" + instruction + "。", "", leaked["answer"])
    assert not repeats_instructions(instruction, instruction, leaked["answer"])
    row = json.loads((OUT / "open-history.json").read_bytes())["rows"][1]
    assert row["passed"] and conflicts(row["prompt"].partition("\n")[2], row["answer"])
    assert not conflicts("原版 8 条正确 4 条。新版 16 条正确 8 条。", "正确率上无差异。")
    for file, idx in (("learned", 5), ("blind-learned", 3), ("blind-learned", 4)):
        row = json.loads((ROOT / "transfer" / (file + ".json")).read_bytes())["rows"][idx]
        assert row["passed"]
        assert conflicts(row["prompt"].partition("\n")[2], row["answer"])
        assert violations(row["prompt"], row["answer"])


@pytest.mark.asyncio
async def test_transfer_without_user_preservation_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = Notebook(tmp_path, "t", "u")
    for i in ("甲", "乙"):
        record(book, "claims-v1", i, i, {"scope": False})
    assert not prior_conflicts(book, "甲", {"scope"})
    assert not prior_conflicts(book, "丙", {"cost"})
    assert not prior_conflicts(Notebook(tmp_path, "t", "v"), "丙", {"scope"})

    async def draft(messages: list) -> SimpleNamespace:
        assert "局部验证" in str(messages)
        return SimpleNamespace(content="【分析】没有生产环境记录【建议】先做验证")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=draft)
    )
    answer, review = await write("仅根据以下数据写简报\n试验仅在模拟环境运行。", book, "r", [])
    assert review["safeguards"] == {"scope": [2, 2]}
    assert "模拟环境" in answer and not review["issues"]
    book.forget_runs(["甲"])
    assert not prior_conflicts(book, "丙", {"scope"})


def test_guarded_success_does_not_erase_learning(tmp_path: Path) -> None:
    book = Notebook(tmp_path, "a", "b")
    for i in range(2):
        record(book, "claims-v1", str(i), str(i), {"precision": False})
    for i in range(2, 7):
        record(book, "claims-v1", str(i), str(i), {"assisted/precision": True})
    assert prior_conflicts(book, "other", {"precision"}) == {"precision": [2, 2]}
    for i in range(7, 9):
        record(book, "claims-v1", str(i), str(i), {"assisted/precision": False})
    assert not prior_conflicts(book, "other", {"precision"})
    for i in range(9, 25):
        record(book, "claims-v1", str(i), str(i), {"assisted/precision": True})
    assert not prior_conflicts(book, "other", {"precision"})


def test_unambiguous_measurements_only() -> None:
    headings = ["判断", "事实", "边界", "行动"]
    text = "分拣 80 件合格 79 件。包装 80 件合格 67 件。"
    result = compare_report("先复查什么", text, headings, text)
    assert result and "优先复查包装" in result
    assert compare_report("先复查什么", text.replace("包装 80", "包装 90"), headings, text) is None
    for source in (
        "缓存耗时 1 秒，网络耗时 2 分钟。",
        "解析耗时 1 秒，写入耗时 5 秒，收集耗时 2 秒。",
    ):
        assert compare_report("写性能评估", source, headings, source) is None
    title = "核对读数是否相等"
    heads = ["分项", "判断", "复核"]
    assert not reconcile(title, "分项 1、2，总额 3。", heads)
    heads[0] = "原值"
    assert "不相等" not in (reconcile(title, "分项 0.1、0.2，总额 0.3。", heads) or "不相等")
    assert "不相等" in (reconcile(title, "分项 5、-1，总额 3。", heads) or "")
    assert not reconcile(title, "分项 10、2，折扣后总额 9。", heads)
    assert not reconcile(title, "分项 10 秒、2 分钟，总额 12。", heads)


def test_local_repairs_do_not_consult_tests() -> None:
    source = b"def distance(a,b): return abs(a-b)+abs(b-a)\n"
    result = local_hypothesis({"a.py": source, "tests/secret.py": b"raise AssertionError()"})
    assert result and result[1]["a.py"].count(b"abs") == 1
    assert not local_hypothesis({"tests/a.py": source})
    assert not local_hypothesis({"a.py": source.replace(b"b-a", b"b+a")})


def test_cold_workload_integrity() -> None:
    for old, new, mode in [
        *((f"old{i}", f"production{i}", "mixed") for i in range(1, 4)),
        ("old4", "production4", "extended"),
        ("repeat-base", "production5", "extended"),
        ("old4", "writing1", "extended"),
        ("repeat-base", "writing2", "extended"),
        *((f"old{i}", f"new{i}", "mixed") for i in range(1, 4)),
        ("old1", "new5", "mixed"),
        ("old4", "new4", "extended"),
        *((f"baseline{i}", f"candidate{i}", "mixed") for i in range(1, 4)),
        ("baseline1", "no-slots1", "mixed"),
        ("other-base1", "other-next1", "extended"),
    ]:
        a, b = [json.loads((OUT / (name + ".json")).read_bytes()) for name in (old, new)]
        if new.startswith("writing"):
            example = b["rows"][0]
            assert example["calls"] == 2 and "每段只写一句" not in example["answer"]
        for data in (a, b):
            rows = data["rows"]
            assert data["first"] and len(rows) == len({x["prompt"] for x in rows}) == 18
            assert data["clients"] == 8 and data["mode"] == mode
            assert data["ok"] == sum(r["ok"] for r in rows)
            for r in rows:
                assert not r["reused"]
                if r["kind"] == "repair":
                    report = r["report"]
                    assert "failed" in report["original"].values()
                    assert report["outcome"] == "verified"
                    assert report["attempts"][-1]["result"] == {
                        "test": "passed",
                        "example_test": "passed",
                    }
        for prior, r in zip(a["rows"], b["rows"], strict=True):
            for k in ("kind", "prompt", "expected", "action"):
                assert prior[k] == r[k]
            if r["kind"] == "repair":
                if new in (
                    "new1",
                    "new2",
                    "new3",
                    "new5",
                    "production1",
                    "production2",
                    "production3",
                ):
                    assert r["report"]["parallel_candidate"] == (new != "new5")
                for k in ("source", "original", "image"):
                    assert prior["report"][k] == r["report"][k]


@pytest.mark.parametrize("budget_size", [1, 2])
def test_speculation_respects_budget_and_already_correct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, budget_size: int
) -> None:
    from forgeflow.evaluation import workspace_checks
    from forgeflow.runtime.execution_budget import ExecutionBudget, current_budget
    from forgeflow.runtime.workspace_learning import migrate

    original = {"a.py": b"def distance(a,b): return abs(a-b)+abs(b-a)\n"}
    seen: list[dict[str, bytes]] = []

    def run(files: dict[str, bytes], checks: dict[str, str], image: str) -> dict[str, str]:
        seen.append(files)
        return {"test": ""}

    monkeypatch.setenv("FF_WORKSPACE_FUNCTION_REPAIR", "1")
    monkeypatch.setattr(workspace_checks, "can_overlap", lambda image: True)
    monkeypatch.setattr(workspace_checks, "check_sources", run)
    monkeypatch.setattr("forgeflow.runtime.recovery.persist_budget", lambda: None)
    book = Notebook(tmp_path, "a", "b")
    budget = ExecutionBudget(tool_limit=budget_size)
    token = current_budget.set(budget)
    try:
        _, report, _ = migrate(
            tmp_path, book.history(), "run", book, (original, {}, {"test": "pass"}, "image")
        )
    finally:
        current_budget.reset(token)
    assert report["outcome"] == "already_passed"
    assert len(seen) == budget.tool_calls == budget_size
    assert seen.count(original) == 1


def test_single_use_check_rejects_partial_result(monkeypatch: pytest.MonkeyPatch) -> None:
    from forgeflow.evaluation import workspace_checks

    image = "sha256:" + "a" * 64
    process = SimpleNamespace(returncode=0, communicate=lambda *a, **kw: (b'{"one":""}', b""))
    refills: list[int] = []
    pool = SimpleNamespace(
        image=image, take=lambda _: ("isolated", process), refill=lambda: refills.append(1)
    )
    monkeypatch.setattr(workspace_checks, "_pool", pool)
    with pytest.raises(ValueError, match="incomplete checks"):
        workspace_checks.check_sources({"a.py": b"pass"}, {"one": "pass", "two": "pass"}, image)
    assert refills == [1]


def test_transfer_archive() -> None:
    def rows(name: str) -> list[dict]:
        data = json.loads((OUT / (name + ".json")).read_bytes())
        assert data["passed"] == sum(x["passed"] for x in data["rows"])
        return data["rows"]

    seen = {r["prompt"].partition("\n")[2] for r in rows("train")}
    for name, size in (("open", 16), ("receipts", 12)):
        cold, learned = rows(name + "-empty"), rows(name + "-history")
        assert len(cold) == len(learned) == size
        for a, b in zip(cold, learned, strict=True):
            assert a["prompt"] == b["prompt"]
            source = a["prompt"].partition("\n")[2]
            assert source not in seen
            seen.add(source)
            for r in (a, b):
                assert evaluate(r, r["answer"]) == r["checks"]
                assert (r["status"] == "completed" and all(r["checks"].values())) == r["passed"]
                assert 1 <= r["calls"] <= 2
            assert not a["review"]["safeguards"]
            assert b["review"]["safeguards"].get("precision") == [3, 7]
    final = rows("receipts-final")
    assert len(final) == 12
    for a, r in zip(rows("receipts-empty"), final, strict=True):
        assert a["prompt"] == r["prompt"]
        assert r["calls"] == 0 and r["passed"]
        amounts = list(map(int, re.findall(r"\d+", r["prompt"].partition("\n")[2])))
        assert (sum(amounts[:-1]) == amounts[-1]) == ("不相等" not in r["answer"])


def test_frozen_workspace_comparison() -> None:
    def load(name: str) -> list[dict]:
        data = json.loads((OUT / (name + ".json")).read_bytes())
        assert data["passed"] == sum(r["passed"] for r in data["rows"])
        return data["rows"]

    training = load("learn")
    seen = {r["prompt"].partition("\n")[2] for r in training}
    assert len(seen) == 7
    assert all(r["review"]["safeguards"]["precision"] == [2, 2] for r in training[2:])
    for first, second, n in (
        ("checked-empty", "checked-history", 16),
        ("handoff-empty", "handoff-history", 11),
        ("untrained", "matched", 12),
    ):
        cold, learned = load(first), load(second)
        assert len(cold) == len(learned) == n
        for a, b in zip(cold, learned, strict=True):
            assert a["prompt"] == b["prompt"]
            material = a["prompt"].partition("\n")[2]
            assert material not in seen
            seen.add(material)
            assert (a["status"] == "denied") == (b["status"] == "denied")
            for r in (a, b):
                assert r["checks"] == evaluate(r, r["answer"])
                assert r["passed"] == (r["status"] == "completed" and all(r["checks"].values()))
                if r["status"] == "denied":
                    assert not r["passed"] and not r["calls"]
                elif first == "untrained":
                    assert r["calls"] == 0 and r["review"]["strategies"]["measurement"]
                else:
                    assert 1 <= r["calls"] <= 2
                    assert r["review"]["safeguards"] == ({} if r is a else {"precision": [2, 2]})

    assert not load("checked-history")[12]["passed"]
    assert "正确率上无差异" not in load("checked-history")[1]["answer"]
