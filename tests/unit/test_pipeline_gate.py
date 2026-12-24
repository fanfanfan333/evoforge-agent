"""Rescore the first-use task pairs and reject invalid timing evidence."""

import json
from pathlib import Path

import pytest

from scripts.decode_gate import compare
from scripts.decode_holdout import PIPELINE
from scripts.first_request_gate import load
from scripts.pipeline_gate import ROOT, evaluate, profile


def test_failed_tasks_are_preserved_and_incomplete_batches_cannot_pass() -> None:
    result = evaluate()
    assert result["fixed"]["accepted"] == 54
    assert result["paired"]["scores"] == {
        "repair": [12, 12],
        "stats": [13, 13],
        "writing": [17, 20],
    }
    assert not result["paired"]["regressed"]
    assert result["paired"]["speedups"] == [None, 1.5268, None]
    assert result["phases"]["candidate"]["incomplete_phases"] == 5
    assert result["followup"]["quality_passed"]
    assert not result["followup"]["speed_passed"]
    assert result["followup"]["scores"] == {
        "repair": [11, 11],
        "stats": [18, 18],
        "writing": [16, 17],
    }
    assert not result["passed"]


def test_cached_model_tokens_disqualify_even_an_otherwise_complete_pair(tmp_path: Path) -> None:
    for arm in ("candidate", "control"):
        for i, run in enumerate(load(ROOT, arm), 1):
            if arm == "candidate" and i == 2:
                run["rows"][0]["review"]["inference"][0]["cache_n"] = 1
            (tmp_path / f"{arm}{i}.json").write_text(json.dumps(run), encoding="utf8")
    result = compare(tmp_path, modes=PIPELINE)
    assert result["speedups"] == [None, None, None]
    assert not result["quality_passed"]


@pytest.mark.parametrize("phase", ["submit", "execute", "queue", "read"])
def test_inconsistent_profile_is_rejected(phase: str) -> None:
    runs = load(ROOT, "run")
    runs[0]["rows"][0]["phases_ms"][phase] = -1
    with pytest.raises(ValueError):
        profile(runs)
