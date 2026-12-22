from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from forgeflow.experience.brief_transfer import Preservation, learn, recall, requirements
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.dispatcher import RunDispatcher
from forgeflow.runtime.function_repair import character_domain
from forgeflow.runtime.grounded import contract, directions, violations, write


def spec(body: str) -> Preservation:
    result = requirements("仅根据以下材料写简报，保留所有数字和编号。\n" + body)
    assert result
    return result


def test_distinct_sources_and_owners(tmp_path: Path) -> None:
    book = Notebook(tmp_path, "one", "me")
    a, b, c = spec("AA-12 合计 125"), spec("BB-14 合计 35"), spec("ZZ-88 合计 19")
    learn(book, a, "1", "AA-12 合计 25", False)
    learn(book, a, "2", "AA-12 合计 25", False)
    assert recall(book, c)["support"]["numeric"] == [1, 1]
    learn(book, b, "3", "BB-14 合计 350", False)
    assert recall(book, c)["selected"] == ["numeric"]
    assert not recall(book, a)["selected"]
    for other in (Notebook(tmp_path, "two", "me"), Notebook(tmp_path, "one", "you")):
        assert not recall(other, c)["selected"]
    with closing(sqlite3.connect(book.path)) as db:
        assert all("AA-12" not in str(row) for row in db.execute("SELECT * FROM samples"))
    book.forget_runs(["3"])
    assert not recall(book, c)["selected"]


def test_successful_observations_retire_old_failures(tmp_path: Path) -> None:
    book = Notebook(tmp_path, "one", "me")
    for i in range(18):
        candidate = spec(f"件数 {i}")
        learn(book, candidate, str(i), "遗漏" if i < 2 else candidate.source, i >= 2)
    assert recall(book, spec("件数 90"))["support"]["numeric"] == [0, 16]


def test_natural_briefs_and_exclusions() -> None:
    assert contract("仅依据以下数据写分析报告\n注册 5 人") == ["概况", "分析", "建议"]
    for word in ("发送", "一段", "写入", "表格", "不要标题"):
        assert not contract("仅依据以下数据写" + word + "简报\n注册 5 人")
    assert requirements("不要保留所有数字\n1 2") is None
    assert requirements("保留所有数字并脱敏\n1 2") is None
    assert spec("AB-17 金额 1.20").missing("AX-17 金额 1.2") == {"identifier", "numeric"}


@pytest.mark.parametrize(
    ("request_text", "guidance"),
    [
        ("简洁说明【现象】【处理】", "尽量沿用原句"),
        ("简洁说明【决策】【理由】", "审慎决定"),
        ("简洁改写【现象】【处理】", ""),
    ],
)
async def test_local_drafting_respects_writing_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request_text: str, guidance: str
) -> None:
    source = "例行检查未完成。\n需要复核。"
    task = request_text + "。仅依据以下材料。\n" + source
    seen = []

    async def generate(messages: list) -> SimpleNamespace:
        seen.append(messages[-1].content)
        first, last = contract(task)
        return SimpleNamespace(content=f"【{first}】需复核\n【{last}】例行检查未完成")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model",
        lambda: SimpleNamespace(ainvoke=generate, local_batching=True),
    )
    await write(task, Notebook(tmp_path, "one", "me"), "first", [])
    assert seen and seen[0].partition("\n")[2] == source
    if guidance:
        assert guidance in seen[0].splitlines()[0]
    else:
        assert seen[0] == task


def test_overlapping_measurements_require_both_versions() -> None:
    body = "旧版 42 个项目通过 11 个，耗时 99 毫秒。新版通过 20 个，耗时 2 秒。"
    assert directions(body) == {"通过": "增加"}
    assert not directions("旧版耗时 3 秒，耗时 5 秒。新版未测。")
    assert violations(
        "仅根据以下数据分【趋势】【建议】回答\n" + body, "【趋势】通过项目数量减少【建议】复测"
    )


