"""WAL lifetime and durable writes for the local workspace's per-owner notebooks."""

import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import closing, contextmanager
from pathlib import Path

from forgeflow.experience.workspace_examples import Notebook

# Notebook contains only a database path. It has no user examples or answers.
_keepers: OrderedDict[tuple[Path, str, str], tuple[Notebook, sqlite3.Connection]] | None = None
_schema_lock = threading.Lock()
_writers = tuple(threading.Lock() for _ in range(64))
Sample = tuple[str, str, str, str, int]
_pending: dict[Path, list[tuple[list[Sample], Future[None]]]] = {}
_pending_lock = threading.Lock()


def _close(book: Notebook, db: sqlite3.Connection) -> None:
    # Never hold the directory lock while waiting for a commit to finish.
    with _writers[hash(book.path) % len(_writers)]:
        db.close()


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
            active = _keepers
            _keepers = None
        for book, db in active.values():
            _close(book, db)


def open_notebook(root: Path, tenant: str, owner: str) -> Notebook:
    if _keepers is None:
        return Notebook(root, tenant, owner)
    identity = root, tenant, owner
    old = None
    with _schema_lock:
        if _keepers is None:
            return Notebook(root, tenant, owner)
        if identity in _keepers:
            _keepers.move_to_end(identity)
            return _keepers[identity][0]
        book = Notebook(root, tenant, owner)
        db = sqlite3.connect(book.path, check_same_thread=False)
        try:
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Notebook database does not support WAL")
        except BaseException:
            db.close()
            raise
        _keepers[identity] = book, db
        if len(_keepers) > 32:
            _, old = _keepers.popitem(last=False)
    if old:
        _close(*old)
    return book


@contextmanager
def write(book: Notebook) -> Iterator[sqlite3.Connection]:
    """Queue competing local writers before entering SQLite's busy retry loop."""
    with _writers[hash(book.path) % len(_writers)]:
        # Eviction waits on this same lock. Late writers on an evicted book
        # open a private transaction. Readers always query a fresh snapshot.
        with _schema_lock:
            keeper = (
                next((c for b, c in _keepers.values() if b is book), None) if _keepers else None
            )
        if keeper is not None:
            with keeper:
                yield keeper
            return
        with closing(sqlite3.connect(book.path)) as db:
            db.execute("PRAGMA synchronous=FULL")
            with db:
                yield db


def append_samples(book: Notebook, rows: list[Sample]) -> None:
    """Combine concurrent observations for one owner without delaying a lone writer."""
    if not rows:
        return
    ticket: Future[None] = Future()
    with _pending_lock:
        group = _pending.setdefault(book.path, [])
        leader = not group
        group.append((rows, ticket))
    if not leader:
        return ticket.result()
    try:
        with write(book) as db:
            # Seal only when the transaction can start. Writers arriving during
            # this commit are collected by the next caller on this same path.
            with _pending_lock:
                del _pending[book.path]
            pending = [row for batch, _ in group for row in batch]
            db.executemany(
                "INSERT OR REPLACE INTO samples VALUES(?,?,?,?)", (row[:4] for row in pending)
            )
            db.executemany(
                "DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples "
                "WHERE kind=? ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                {(row[0], row[4]) for row in pending},
            )
    except BaseException as exc:
        with _pending_lock:
            if _pending.get(book.path) is group:
                del _pending[book.path]
        for _, waiter in group:
            waiter.set_exception(exc)
        raise
    for _, waiter in group:
        waiter.set_result(None)
