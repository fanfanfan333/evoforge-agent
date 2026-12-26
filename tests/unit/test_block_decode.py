from pathlib import Path

import pytest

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