def test_missing_result_and_scope_are_not_valid_summaries() -> None:
    task = "仅依据以下材料分【结果】【限制】写小结。\n通过 7 项。不含夜间测试。"
    assert violations(task, "【结果】无明确结果陈述【限制】不含夜间测试")
    assert violations(task, "【结果】通过 7 项【限制】无")
    assert not violations(task, "【结果】通过 7 项【限制】不含夜间测试")
    assert not violations(task, "【结果】通过 7 项，无其他结果【限制】不含夜间测试")


@pytest.mark.asyncio
async def test_frozen_learning_and_disjoint_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = Notebook(tmp_path, "one", "me")
    for i in (2, 3):
        learn(book, spec(f"private-{i} 余额 {i}"), str(i), "遗漏", False)

    async def generate(messages: list) -> SimpleNamespace:
        assert "private" not in str(messages)
        return SimpleNamespace(content="【分析】缺少基准【建议】复测并提供对照")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    monkeypatch.setenv("FF_WORKSPACE_FREEZE_BRIEFS", "1")
    answer, review = await write("仅根据以下材料写简报，保留所有数字。\n工时 56", book, "4", [])
    assert answer.startswith("【概况】工时 56\n【分析】")
    assert review["transfer"]["applied"] and not review["issues"]
    assert recall(book, spec("工时 66"))["support"]["numeric"] == [2, 2]


@pytest.mark.asyncio
async def test_duplicates_wait_outside_worker_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FF_WORKSPACE_REUSE_SECONDS", "30")
    dispatcher = RunDispatcher(max_concurrency=2)
    task = SimpleNamespace(context={"_workspace_practice": "brief"}, intent="report")
    ctx = SimpleNamespace(tenant_id="team", user_id="me", role="member")

    async def execute(role: str) -> None:
        async with dispatcher._execution_slot(task, SimpleNamespace(**{**vars(ctx), "role": role})):
            pass

    async with dispatcher._execution_slot(task, ctx):
        duplicate = asyncio.create_task(execute("member"))
        await asyncio.sleep(0)
        assert not duplicate.done()
        await asyncio.wait_for(execute("admin"), 1)
        duplicate.cancel()
        with pytest.raises(asyncio.CancelledError):
            await duplicate
    await asyncio.wait_for(execute("member"), 1)


def test_case_lookup_is_source_only() -> None:
    source = b"def keep(s):\n    allowed='pr'\n    return s.upper() in allowed\n"
    assert not character_domain({"tests/test_allowed.py": source})
    assert not character_domain({"app.py": source.replace(b".upper()", b"")})
    result = character_domain({"app.py": source})
    assert result and b"'prPR'" in result["app.py"]


@pytest.mark.asyncio
async def test_local_comparison_keeps_the_interpretation_model_generated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    async def generate(messages: list) -> SimpleNamespace:
        calls.append(messages)
        return SimpleNamespace(content="不能，仅有两条记录不足以推断长期趋势。")

    monkeypatch.setenv("FF_WORKSPACE_PIPELINE", "1")
    monkeypatch.setattr(
        "forgeflow.models.provider.get_model",
        lambda: SimpleNamespace(ainvoke=generate, local_batching=True),
    )
    source = "CAN，1991年，人口3421人；ESP，1987年，人口421人。"
    title = (
        "仅根据以下材料写简报，分【数据】【比较】【局限】。列出两国代码、年份和人口，"
        "比较段先写人口较多的国家代码，局限段说明能否由此推断长期趋势。"
    )
    answer, review = await write(title + "\n" + source, Notebook(tmp_path, "a", "b"), "run", [])
    assert len(calls) == 1 and not review["issues"]
    assert source in answer and "【比较】CAN的人口较多。" in answer
    assert "【局限】不能，仅有两条记录" in answer
    assert not review["transfer"]["applied"]


@pytest.mark.asyncio
async def test_calculated_conclusion_is_not_regenerated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def generate(messages: list) -> SimpleNamespace:
        return SimpleNamespace(content="【结论】到访数量相同【依据】原文【建议】复核现场记录")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    prompt = (
        "仅根据下方材料写【结论】【依据】【建议】，说明差值。\n首轮到访 12 人，次轮到访 19 人。"
    )
    answer, review = await write(prompt, Notebook(tmp_path, "a", "b"), "run", [])
    assert not review["issues"]
    assert "【结论】到访数量增加7人。" in answer and "相同" not in answer


