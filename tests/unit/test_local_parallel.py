"""Check local model routing, semantic boundaries and paired inference evidence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from forgeflow.config import Settings
from forgeflow.models import provider
from forgeflow.runtime.claim_checks import check_net_change, conflicts, duration_order
from forgeflow.runtime.function_repair import propose
from forgeflow.runtime.grounded import contract, missing_decision, violations
from scripts.inference_study import meaning_checks, score
from scripts.serve_parallel import command

OUT = Path("docs/quality/evolution/inference")


@pytest.mark.parametrize(
    "url",
    [
        "https://models.invalid/v1",
        "http://127.0.0.1:8123/v1?x=y",
        "http://127.0.0.1:8123@other.invalid/v1",
        "http://localhost.evil:9000/v1",
    ],
)
def test_no_remote_batch_code(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("FF_LOCAL_BATCHING", "1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", url)
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "temporary")
    with pytest.raises(provider.OpenAICompatibleConfigurationError):
        provider._build_openai_compatible(Settings.model_construct(), False)


def test_local_batch_parameters_are_opt_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:11517/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "temporary")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "testing")
    for enabled in [False, True]:
        monkeypatch.setenv("FF_LOCAL_BATCHING", str(int(enabled)))
        model = provider._build_openai_compatible(Settings.model_construct(), False)
        assert isinstance(model, provider.OpenAICompatibleChatModel)
        payload = model._payload(
            [HumanMessage(content="work")], None, dict(max_tokens=128, cache_prompt=True)
        )
        if enabled:
            assert payload["cache_prompt"] is False and payload["max_tokens"] == 128
        else:
            assert set(payload) == {"model", "messages"}
    f = tmp_path / "file"
    f.touch()
    args = command(f, f, 11517, 8, 2048, "test")
    assert "--no-cache-prompt" in args and "--cont-batching" in args
    assert args[args.index("--cache-ram") + 1] == "0"
    assert args[args.index("--host") + 1] == "127.0.0.1" and "temporary" not in args


def test_keep_imports_but_block_new_imports() -> None:
    files = {"a.py": b"def f(x):\n    import math\n    return math.floor(x)\n"}
    for prefix in ("import math; ", "", "import os; ", "import math as m; "):

        def ask(prompt: str, line: str = prefix) -> tuple[str, int]:
            return "def f(x): " + line + "return math.ceil(x)", 10

        tree, _ = propose(files, {"unit": "AssertionError"}, "minimal", ask)
        if prefix in ("", "import math; "):
            assert tree and tree["a.py"].count(b"import math") == 1
        else:
            assert tree is None


def test_semantic_checks() -> None:
    title = "仅根据以下材料写【结果】【建议】，说明模型调用次数。"
    assert contract(title + "\n调用 5 次。")
    assert not contract("仅根据以下材料写【结果】【建议】，调用外部工具。\n内容")
    assert missing_decision("讨论是否值得继续", "", "尚不能确定哪个更好。")
    assert not missing_decision("讨论是否值得继续", "", "暂不建议继续投入。")
    source = "渲染耗时 510 毫秒；查询耗时 0.6 秒。"
    assert duration_order(source) == ("渲染", "查询")
    assert "duration" in conflicts(source, "查询比渲染快。")
    assert not conflicts(source, "渲染比查询更快。")
    assert not conflicts(source, "渲染耗时短，比查询更快。")
    assert "duration" in conflicts(source, "查询因多次调用，导致耗时增加。")
    assert "duration" in conflicts(source, "由于使用新版本，渲染更快。")
    assert not conflicts(source, "渲染更快，无法判断是否因为使用新版本。")
    assert "duration" in conflicts(source, "差异源于具体实现路径。")
    assert not conflicts(source, "尚不能确定差异是否源于实现路径。")
    title = "仅根据以下材料写【结果】【建议】。\n"
    assert not violations(title + source, "【结果】相差0.09秒。【建议】复测后判断。")
    assert violations(title + source, "【结果】相差510毫秒。【建议】复测后判断。")
    assert not duration_order("渲染耗时 1 秒；查询延迟 3 秒。")
    assert not duration_order("渲染耗时 1 秒；查询耗时 1000 毫秒。")
    assert missing_decision("说明谁更快", source, "无法判断长期优势。")
    assert not missing_decision("比较谁更快", source, "渲染比查询更快，无法外推。")
    assert "scope" in conflicts("已测试功能和边界情况。", "未涉及边界验证。")
    assert "scope" not in conflicts("未测试边界情况。", "未涉及边界验证。")


def test_verified_net_only() -> None:
    source = "本次增加 5 项，减少 8 项。"
    title = "仅根据以下材料写【结论】【建议】。\n"
    change = title + "增加 39 行，删减 1 行。"
    assert not violations(change, "【结论】+39 行、-1 行，净增加 38 行。【建议】检查测试。")
    assert violations(change, "【结论】+1 行、-39 行。【建议】检查测试。")
    assert not violations(title + source, "【结论】净减少 3 项。【建议】逐条复核。")
    assert violations(title + source, "【结论】净增加 3 项。【建议】逐条复核。")
    assert violations(title + source, "【结论】净减少 3 项，实际为 7 项。【建议】逐条复核。")
    assert check_net_change(source, "净减少 5 项")[1]
    assert check_net_change("本次增加 5 项，减少 8 人。", "净减少 3 项")[0] == "净减少 3 项"


def load(name: str) -> dict[str, Any]:
    return json.loads((OUT / (name + ".json")).read_bytes())


def test_decode_is_actually_executed() -> None:
    for name in ("probe-one", "probe-eight", "probe-sixteen"):
        rows = load(name)["rows"]
        assert len(rows) == 16
        for r in rows:
            assert (
                r["timings"]["cache_n"] == r["usage"]["prompt_tokens_details"]["cached_tokens"] == 0
            )
            assert r["timings"]["predicted_n"] == r["usage"]["completion_tokens"] == 80


def test_full_request_same_inputs() -> None:
    for i, name in enumerate(("final1", "final2", "final3", "serial", "parallel")):
        base, candidate = load(f"base{i % 3 + 1}"), load(name)
        for d in (base, candidate):
            assert d["first"] and d["mode"] == "extended" and d["clients"] == 8
            assert len(d["rows"]) == len({r["prompt"] for r in d["rows"]}) == 18
            assert d["ok"] == sum(r["ok"] for r in d["rows"])
        for a, b in zip(base["rows"], candidate["rows"], strict=True):
            for k in ("prompt", "expected", "kind", "action"):
                assert a[k] == b[k]
            assert not a["reused"] and not b["reused"]
            if b["kind"] == "stats":
                assert b["ok"]
                continue
            details = (b["report"] or b["review"])["inference"]
            assert len(details) == b["calls"] >= 1
            assert all(m["cache_n"] == 0 and m["predicted_n"] > 0 for m in details)
            if b["kind"] == "repair":
                for k in ("source", "original", "image"):
                    assert a["report"][k] == b["report"][k]
                assert b["report"]["outcome"] == "verified"
                assert b["report"]["attempts"][-1]["result"] == {
                    "test": "passed",
                    "example_test": "passed",
                }


def test_frozen_history_pairs() -> None:
    sources: set[str] = set()
    prompts: set[str] = set()
    totals = {"cold": [0, 0], "learned": [0, 0]}
    for group, part in (
        ("first", 1),
        ("first", 2),
        ("second", 1),
        ("second", 2),
        ("additional", 1),
    ):
        cold, history = [load(f"{group}-{arm}{part}") for arm in "ch"]
        assert cold["arm"] == "cold" and history["arm"] == "learned"
        for d in (cold, history):
            assert len(d["rows"]) == 18 and d["clients"] == 8
            assert d["passed"] == sum(row["passed"] for row in d["rows"])
            for row in d["rows"]:
                assert score(row, row["answer"]) == row["checks"]
                totals[d["arm"]][0] += int(row["passed"])
                totals[d["arm"]][1] += int(
                    row["status"] == "completed"
                    and all(meaning_checks(row, row["answer"]).values())
                )
                assert row["passed"] == (
                    row["status"] == "completed" and all(row["checks"].values())
                )
                measures = row["review"].get("inference", [])
                assert len(measures) == row["calls"]
                assert all(m["cache_n"] == 0 and m["predicted_n"] > 0 for m in measures)
                if row["status"] == "completed":
                    assert row["calls"] > 0
        for x, y in zip(cold["rows"], history["rows"], strict=True):
            for key in (
                "source",
                "prompt",
                "required",
                "decision",
                "forbidden",
                "net",
                "faster",
                "gap",
                "verbatim",
            ):
                assert x.get(key) == y.get(key)
            assert not x["review"].get("safeguards")
            if "faster" in y or "net" in y:
                assert y["review"]["safeguards"] == {"precision": [2, 2]}
            else:
                assert not y["review"].get("safeguards")
            sources.add(x["source"])
            prompts.add(x["prompt"].partition("\n")[2])
    assert len(sources) == len(prompts) == 90
    assert totals == {"cold": [77, 81], "learned": [83, 83]}
