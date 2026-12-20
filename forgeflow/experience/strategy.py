"""Rank bounded server-owned strategies from recent distinct verified outcomes."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing

from forgeflow.experience.workspace_examples import Notebook, key


def rank(
    book: Notebook, domain: str, subject: str, options: tuple[str, ...]
) -> tuple[list[str], int]:
    with closing(sqlite3.connect(book.path)) as db:
        rows = db.execute(
            "SELECT data FROM samples WHERE kind=? AND fingerprint<>? ORDER BY rowid DESC LIMIT 64",
            ("strategy/" + domain, key(subject)),
        ).fetchall()
    wins: Counter[str] = Counter()
    trials: Counter[str] = Counter()
    for (data,) in rows:
        for action, passed in json.loads(data).items():
            trials[action] += 1
            wins[action] += int(passed)
    # Two prior observations keep a lucky first win from dominating indefinitely.
    return sorted(options, key=lambda a: -(wins[a] + 1) / (trials[a] + 2)), len(rows)


def record(book: Notebook, domain: str, subject: str, run: str, results: dict[str, bool]) -> None:
    if not results:
        return
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO samples VALUES(?,?,?,?)",
            ("strategy/" + domain, key(subject), run, json.dumps(results)),
        )
        db.execute(
            "DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples WHERE kind=? ORDER BY rowid DESC LIMIT -1 OFFSET 64)",
            ("strategy/" + domain,),
        )
