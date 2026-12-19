"""Private, reversible learning from confirmed answers. No model-written instructions."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

from forgeflow.experience.ticket_categories import CATEGORIES


def key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "of",
        "to",
        "and",
        "the",
        "my",
        "me",
        "i",
        "do",
        "it",
        "is",
        "was",
        "how",
        "for",
        "or",
        "with",
        "in",
        "have",
        "be",
        "you",
        "on",
        "can",
        "am",
        "from",
        "this",
        "at",
        "are",
        "that",
        "what",
    ]
)


def words(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text.lower())
    terms = [w for w in tokens if w not in STOP_WORDS]
    return set(terms) | {a + "_" + b for a, b in zip(terms, terms[1:], strict=False)}


CATEGORY_TERMS = {label: words(label) for label in CATEGORIES}


def ticket_features(text: str) -> set[str]:
    return {key(w)[:20] for w in words(text)}


# Return visible candidate strings. Never combine digits across distinct OCR lines.
NUMBER = re.compile(r"(?<!\d)-?\d+(?:[.,]\d+)*(?!\d)")


def amount(value: str) -> str:
    raw = re.sub(r"^rp\.?\s*", "", value.strip(), flags=re.I).replace(" ", "")
    if not NUMBER.fullmatch(raw):
        raise ValueError("请输入小票中出现的数字")
    parts = re.split("[.,]", raw)
    if len(parts) > 1 and len(parts[-1]) <= 2:
        return "".join(parts[:-1]) + "." + parts[-1].ljust(2, "0")
    return "".join(parts)


def candidates(text: str) -> list[tuple[str, list[str], float]]:
    if (
        len(text) > 12000
        or len(NUMBER.findall(text)) > 500
        or any(len(line) > 600 for line in text.splitlines())
    ):
        raise ValueError("小票过长，请按行输入一张小票")
    rows = [" ".join(line.lower().split()) for line in text.splitlines() if line.strip()]
    result = []
    for i, line in enumerate(rows):
        for match in NUMBER.finditer(line):
            val = amount(match[0])
            if len(val) > 19 or val.startswith("-"):
                continue
            label = NUMBER.sub(" ", line)
            tags = {*words(label)}
            features = ["same:" + w for w in tags]
            if i:
                features.extend("prev:" + w for w in words(NUMBER.sub(" ", rows[i - 1])))
            if i + 1 < len(rows):
                features.extend("next:" + w for w in words(NUMBER.sub(" ", rows[i + 1])))
            features.append("tail:" + str(min(6, len(rows) - 1 - i)))
            features.append("len:" + str(min(8, len(val))))
            # The untrained reader already understands common total, tax and change fields.
            score = 0.25 * math.log1p(float(val))
            explicit = re.search(r"\b(total|grandtotal|due|amount payable)\b|合计|应付|总计", label)
            if explicit:
                score += 5
            # A long unformatted number next to a payment is often a reference ID.
            if not explicit and re.fullmatch(r"\d{10,}", match[0]):
                score -= 12
            if re.search(r"\bgrand\b|总计", label):
                score += 4
            if re.search(r"sub.?total|qty|items?|change|tax|service|小计|税|找零", label):
                score -= 8
            result.append((val, sorted(key(f)[:20] for f in features), score))
    return result


def example(kind: str, text: str, correct: str) -> dict[str, Any]:
    if kind == "ticket" and correct in CATEGORIES:
        return dict(label=correct, features=sorted(ticket_features(text)))
    if kind == "receipt":
        rows = candidates(text)
        value = amount(correct)
        if not any(v == value for v, _, _ in rows):
            raise ValueError("金额必须出现在原始小票中")
        # Retain local layout cues only, never the receipt or the numeric answer.
        return dict(matches=[(v == value, features) for v, features, _ in rows])
    raise ValueError("无效的任务或类别")


class Reader:
    def __init__(self, kind: str, examples: list[dict[str, Any]]) -> None:
        if kind not in ("ticket", "receipt"):
            raise ValueError("未知任务类型")
        self.kind = kind
        self.count = len(examples)
        self.positive: Counter[str] = Counter()
        self.frequency: Counter[str] = Counter()
        self.index: dict[str, list[int]] = defaultdict(list)
        self.labels: list[str] = []
        self.norms: list[float] = []
        if kind == "ticket":
            for i, row in enumerate(examples):
                self.labels.append(row["label"])
                for feature in row["features"]:
                    self.index[feature].append(i)
            self.norms = [
                sum(self.idf(f) ** 2 for f in e["features"]) ** 0.5 or 1 for e in examples
            ]
        else:
            for row in examples:
                for matched, features in row["matches"]:
                    self.frequency.update(features)
                    if matched:
                        self.positive.update(features)

    def idf(self, f: str) -> float:
        return math.log((self.count + 2) / (1 + len(self.index.get(f, ())))) + 1

    def predict(self, text: str) -> str:
        if self.kind == "ticket":
            tokens = words(text)
            lexical = {
                label: len(tokens & terms) / len(terms) ** 0.5
                for label, terms in CATEGORY_TERMS.items()
            }
            dots: dict[int, float] = defaultdict(float)
            features = sorted(ticket_features(text))
            norm = sum(self.idf(f) ** 2 for f in features) ** 0.5 or 1
            for f in features:
                for i in self.index.get(f, ()):
                    dots[i] += self.idf(f) ** 2
            best = sorted(((value / self.norms[i], i) for i, value in dots.items()), reverse=True)[
                :9
            ]
            cold = max(lexical, key=lexical.__getitem__) if max(lexical.values()) else ""
            # A handful of labels should not monopolize unrelated requests.
            if not best or (cold and cold not in self.labels and best[0][0] / norm < 0.45):
                return cold
            votes: dict[str, float] = defaultdict(float)
            for sim, i in best:
                votes[self.labels[i]] += (sim / norm) ** 3
            if cold:
                votes[cold] += 0.01 * lexical[cold] ** 2
            return max(votes, key=lambda k: votes[k] * (1 + 0.35 * lexical[k]))
        scored = []
        for value, features, prior in candidates(text):
            learned = 0.0
            for feature in features:
                n = self.frequency[feature]
                if n:
                    p = self.positive[feature]
                    learned += n / (n + 6) * math.log((p + 1) / (n - p + 4) * 4)
            scored.append((prior + learned, value))
        return max(scored, default=(0.0, ""))[1]


class Notebook:
    """One database per tenant and owner. Only the local server controls the path."""

    def __init__(self, root: Path, tenant: str, owner: str) -> None:
        if not tenant or not owner or owner == "anonymous":
            raise ValueError("需要登录")
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / (key(json.dumps([tenant, owner])) + ".sqlite3")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS samples(kind TEXT, fingerprint TEXT, run TEXT, data TEXT, PRIMARY KEY(kind,fingerprint))"
            )
            db.execute("CREATE TABLE IF NOT EXISTS library(id INTEGER PRIMARY KEY, data TEXT)")

    def reader(self, kind: str) -> Reader:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT data FROM (SELECT rowid AS seq,data FROM samples WHERE kind=? ORDER BY rowid DESC LIMIT 5000) ORDER BY seq",
                (kind,),
            )
            return Reader(kind, [json.loads(row[0]) for row in rows])

    def feedback(self, kind: str, text: str, run: str, value: str | None) -> int:
        fp = key(" ".join(text.lower().split()))
        with closing(sqlite3.connect(self.path)) as db, db:
            if value is None:
                db.execute(
                    "DELETE FROM samples WHERE kind=? AND fingerprint=? AND run=?", (kind, fp, run)
                )
            else:
                data = json.dumps(example(kind, text, value))
                db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?)", (kind, fp, run, data))
                db.execute(
                    "DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples WHERE kind=? ORDER BY rowid DESC LIMIT -1 OFFSET 5000)",
                    (kind,),
                )
            return db.execute("SELECT count(*) FROM samples WHERE kind=?", (kind,)).fetchone()[0]

    def forget_runs(self, runs: list[str]) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("DELETE FROM samples WHERE run=?", ((run,) for run in runs))

    def history(self) -> str:
        from forgeflow.skills.import_migration import Library

        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT data FROM library WHERE id=1").fetchone()
            return row[0] if row else Library().to_json()

    def update_history(self, previous: str, updated: str) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            from forgeflow.skills.import_migration import Library

            row = db.execute("SELECT data FROM library WHERE id=1").fetchone()
            if (row[0] if row else Library().to_json()) != previous:
                return False
            db.execute("INSERT OR REPLACE INTO library VALUES(1,?)", (updated,))
            return True
