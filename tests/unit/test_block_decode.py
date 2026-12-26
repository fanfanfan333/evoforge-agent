from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from forgeflow.config import Settings
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.models import provider
from forgeflow.runtime.grounded import write
from scripts.serve_parallel import command


def test_direct_gpu_path_excludes_drafts_and_prompt_reuse(tmp_path: Path) -> None:
    exe = tmp_path / "llama-server"
    exe.touch()
    args = command(exe, exe, 11517, 8, 4096, "qwen", pool=16384, direct_decode=True)
    for key, value in {
        "--spec-type": "none",
        "--parallel": "8",
        "--ctx-size": "16384",
        "--kv-unified-per-slot": "4096",
        "--temp": "0",
        "--threads": "4",
        "--batch-size": "2048",
        "--ubatch-size": "512",
        "--cache-ram": "0",
    }.items():
        assert args.count(key) == 1 and args[args.index(key) + 1] == value
    assert {"--backend-sampling", "--no-cache-prompt", "--no-cache-idle-slots"} <= set(args)
    assert not any("ngram" in arg or "draft" in arg for arg in args)


@pytest.mark.parametrize("long_generation", [True, False])
def test_incompatible_modes_rejected(tmp_path: Path, long_generation: bool) -> None:
    exe = tmp_path / "llama-server"
    exe.touch()
    with pytest.raises(ValueError, match="speculative"):
        command(
            exe,
            exe,
            11517,
            8,
            4096,
            "qwen",
            direct_decode=True,
            long_generation=long_generation,
            prompt_draft=not long_generation,
        )


def test_local_grammar_uses_validated_headings_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:11517/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "temporary")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "testing")
    messages = [HumanMessage(content="work")]
    options = dict(section_labels=("推断", "行动"), grammar="untrusted")
    for enabled in [False, True]:
        monkeypatch.setenv("FF_LOCAL_BATCHING", str(int(enabled)))
        model = provider._build_openai_compatible(Settings.model_construct(), False)
        payload = model._payload(messages, None, options)
        if enabled:
            assert "【推断】" in payload["grammar"] and "【行动】" in payload["grammar"]
            assert "untrusted" not in payload["grammar"]
            assert payload["cache_prompt"] is False
        else:
            assert "grammar" not in payload
    for invalid in [(), ("a",) * 8, ('bad" rule',), ("x\nroot",)]:
        with pytest.raises(ValueError):
            provider._section_grammar(invalid)


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", ["", "请计算差额。"])
async def test_guidance_keeps_checks_and_free_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: str
) -> None:
    seen = []
    facts = "站点东，温度28度。\n站点西，温度30度。\n站点北，温度22度。"
    task = (
        "仅根据以下材料写简报，分【监测】【推断】【下一步】。监测段原样引用所有数据。"
        "推断段说明能否判断变化趋势，下一步段说明如何复核。"
    )

    async def generate(messages: list, **kwargs: object) -> SimpleNamespace:
        seen.append(kwargs)
        return SimpleNamespace(content="", response_metadata={"inference": {"cache_n": 0}})

    monkeypatch.setenv("FF_WORKSPACE_COMPACT_GENERATION", "1")
    monkeypatch.setenv("FF_WORKSPACE_GUIDED_SECTIONS", "1")
    monkeypatch.setattr(
        provider, "get_model", lambda: SimpleNamespace(ainvoke=generate, local_batching=True)
    )
    _, review = await write(task + extra + "\n" + facts, Notebook(tmp_path, "a", "b"), "run", [])
    assert seen[0] == ({} if extra else {"section_labels": ("推断", "下一步")})
    assert len(seen) > 1 and not any(seen[1:])
    assert review["issues"]
    assert bool(review["inference"][0].get("guided")) == (not extra)
