"""Learn when generation loses source literals. Keep only failure types, never the literals."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from forgeflow.experience.workspace_examples import Notebook, key

KIND = "transfer/brief-v1"
NUMBER = re.compile(r"\d+(?:\.\d+)?")
IDENTIFIER = re.compile(
    r"(?<![\w.-])[A-Za-z0-9][A-Za-z0-9_.@/-]*[A-Za-z0-9](?![A-Za-z0-9_.-])", re.ASCII
)


@dataclass(frozen=True)
class Preservation:
    fields: dict[str, frozenset[str]]
    source: str

    def missing(self, answer: str) -> set[str]:
        return {
            name
            for name, values in self.fields.items()
            if not values.issubset(
                set(NUMBER.findall(answer))
                if name == "numeric"
                else set(IDENTIFIER.findall(answer))
            )
        }


def requirements(intent: str) -> Preservation | None:
    title, _, body = intent.strip().partition("\n")
    if not re.search(r"保留|列出|不得省略|完整引用|逐一引用", title) or re.search(
        "省略部分|脱敏|隐藏|不要保留|不保留|无需|不得列出|匿名|删除|忽略", title
    ):
        return None
    fields = {}
    if re.search(r"(?:全部|所有|每个|任何|各项)(?:原始)?(?:数字|数值|读数|数据值)", title):
        fields["numeric"] = frozenset(NUMBER.findall(body))
    if re.search("文件名|编号|标识符|版本号|题号|配置项|提交号|单号", title):
        fields["identifier"] = frozenset(
            v
            for v in IDENTIFIER.findall(body)
            if any(ch.isalpha() for ch in v) and re.search(r"[\d_@./-]", v)
        )
    fields = {k: v for k, v in fields.items() if v}
    if not fields or sum(len(v) for v in fields.values()) > 32:
        return None
    return Preservation(fields, body.strip())


def learn(book: Notebook, spec: Preservation, run: str, draft: str, valid: bool) -> None:
    missing = spec.missing(draft)
    invented = bool(set(NUMBER.findall(draft)) - set(NUMBER.findall(spec.source)))
    # Score the first attempt, including any automatically inserted evidence.
    # Do not learn from replay or from the external evaluation rubric.
    data = {k: (k in missing or (invented and k == "numeric")) for k in spec.fields}
    if not valid and not any(data.values()):
        return
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO samples VALUES(?,?,?,?)",
            (KIND, key(spec.source), run, json.dumps(data)),
        )
        db.execute(
            "DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples WHERE kind=? ORDER BY rowid DESC LIMIT -1 OFFSET 128)",
            (KIND,),
        )


def recall(book: Notebook, spec: Preservation) -> dict[str, Any]:
    with closing(sqlite3.connect(book.path)) as db:
        rows = [
            json.loads(row[0])
            for row in db.execute(
                "SELECT data FROM samples WHERE kind=? AND fingerprint<>? ORDER BY rowid DESC LIMIT 128",
                (KIND, key(spec.source)),
            )
        ]
    support = {}
    selected = []
    for name in sorted(spec.fields):
        history = [row[name] for row in rows if name in row][:16]
        failures = sum(history)
        support[name] = [failures, len(history)]
        if failures >= 2 and failures * 3 >= len(history):
            selected.append(name)
    return dict(support=support, selected=selected)
