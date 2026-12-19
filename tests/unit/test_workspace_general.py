"""Regression checks for reversible workspace learning and verification-only patch search."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forgeflow.experience.edit_search import candidates, optional_import
from forgeflow.experience.reader_cache import indexed_reader
from forgeflow.experience.transformations import observe, recall
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.acceptance import requirement_list
from forgeflow.runtime.verified_repairs import recover
from forgeflow.skills.import_migration import Library


def test_index_is_reused_then_invalidated_even_at_same_size(tmp_path: Path) -> None:
    book = Notebook(tmp_path, "company", "u")
    peer = Notebook(tmp_path, "company", "u")
    other = Notebook(tmp_path, "company", "someone")
    message = "The card never arrived in the post"
    r0 = indexed_reader(book, "ticket")
    assert r0 is indexed_reader(peer, "ticket")
    assert r0 is not indexed_reader(other, "ticket")
    peer.feedback("ticket", message, "a", "card_arrival")
    r1 = indexed_reader(book, "ticket")
    assert r1.count == 1 and r1.predict(message) == "card_arrival"
    peer.feedback("ticket", message, "b", "lost_or_stolen_card")
    r2 = indexed_reader(book, "ticket")
    assert r2.count == 1 and r2.predict(message) == "lost_or_stolen_card"
    peer.feedback("receipt", "TL 20", "x", "20")
    assert indexed_reader(book, "ticket") is r2
    peer.forget_runs(["b"])
    assert indexed_reader(book, "ticket").count == 0
    assert indexed_reader(book, "receipt").count == 1
    assert indexed_reader(other, "receipt").count == 0
    peer.feedback("receipt", "TL 20", "x", None)
    assert indexed_reader(book, "receipt").count == 0


def test_different_outputs_and_unanimous_rules_are_required(tmp_path: Path) -> None:
    book = Notebook(tmp_path, "a", "b")
    prefix = "extract first field\n"
    observe(book, prefix + "AB|03", "1", "AB")
    observe(book, prefix + "AB|04", "2", "AB")
    assert recall(book, prefix + "CD|08")["state"] == "collecting"
    observe(book, prefix + "CD|05", "3", "CD")
    assert recall(book, prefix + "EF|06")["prediction"] == "EF"
    # Preserving and uppercasing agree on the examples but not this new input.
    assert recall(book, prefix + "Ef|06")["state"] == "ambiguous"
    assert recall(book, "Different request\nEF|06")["count"] == 0
    assert recall(Notebook(tmp_path, "other", "b"), prefix + "EF|06")["count"] == 0
    assert observe(book, prefix + "CD|05", "4", "unrelated")["state"] == "conflict"
    assert observe(book, prefix + "CD|05", "3", None)["state"] == "conflict"
    assert observe(book, prefix + "CD|05", "4", None)["state"] == "collecting"


def test_ordinary_return_is_not_a_request_for_a_code_edit() -> None:
    assert not any(i["id"] == "return" for i in requirement_list("Return only the filename", {}))
    assert any(i["id"] == "return" for i in requirement_list("Add return 0; to main", {}))


def unused(*args: Any) -> Any:
    raise AssertionError("Unexpected model call or probe")


def test_verified_edits_reorder_future_search_and_fail_closed() -> None:
    src = {"subject.py": b"def check(a,b):\n    return a + 2 == b and a > 0\n"}
    before = Library().to_json()
    options = candidates(src, {})
    assert len(options) > 1
    goal = options[-1]

    def assess(tree: dict[str, bytes]) -> dict[str, str]:
        return {"behavior": "" if tree[goal.path] == goal.data else "AssertionError", "control": ""}

    verified, history = recover(src, assess, unused, before, unused)
    assert verified.report["outcome"] == "verified" and verified.files[goal.path] == goal.data
    actions = json.loads(history)["edits"]
    assert list(actions.values()) == [goal.action]
    assert candidates(src, actions)[0].action == goal.action

    def broken(tree: dict[str, bytes]) -> dict[str, str]:
        return assess(tree) if tree == src else {"control": "AssertionError", "behavior": ""}

    rejected, retained = recover(src, broken, unused, history, unused)
    assert rejected.files == src and retained == history
    assert rejected.report["outcome"] == "regression"
    with pytest.raises(ValueError, match="incomplete verification"):
        recover(src, lambda tree: assess(tree) if tree == src else {}, unused, before, unused)


def test_optional_dependency_requires_existing_disabled_branch() -> None:
    error = "ImportError: cannot import name 'plugin' from 'pkg.contrib' (pkg.py)"
    required = {"x.py": b"from pkg.contrib import plugin as p\n"}
    assert optional_import(required, error) is None
    src = {
        "x.py": b"if old:\n    p = None\nelse:\n    try:\n        from vendor.pkg.contrib import plugin as p\n    except ImportError:\n        from pkg.contrib import plugin as p\n"
    }
    change = optional_import(src, error)
    assert change and change.data.count(b"p = None") == 2
    assert b"from pkg.contrib import plugin as p" in change.data
    assert (
        optional_import(src, "ImportError: cannot import name 'different' from 'pkg.contrib'")
        is None
    )
