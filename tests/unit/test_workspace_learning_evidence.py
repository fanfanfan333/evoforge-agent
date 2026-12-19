"""Check the committed paired decisions without a network, corpus download or Docker."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from forgeflow.experience.workspace_examples import Notebook, Reader, amount
from forgeflow.runtime.workspace_learning import projects

EVIDENCE = Path("docs/quality/evolution/workspace")


def test_route_success_counts_include_blocked_tasks() -> None:
    results = json.loads((EVIDENCE / "routes.json").read_bytes())
    for kind, size in (("ticket", 77), ("receipt", 95)):
        record = results[kind]
        pairs = record["pairs"]
        assert len(pairs) == record["scored"] == size
        assert len({i for i, _, _, _ in pairs}) == size
        assert all((a is None) == (b is None) for _, _, a, b in pairs)
        assert sum(a is None for _, _, a, _ in pairs) == record["blocked"]
        assert sum(a == y for _, y, a, _ in pairs) == record["cold"]
        assert sum(b == y for _, y, _, b in pairs) == record["learned"]
        assert sum(a != y == b for _, y, a, b in pairs) == record["gained"]
        assert sum(a == y != b for _, y, a, b in pairs) == record["lost"]
        with (EVIDENCE / (kind + ".csv")).open(encoding="utf8") as f:
            expected = {int(r["test_index"]): r["expected"] for r in csv.DictReader(f)}
        assert all(expected[i] == y for i, y, _, _ in pairs)


def test_migration_records_have_no_regressions() -> None:
    results = json.loads((EVIDENCE / "migrations.json").read_bytes())
    assert [record["calls"] for record in results.values()] == [1, 1, 0]
    assert results["urllib3@1.22"]["attempts"][-1]["origin"] == "transfer"
    for record in results.values():
        assert record["outcome"] == "verified"
        assert set(record["attempts"][-1]["result"].values()) == {"passed"}
        assert set(record["attempts"][-1]["result"]) == {"load", "use", "boundary"}


def test_paired_success_counts_and_frozen_inputs() -> None:
    report = json.loads((EVIDENCE / "report.json").read_bytes())
    for path in (
        Path("scripts/workspace_study.py"),
        Path("forgeflow/experience/workspace_examples.py"),
        Path("forgeflow/experience/ticket_categories.py"),
        *EVIDENCE.glob("*.csv"),
    ):
        assert (
            hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            == report["sha256"][path.name]
        )
    for kind in ("ticket", "receipt"):
        held: set[str] = set()
        for split, suffix in (("test", ""), ("recheck", "_recheck")):
            record = report[kind][split]
            with (EVIDENCE / (kind + suffix + ".csv")).open(encoding="utf8") as f:
                rows = list(csv.DictReader(f))
            unique = {r["input_sha256"] for r in rows}
            assert len(rows) == record["scored"] == len({r["test_index"] for r in rows})
            assert len(unique) == record["distinct_inputs"]
            assert not held.intersection(unique)
            held.update(unique)
            assert record["correct"] == [
                sum(r[k] == r["expected"] for r in rows) for k in ("cold", "quarter", "learned")
            ]
            assert record["gained"] == sum(r["cold"] != r["expected"] == r["learned"] for r in rows)
            assert record["lost"] == sum(r["cold"] == r["expected"] != r["learned"] for r in rows)


def test_feedback_survives_restart_without_crossing_owners(tmp_path: Path) -> None:
    original = Notebook(tmp_path, "tenant", "self")
    text = "I am waiting for my card"
    assert original.feedback("ticket", text, "one", "card_arrival") == 1
    assert original.feedback("ticket", text, "two", "lost_or_stolen_card") == 1
    assert original.feedback("ticket", text, "one", None) == 1
    assert (
        Notebook(tmp_path, "tenant", "self").reader("ticket").predict(text) == "lost_or_stolen_card"
    )
    assert Notebook(tmp_path, "other", "self").reader("ticket").count == 0
    assert Notebook(tmp_path, "tenant", "other").reader("ticket").count == 0
    with pytest.raises(ValueError):
        Notebook(tmp_path, "tenant", "anonymous")
    before = original.history()
    assert original.update_history(before, "revision")
    assert not original.update_history(before, "stale")


def test_receipt_numeric_format_and_reference_ids() -> None:
    assert amount("Rp. 38.000") == "38000"
    assert amount("12,5") == "12.50"
    with pytest.raises(ValueError):
        amount("12\n50")
    assert (
        Reader("receipt", []).predict("TOTAL 57,500\nGIFT 50,000 123456789012\nCASH 7,500")
        == "57500"
    )


def test_only_enrolled_projects_for_authorized_roles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FF_WORKSPACE_MIGRATIONS", str(tmp_path))
    project = tmp_path / "my-project"
    (project / "src").mkdir(parents=True)
    assert not projects("admin")
    (project / "checks.json").write_text("{}")
    assert not projects("viewer")
    assert projects("admin") == {"my-project": project.resolve()}
