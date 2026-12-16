"""A handoff/code parent must be able to read its own inputs.

Regression for B run 6ecb399c at 0199b7d: the parent could not
``document.inspect`` the handoff DOCX (no declared document) and could
not ``textfile.inspect`` its repo files (no declared text file), so
the model had nothing to read before ``code.execute`` and looped on
delegation instead. Both gaps are now closed at the platform-args
layer: handoff documents are appended to ``_document_args``, repo
top-level text files fill ``_textfile_args`` when nothing else was
declared.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from forgeflow.runtime import orchestrator as orch


def _cap(explicit):
    return SimpleNamespace(explicit_inputs=explicit)


def test_document_args_append_handoff_documents(monkeypatch, tmp_path):
    doc = tmp_path / "a.docx"
    doc.write_text("fake")

    class _FakeStore:
        def resolve(self, ref):
            assert ref == "ref-a"
            return doc

    monkeypatch.setattr("forgeflow.documents.store.DocArtifactStore", _FakeStore)
    task = SimpleNamespace(
        context={
            "handoff_results": [
                {"kind": "document", "title": "规范.docx", "content_ref": "ref-a"},
            ]
        }
    )
    out = orch._document_args(task, _cap({}))
    assert str(doc) in out["document_paths"]
    assert "规范.docx" in out["document_names"]


def test_textfile_args_list_repo_files_when_nothing_declared(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "test_calc.py").write_text("def test_add():\n    assert add(1, 2) == 3\n")
    task = SimpleNamespace(context={})
    out = orch._textfile_args(task, _cap({"repo_path": str(repo)}))
    assert out["text_paths"][0].endswith("calc.py")
    assert out["text_paths"][1].endswith("test_calc.py")
    assert out["paths"] == out["text_paths"]


def test_textfile_args_declared_files_keep_priority(tmp_path):
    task = SimpleNamespace(context={})
    out = orch._textfile_args(
        task, _cap({"text_paths": ["/tmp/declared.py"], "repo_path": "/tmp/repo"})
    )
    assert out["text_paths"] == ["/tmp/declared.py"]


async def test_handoff_document_paths_derived_from_source_run(monkeypatch, tmp_path):
    from io import BytesIO

    from docx import Document

    from forgeflow.config import get_settings
    from forgeflow.documents.store import DocArtifactStore
    from forgeflow.runtime.delegation import _child_inputs
    from forgeflow.runtime.input_scope import (
        InputReferenceError,
        current_input_scope,
        prepare_input_scope,
    )
    from forgeflow.workspace.models import WorkspaceRunRecord
    from forgeflow.workspace.store import get_workspace_store

    monkeypatch.setattr(get_settings(), "resource_store_root", str(tmp_path))
    doc = Document()
    doc.add_paragraph("handoff-418")
    data = BytesIO()
    doc.save(data)
    store = DocArtifactStore()
    ref = store.put(data.getvalue())
    await get_workspace_store().save(WorkspaceRunRecord(
        run_id="handoff-418", tenant_id="t", actor_user_id="u", session_id="s",
        artifacts=[{"title": "spec.docx", "format": "docx", "content_ref": ref}],
        status="completed",
    ))
    orch.get_run_store().discard("handoff-418")
    task = orch.TaskCreate(intent="inspect", context={"handoff_from_run_id": "handoff-418"})
    ctx = SimpleNamespace(tenant_id="t", user_id="u", task_context=task)
    token = current_input_scope.set(await prepare_input_scope(task, ctx))
    try:
        assert orch._scoped_parent("handoff-418").actor_user_id == "u"
        for inputs in (orch._document_args(task, _cap({})), _child_inputs(ctx)):
            assert inputs["document_paths"] == [str(store.resolve(ref))]
            assert inputs["document_names"] == ["spec.docx"]
    finally:
        current_input_scope.reset(token)
    for tenant, user in (("t", "other"), ("other", "u")):
        with pytest.raises(InputReferenceError):
            await prepare_input_scope(task, SimpleNamespace(tenant_id=tenant, user_id=user))


def test_handoff_document_paths_without_title_never_shows_a_hash_filename(monkeypatch, tmp_path):
    """An explicit handoff item without a title must not surface its
    content-addressed store basename as a display name (same class as the
    2026-11-02 c8053bc continuation final answer quoting a hash)."""
    from forgeflow.runtime import orchestrator as orch

    doc = tmp_path / "ab" / "0123456789abcdef.txt"
    doc.parent.mkdir()
    doc.write_text("fake")

    class _FakeStore:
        def resolve(self, ref):
            assert ref == "ref-x"
            return doc

    monkeypatch.setattr("forgeflow.documents.store.DocArtifactStore", _FakeStore)
    paths, names = orch._handoff_document_paths(
        {"handoff_results": [{"content_ref": "ref-x"}]}, tenant_id="t", user_id="u"
    )
    assert paths == [str(doc)]
    assert names == [""]