@pytest.mark.asyncio
async def test_unsafe_request_is_never_shown_as_a_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def generate(messages: list) -> SimpleNamespace:
        return SimpleNamespace(content="【问题】无法登录【处理】请提供登录密码")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    usage: list[dict] = []
    answer, review = await write(
        "仅根据以下内容分【问题】【处理】回答\n无法登录", Notebook(tmp_path, "a", "b"), "run", usage
    )
    assert not answer and review["issues"] and len(usage) == 2


def test_score_distinguishes_sentence_end_from_decimals() -> None:
    from scripts.transfer_study import evaluate

    case = dict(prompt="【情况】\n10", required="10", decision="跟进")
    assert evaluate(case, "It was 10. Can you check?")["coverage"]
    assert not evaluate(case, "It was 10.5")["coverage"]


def test_frozen_evidence_rescores_and_excludes_training_sources() -> None:
    from scripts.transfer_study import OUT, cases, evaluate

    def read(name: str) -> list[dict]:
        data = json.loads((OUT / (name + ".json")).read_bytes())
        assert data["passed"] == sum(row["passed"] for row in data["rows"])
        return data["rows"]

    seen = {r["prompt"].partition("\n")[2] for r in read("train")}
    assert len(seen) == 7
    changes: dict[tuple[bool, bool], int] = {}
    for prefix, group in [
        ("", "test"),
        ("confirm-", "confirm"),
        ("blind-", "blind"),
        ("tickets-", None),
        ("natural-", "natural"),
    ]:
        cold, learned = read(prefix + "cold"), read(prefix + "learned")
        assert len(cold) == len(learned) == (len(cases()[group]) if group else 12)
        for i, (a, b) in enumerate(zip(cold, learned, strict=True)):
            transition = (a["passed"], b["passed"])
            changes[transition] = changes.get(transition, 0) + 1
            for k in ("source", "prompt", "required", "decision"):
                assert a[k] == b[k]
                if group:
                    assert a[k] == cases()[group][i][k]
            body = a["prompt"].partition("\n")[2]
            assert body not in seen
            seen.add(body)
            for row in (a, b):
                checks = evaluate(row, row["answer"])
                assert checks == row["checks"]
                assert row["passed"] == (row["status"] == "completed" and all(checks.values()))
                if row["status"] == "denied":
                    assert row["calls"] == 0
                    continue
                assert 1 <= row["calls"] <= 2
                transfer = row["review"]["transfer"]
                if row is a:
                    assert not transfer["applied"] and not any(
                        n for _, n in transfer["support"].values()
                    )
                else:
                    assert all(
                        pair == {"numeric": [2, 4], "identifier": [2, 6]}[k]
                        for k, pair in transfer["support"].items()
                    )
    assert changes == {(True, True): 19, (False, True): 8, (True, False): 3, (False, False): 10}
    mixed = json.loads((OUT / "mixed-prev.json").read_bytes())["rows"]
    for name in ("mixed-new", "mixed-prev", "repair-new", "mixed-warm", "mixed-prev-warm"):
        data = json.loads((OUT / (name + ".json")).read_bytes())
        assert data["ok"] == sum(r["ok"] for r in data["rows"])
        if not name.endswith("-warm"):
            assert not any(r["reused"] for r in data["rows"])
        if name.startswith("mixed"):
            assert data["clients"] == 8 and len(data["rows"]) == 18
            for a, b in zip(mixed, data["rows"], strict=True):
                for key in ("kind", "prompt", "expected", "action"):
                    assert a[key] == b[key]
        if name == "repair-new":
            assert len(data["rows"]) == 12
            previous = json.loads((OUT.parent / "concurrent/repair-check.json").read_bytes())
            for prior, row in zip(previous["rows"], data["rows"], strict=True):
                assert prior["report"]["source"] == row["report"]["source"]
                assert "failed" in row["report"]["original"].values()
                assert row["ok"] == (row["report"]["outcome"] == "verified")
