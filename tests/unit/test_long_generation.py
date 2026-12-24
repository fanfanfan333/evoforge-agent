from pathlib import Path
from types import SimpleNamespace

import pytest

from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.grounded import explicit_copy, write
from scripts.first_request_gate import load
from scripts.long_gate import ROOT, evaluate, probe
from scripts.long_inputs import accepted_review
from scripts.serve_parallel import command


def test_long_generation_is_greedy_with_no_cross_request_reuse(tmp_path: Path) -> None:
    binary = tmp_path / "sample"
    binary.touch()
    args = command(binary, binary, 11517, 8, 4096, "local", pool=16384, long_generation=True)
    for key, value in {
        "--threads": "4",
        "--temp": "0",
        "--cache-ram": "0",
        "--spec-type": "ngram-simple",
        "--spec-ngram-simple-size-n": "5",
        "--spec-ngram-simple-size-m": "7",
    }.items():
        assert args.count(key) == 1 and args[args.index(key) + 1] == value
    assert {"--backend-sampling", "--no-cache-prompt", "--no-cache-idle-slots"} <= set(args)


@pytest.mark.asyncio
async def test_verbatim_section_preserves_all_rows_and_generates_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []
    facts = "站点东，温度28度。\n站点西，温度30度。\n站点北，温度22度。"
    title = (
        "仅根据以下材料写简报，分【监测】【推断】【下一步】。监测段原样引用所有数据。"
        "推断段说明能否判断变化趋势，下一步段说明如何复核。"
    )
    analysis = "【推断】仅有一次测量，不足以判断变化趋势。【下一步】收集不同日期的同站点读数。"

    async def generate(messages: list) -> SimpleNamespace:
        seen.append(messages[-1].content)
        return SimpleNamespace(content=analysis)

    monkeypatch.setenv("FF_WORKSPACE_COMPACT_GENERATION", "1")
    monkeypatch.setattr(
        "forgeflow.models.provider.get_model",
        lambda: SimpleNamespace(ainvoke=generate, local_batching=True),
    )
    result, review = await write(title + "\n" + facts, Notebook(tmp_path, "a", "b"), "run", [])
    assert len(seen) == 1 and facts in seen[0] and "仅续写【推断】【下一步】" in seen[0]
    assert result == "【监测】" + facts + "\n" + analysis.replace("【下一步】", "\n【下一步】")
    assert review["issues"] == []
    assert not review["transfer"].get("applied")


@pytest.mark.parametrize(
    "task",
    (
        "摘录段只列原始记录。",
        "摘录段原样引用全部内容。不要包含姓名。",
        "摘录段只列部分数据。",
        "推断段原样引用所有数据。",
        "摘录段逐字引用材料中首行。",
    ),
)
def test_partial_copy_and_redaction_are_not_verbatim(task: str) -> None:
    assert not explicit_copy(task, "摘录")


def test_review_requires_complete_records_and_nonempty_reason_and_action() -> None:
    prompt = "任务\n甲记录。\n乙记录。"
    text = "【记录】甲记录。\n乙记录。\n【判断】仅凭两条记录，无法确定总体质量的变化趋势。\n【建议】收集更多质量记录并比较。"
    assert accepted_review(prompt, "质量", text)
    assert not accepted_review(prompt, "质量", text.replace("甲记录。", ""))
    assert not accepted_review(prompt, "质量", text.split("【建议】")[0])
    assert not accepted_review(prompt, "质量", text.replace("无法", "可以"))


def test_probe_rejects_reuse_and_unequal_generation_lengths() -> None:
    for key, value in (("cache_n", 1), ("predicted_n", 255)):
        runs = load(ROOT, "probe-control")
        runs[0]["rows"][0]["timings"][key] = value
        with pytest.raises(ValueError, match="generation evidence"):
            probe(runs)


def test_published_numbers_are_rescored_with_original_limits() -> None:
    result = evaluate()
    assert result["fixed"]["limit_seconds"] == 0.4375
    assert result["fixed"]["accepted"] == 54
    assert result["paired"]["scores"] == {
        "writing": [0, 8],
        "repair": [11, 11],
        "stats": [18, 18],
    }
    assert result["workspace"]["control"]["report_tokens"] == 10100
    assert result["workspace"]["candidate"]["report_tokens"] == 4590
    assert result["complete_batch_ratio"] == 1.4488
    assert result["model_only"]["ratio"] == 1.0929
    assert not result["paired"]["regressed"]
    assert result["replay_quality"]["regressed"] == ["long1/7", "long3/10"]
    assert not result["quality_passed"]
    assert not result["passed"]
