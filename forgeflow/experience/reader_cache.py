"""Reuse the immutable feature index. Answers are always computed on the current input."""

from __future__ import annotations

import sqlite3
from collections import OrderedDict
from contextlib import closing
from pathlib import Path
from threading import Lock

from forgeflow.experience.workspace_examples import Notebook, Reader

# Bound memory even when users or their feedback change rapidly. A database
# revision, not an mtime or a row count, covers overwrites and cross-process writes.
_indexes: OrderedDict[tuple[Path, str], tuple[bytes, Reader]] = OrderedDict()
_lock = Lock()
_MAX_INDEXES = 8


def _revision(book: Notebook, kind: str) -> bytes:
    with closing(sqlite3.connect(book.path)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='sample_revisions'").fetchone():
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS sample_revisions(kind TEXT PRIMARY KEY, rev BLOB)"
            )
            for op, ref in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS sample_{op} AFTER {op} ON samples
                    WHEN {ref}.kind IN ('ticket','receipt')
                    BEGIN INSERT OR REPLACE INTO sample_revisions VALUES ({ref}.kind,randomblob(16)); END""")
        row = db.execute("SELECT rev FROM sample_revisions WHERE kind=?", (kind,)).fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO sample_revisions VALUES (?,randomblob(16))", (kind,))
            row = db.execute("SELECT rev FROM sample_revisions WHERE kind=?", (kind,)).fetchone()
        return row[0]


def indexed_reader(book: Notebook, kind: str) -> Reader:
    if kind not in ("ticket", "receipt"):
        raise ValueError("Unknown reader")
    version = _revision(book, kind)
    cache_key = (book.path, kind)
    with _lock:
        entry = _indexes.get(cache_key)
        if entry is not None and entry[0] == version:
            _indexes.move_to_end(cache_key)
            return entry[1]
    reader = book.reader(kind)
    with _lock:
        _indexes[cache_key] = (version, reader)
        _indexes.move_to_end(cache_key)
        if len(_indexes) > _MAX_INDEXES:
            _indexes.popitem(last=False)
    return reader
