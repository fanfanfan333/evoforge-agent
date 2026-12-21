"""Transfer successful evidence repairs between unrelated paired-record tasks."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal

from forgeflow.experience.strategy import record
from forgeflow.experience.workspace_examples import Notebook, key

KIND = "paired-evidence-v1"
NUMBER = re.compile(r"\d+(?:\.\d+)?")
RANK = re.compile(r"(?:更|较|最)(高|大|多|长|低|小|少|短)")
FIELDS = re.compile(r"[，,、：:\s]")


@dataclass(frozen=True)
class Pair:
    names: tuple[str, str]
    values: tuple[tuple[str, ...], tuple[str, ...]]
    winner: str
    metric: str
    direction: str

    def split_decision(self, title: str, headings: list[str]) -> tuple[str, str] | None:
        """Only fill a pure comparison when a separate question is explicitly requested."""
        if not self.winner or len(headings) != 3:
            return None
        selection = re.search(
            re.escape(headings[1])
            + r"段([^，。；]+)[，。；]"
            + re.escape(headings[2])
            + r"段([^。；]+)[。；]?$",
            title,
        )
        if not selection or not re.search("是否|能否|可否", selection[2]):
            return None
        ask = selection[1]
        if not re.search("先写|先点名|开头|起首", ask) or self.metric not in ask:
            return None
        if re.search("理由|解释|并|原因|计算|差值|分别|建议|及|不要|禁止", ask):
            return None
        return f"{self.winner}的{self.metric}{self.direction}。", selection[2]

    def reversed(self, judgement: str) -> bool:
        if not self.winner:
            return False
        other = self.names[int(self.winner == self.names[0])]
        return judgement.lstrip(" ：:*").startswith(other)

    def missing(self, facts: str) -> bool:
        for i, name in enumerate(self.names):
            _, marker, rest = facts.partition(name)
            if not marker:
                return True
            part = rest.partition(self.names[1 - i])[0]
            if tuple(NUMBER.findall(part)) != self.values[i]:
                return True
        return False


def _column(title: str, left: str, right: str) -> tuple[int, str, bool] | None:
    """Require a uniquely named metric. Exclude ranges, approximations and mismatched units."""
    # A later question about whether another measure can be inferred is not
    # part of the requested ranking.
    focus_title = re.split("能否|是否|可否", title)[0]
    ranks = list(RANK.finditer(focus_title))
    if len(ranks) != 1 or re.search("约|预估|至少|最多|区间|[<>≤≥%]|负数", left + right):
        return None
    rank = ranks[0]
    focus = re.split("[，。；、]", title[: rank.start()])[-1]
    candidates = []
    for i, (a, b) in enumerate(zip(NUMBER.finditer(left), NUMBER.finditer(right), strict=True)):
        before = os.path.commonprefix([left[: a.start()][::-1], right[: b.start()][::-1]])[::-1]
        field = FIELDS.split(before.rstrip(" ：:为是"))[-1]
        if not field or len(field) > 32 or re.search(r"[-+\d./]", field):
            continue
        if FIELDS.split(left[a.end() :].strip())[0] != FIELDS.split(right[b.end() :].strip())[0]:
            continue
        length = max((n for n in range(2, len(field) + 1) if field[-n:] in focus), default=0)
        if length:
            candidates.append((i, field[-length:], rank[1] in "高大多长"))
    return candidates[0] if len(candidates) == 1 else None


def detect(title: str, source: str) -> Pair | None:
    if not re.search("记录|明细|交代|列出|列明|保留|列全|各项|汇总", title):
        return None
    rows = [s.strip(" 。") for s in re.split("[；;\n]", source) if s.strip()]
    if len(rows) != 2 or len(source) > 500:
        return None
    left, right = rows
    x, y = tuple(NUMBER.findall(left)), tuple(NUMBER.findall(right))
    if not 2 <= len(x) <= 12 or len(x) != len(y):
        return None
    heads = [NUMBER.split(row, 1)[0].strip(" ，,：:") for row in rows]
    common = os.path.commonprefix([h[::-1] for h in heads])
    names = tuple(h[: len(h) - len(common)].strip() for h in heads)
    if any(not re.fullmatch(r"[\w-]{1,20}", name) for name in names):
        return None
    a, b = names
    if all(re.fullmatch("[A-Za-z]+", name) for name in heads):
        a, b = heads
    elif len(a) == len(b) == 1 and common and not common[-1].isspace() and len(common) >= 3:
        a, b = a + common[-1], b + common[-1]
    if a in right or b in left or a in b or b in a:
        return None
    winner = metric = ""
    column = _column(title, left, right)
    if column:
        i, metric, higher = column
        first, last = Decimal(x[i]), Decimal(y[i])
        if first != last:
            winner = a if (first > last) == higher else b
    direction = RANK.findall(title)[0] if winner else ""
    return Pair((a, b), (x, y), winner, metric, "较" + direction if direction else "")


def observe(
    book: Notebook, source: str, run: str, *, applied: bool, missed: bool, valid: bool
) -> None:
    # A rescued first attempt is positive evidence. A successful unaided draft is
    # neutral, and a failed rescue counts against future use of the procedure.
    results = (
        {"assisted": valid} if applied else ({"repair": valid} if missed else {"direct": valid})
    )
    record(book, KIND, source, run, results)


def support(book: Notebook, source: str) -> tuple[int, int]:
    with closing(sqlite3.connect(book.path)) as db:
        recent = [
            json.loads(row[0])
            for row in db.execute(
                "SELECT data FROM samples WHERE kind=? AND fingerprint<>? ORDER BY rowid DESC LIMIT 24",
                ("strategy/" + KIND, key(source)),
            )
        ]
    deployed = [r["assisted"] for r in recent if "assisted" in r][:4]
    fixes = [r["repair"] for r in recent if "repair" in r]
    wins = sum(fixes)
    if wins >= 2 and wins * 3 >= 2 * len(fixes) and deployed.count(False) < 2:
        return wins, len(fixes)
    return 0, len(fixes)
