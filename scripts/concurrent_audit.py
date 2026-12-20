"""Re-score archived workspace answers without sending any requests or changing runs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from scripts.concurrent_study import cases

ROOT = Path("docs/quality/evolution/concurrent")
PAIRS = {
    "mixed": ("release-control", "release-upgrade", "release-repeat"),
    "writing": ("writing-control", "writing-final"),
    "repair": ("repair-control", "repair-check"),
    "stats": ("stats-control", "stats-final"),
}


def audit(path: Path, mode: str) -> dict[str, Any]:
    data = json.loads(path.read_bytes())
    if data["mode"] != mode or data["clients"] != 8 or len(data["rows"]) != data["total"]:
        raise ValueError("different load")
    checked = 0
    outliers = []
    for row, (kind, prompt, expected, action) in zip(data["rows"], cases(mode), strict=True):
        if (row["kind"], row["prompt"], row["expected"], row["action"]) != (
            kind,
            prompt,
            expected,
            action,
        ):
            raise ValueError("cohort changed")
        answer = row.get("answer", "")
        if kind == "repair":
            report = row.get("report", {})
            valid = report.get("outcome") == "verified" and "failed" in report["original"].values()
            if valid and not row.get("reused"):
                final = report["attempts"][-1]
                if (
                    final["outcome"] != "verified"
                    or final["candidate"] != report["candidate"]
                    or set(final["result"]) != set(report["original"])
                    or set(final["result"].values()) != {"passed"}
                ):
                    raise ValueError("incomplete verification")
        elif kind in ("brief", "writing"):
            valid = (
                all(
                    re.search(r"(?<![\d.])" + re.escape(x) + r"(?!\d)", answer)
                    for x in expected.split()
                )
                and all(label in answer for label in re.findall(r"【(.*?)】", prompt))
                and bool(re.search(action, answer))
            )
            # A second, stricter screen. Additional numbers can be legitimate
            # calculations or list numbering. Flag these for a human review.
            numbers = r"\d+(?:\.\d+)?"
            allowed = set(re.findall(numbers, prompt.partition("\n")[2] + " " + expected))
            extra = set(re.findall(numbers, answer)) - allowed
            if row["ok"] and extra:
                outliers.append(dict(task=prompt.splitlines()[0], extra=sorted(extra)))
        else:
            valid = answer == expected
        if row["ok"] != (row.get("status") == "completed" and valid):
            raise ValueError("incorrect score")
        checked += int(row["ok"])
    if checked != data["ok"]:
        raise ValueError("wrong aggregate")
    return dict(
        total=data["total"],
        passed=checked,
        seconds=data["seconds"],
        p95_ms=data["p95_ms"],
        reused=sum(bool(row.get("reused")) for row in data["rows"]),
        without_extra_numbers=checked - len(outliers),
        review=outliers,
    )


def summary() -> dict[str, Any]:
    return {
        name: audit(ROOT / (name + ".json"), mode)
        for mode, names in PAIRS.items()
        for name in names
    }


if __name__ == "__main__":
    print(json.dumps(summary(), ensure_ascii=False, indent=2))
