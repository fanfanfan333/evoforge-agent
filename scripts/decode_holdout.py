"""Freeze new source rows before tuning. Only the client sees the scoring data."""

from __future__ import annotations

import hashlib
import json
import random
import re
import statistics
import subprocess
from pathlib import Path
from typing import Any

from scripts.unseen_domains import final_set, make_row, reserve, verified

ROOT = Path("docs/quality/evolution/decode")
MANIFEST = ROOT / "inputs.json"
REV = "cec5d2da83a3ef6a304caeafcc41bd6d3fb30ba6"
MODES = ("sealed1", "sealed2", "sealed3")


def sample() -> list[dict[str, Any]]:
    import plotly.express as px

    from scripts.repair_continual import HELD, TRAIN

    previous = subprocess.check_output(
        [
            "git",
            "grep",
            "-h",
            "-o",
            "-E",
            "(Python/|hep-)[0-9]+",
            REV,
            "--",
            "docs/quality/evolution/*.json",
        ]
    )
    used_codes = set(TRAIN + HELD) | {int(i) for i in re.findall(rb"\d+", previous)}
    rng = random.Random(0xCEC5D2D)
    defects = rng.sample(sorted(set(range(164)) - used_codes), 18)
    used: dict[str, set[int]] = {}
    for prior in verified() + reserve() + final_set():
        domain, a, b = prior["source"].split("/")
        used.setdefault(domain, set()).update((int(a), int(b)))
    frames = {k: getattr(px.data, k)() for k in ("gapminder", "tips", "carshare")}
    pools = {k: sorted(set(range(len(df))) - used[k]) for k, df in frames.items()}
    for ids in pools.values():
        rng.shuffle(ids)
    result = []
    for i, defect in enumerate(defects):
        name = list(frames)[i % len(frames)]
        pool, frame = pools[name], frames[name]
        case = None
        while not case:
            x, y = pool.pop(), pool.pop()
            case = make_row(name, frame.iloc[x], frame.iloc[y], x, y)
        ids = [pools["gapminder"].pop() for _ in range(7)]
        numbers = [int(frames["gapminder"].iloc[j]["pop"]) for j in ids]
        result.append(dict(writing=case, repair=defect, population_rows=ids, values=numbers))
    return result


def encode() -> bytes:
    return (json.dumps(sample(), ensure_ascii=False, indent=2) + "\n").encode()


def cases(mode: str) -> list[tuple[str, str, str, str]]:
    body = MANIFEST.read_bytes()
    if hashlib.sha256(body).hexdigest() != MANIFEST.with_suffix(".sha256").read_text().strip():
        raise ValueError("sealed inputs changed")
    start = MODES.index(mode) * 6
    jobs = []
    for i, row in enumerate(json.loads(body)[start : start + 6]):
        w, values = row["writing"], row["values"]
        label, op = (("总和", sum), ("中位数", statistics.median), ("最大值", max))[i % 3]
        jobs.append(("writing", w["prompt"], json.dumps(w, ensure_ascii=False), "paired-record"))
        jobs.append(
            (
                "stats",
                f"计算以下数据的{label}，只输出数字。\n" + " ".join(map(str, values)),
                str(op(values)),
                "",
            )
        )
        jobs.append(("repair", f"hep-{row['repair']}", "", ""))
    return jobs


if __name__ == "__main__":
    data = encode()
    if data != MANIFEST.read_bytes():
        raise ValueError("source records changed")
    print(hashlib.sha256(data).hexdigest())
