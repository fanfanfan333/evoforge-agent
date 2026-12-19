"""Infer data-only transformations from confirmed examples in ordinary workspace turns."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from decimal import Decimal
from typing import Any

from forgeflow.experience.workspace_examples import Notebook, key


def split_request(intent: str) -> tuple[str, str] | None:
    title, sep, body = intent.strip().partition("\n")
    if not sep or not 2 <= len(title.strip()) <= 120 or not 1 <= len(body.strip()) <= 4096:
        return None
    return "pattern/" + key(title.strip()), body.strip()


def _fields(text: str) -> Iterator[tuple[tuple[Any, ...], str]]:
    yield ("input",), text
    for delimiter in ("\n", "\t", ",", "|", ";", "/", "\\", ":", "=", "@", "-", ".", "_", " "):
        if delimiter not in text:
            continue
        parts = text.split(delimiter)
        for i in range(min(10, len(parts))):
            for pos in (i, -1 - i):
                yield ("field", delimiter, pos), parts[pos].strip()
    for field in re.finditer(r"(?m)^[ \t]*([^:=：\n]{1,50})[:=：][ \t]*([^\n]+)", text):
        yield ("named", field[1].strip()), field[2].strip()
    for pattern in (r"[A-Za-z]+", r"\d+", r"\w+", r"[^\s,;|]+", r"[\w.+-]+@[\w.-]+"):
        items = re.findall(pattern, text)
        for i in range(min(8, len(items))):
            for pos in (i, -i - 1):
                yield ("match", pattern, pos), items[pos]
    if text.startswith(("{", "[")):
        try:
            parsed = json.loads(text)
        except (ValueError, RecursionError):
            return
        pending: list[tuple[tuple[Any, ...], Any]] = [((), parsed)]
        while pending:
            path, value = pending.pop()
            if len(path) > 6:
                continue
            if isinstance(value, dict):
                pending.extend(((*path, k), v) for k, v in value.items())
            elif isinstance(value, list):
                pending.extend(((*path, i), v) for i, v in enumerate(value[:24]))
            elif type(value) in (int, float, str):
                yield ("json", *path), str(value)


def transforms(text: str) -> Iterator[tuple[str, str]]:
    """A finite vocabulary. Rules never contain a literal answer or executable user code."""
    for path, value in _fields(text):
        if not value or len(value) > 512:
            continue
        for action, out in (
            ("keep", value),
            ("lower", value.lower()),
            ("upper", value.upper()),
            ("title", value.title()),
            ("digits", re.sub(r"\D", "", value)),
            ("compact", "".join(value.split())),
            ("slug", re.sub(r"\W+", "-", value.lower()).strip("-")),
        ):
            if out and len(out) <= 160:
                yield key(json.dumps([path, action])), out
        if value.isalnum():
            for size in range(2, min(len(value), 17)):
                yield key(json.dumps([path, "prefix", size])), value[:size]
                yield key(json.dumps([path, "suffix", size])), value[-size:]
    if re.fullmatch(r"[\s,;\d.+-]+", text):
        fields = re.split(r"[\s,;]+", text)
        if 2 <= len(fields) <= 200 and all(
            re.fullmatch(r"[-+]?\d{1,15}(?:\.\d{1,6})?", v) for v in fields
        ):
            values = list(map(Decimal, fields))
            for op, num in (
                ("sum", sum(values)),
                ("max", max(values)),
                ("min", min(values)),
                ("count", len(values)),
            ):
                yield key(op), str(num)


def match_rules(body: str, value: str) -> list[str]:
    matches = sorted({rule for rule, out in transforms(body) if value == out})
    return matches if len(matches) <= 256 else []


def observe(book: Notebook, intent: str, run: str, value: str | None) -> dict[str, Any]:
    parsed = split_request(intent)
    if not parsed:
        raise ValueError("需要首行任务说明和下一行数据")
    topic, body = parsed
    if value is not None and (not value.strip() or len(value) > 160):
        raise ValueError("请输入正确的短答案")
    with closing(sqlite3.connect(book.path)) as db, db:
        if value is None:
            db.execute(
                "DELETE FROM samples WHERE kind=? AND fingerprint=? AND run=?",
                (topic, key(body), run),
            )
        else:
            data = json.dumps(
                {"rules": match_rules(body, value.strip()), "target": key(value.strip())}
            )
            db.execute(
                "INSERT OR REPLACE INTO samples VALUES(?,?,?,?)", (topic, key(body), run, data)
            )
            db.execute(
                "DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples WHERE kind LIKE 'pattern/%' ORDER BY rowid DESC LIMIT -1 OFFSET 2000)"
            )
    return recall(book, intent)


def recall(book: Notebook, intent: str) -> dict[str, Any]:
    parsed = split_request(intent)
    if not parsed:
        return {}
    topic, body = parsed
    with closing(sqlite3.connect(book.path)) as db:
        rows = [
            json.loads(r[0]) for r in db.execute("SELECT data FROM samples WHERE kind=?", (topic,))
        ]
    info: dict[str, Any] = dict(count=len(rows), state="collecting")
    if not rows:
        return info
    rules = set(rows[0]["rules"])
    for row in rows[1:]:
        rules.intersection_update(row["rules"])
    if not rules:
        return dict(info, state="conflict")
    if len({row["target"] for row in rows}) < 2:
        return info
    matched = {rule: out for rule, out in transforms(body) if rule in rules}
    if rules != matched.keys() or len(set(matched.values())) != 1:
        return dict(info, state="ambiguous")
    return dict(info, state="applied", prediction=next(iter(matched.values())), rules=len(rules))
