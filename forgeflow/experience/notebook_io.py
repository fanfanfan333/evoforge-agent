"""WAL lifetime and durable writes for the local workspace's per-owner notebooks."""

import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from forgeflow.experience.workspace_examples import Notebook

# Notebook contains only a database path. It has no user examples or answers.
_keepers: OrderedDict[tuple[Path, str, str], tuple[Notebook, sqlite3.Connection]] | None = None
_schema_lock = threading.Lock()
_writers = tuple(threading.Lock() for _ in range(64))


@contextmanager
def serve_notebooks() -> Iterator[None]:
    """Keep a bounded set of WAL files open for the single-process API lifespan."""
    global _keepers
    with _schema_lock:
        if _keepers is not None:
            raise RuntimeError("Notebook service is already running")
        _keepers = OrderedDict()
    try:
        yield
    finally:
        with _schema_lock:
            for _, conn in _keepers.values():
                conn.close()
            _keepers = None


def open_notebook(root: Path, tenant: str, owner: str) -> Notebook:
    if _keepers is None:
        return Notebook(root, tenant, owner)
    identity = root, tenant, owner
    with _schema_lock:
        if _keepers is None:
            return Notebook(root, tenant, owner)
        if identity in _keepers:
            _keepers.move_to_end(identity)
            return _keepers[identity][0]
        book = Notebook(root, tenant, owner)
        # Only this lock accesses the keeper. Queries use fresh connections.
        db = sqlite3.connect(book.path, check_same_thread=False)
        try:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Notebook database does not support WAL")
        except BaseException:
            db.close()
            raise
        _keepers[identity] = book, db
        if len(_keepers) > 32:
            _, (_, old) = _keepers.popitem(last=False)
            old.close()
        return book


@contextmanager
def write(book: Notebook) -> Iterator[sqlite3.Connection]:
    """Queue competing local writers before entering SQLite's busy retry loop."""
    with _writers[hash(book.path) % len(_writers)], closing(sqlite3.connect(book.path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        with db:
            yield db
