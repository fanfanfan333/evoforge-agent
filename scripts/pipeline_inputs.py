"""Independent workspace cohort. Generate from pinned sources before development."""

from __future__ import annotations

import hashlib
import json
import random
import re
import statistics
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts.decode_holdout import MODES, MORE, PIPELINE
from scripts.decode_holdout import ROOT as PREVIOUS
from scripts.unseen_domains import final_set, make_row, reserve, verified

ROOT = Path("docs/quality/evolution/pipeline")
INPUTS = ROOT / "inputs.json"


def generate() -> bytes:
    import plotly.express as px

    from scripts.repair_continual import HELD, TRAIN

    archive = subprocess.check_output(
        [
            "git",
            "grep",
            "-h",
            "-o",
            "-E",
            "(Python/|hep-)[0-9]+",
            "5f1829d059366f1150bee92278e405f813c2bcae",
            "--",
            "docs/quality/evolution/*.json",
        ]
    )
    used = set(TRAIN + HELD) | {int(i) for i in re.findall(rb"\d+", archive)}
    rng = random.Random(0x5F1829D)
    prior = verified() + reserve() + final_set()
    blocked: dict[str, set[int]] = {"gapminder": set()}
    for name in ("inputs", "supplement"):
        for row in json.loads((PREVIOUS / f"{name}.json").read_bytes()):
            used.add(row["repair"])
            prior.append(row["writing"])
            blocked["gapminder"].update(row.get("population_rows", []))
    for item in prior:
        domain, left, right = item["source"].split("/")
        blocked.setdefault(domain, set()).update((int(left), int(right)))
    defects = sorted(set(range(164)) - used)
    if len(defects) != 15:
        raise ValueError("Unexpected number of remaining defects")
    rng.shuffle(defects)
    frames = {k: getattr(px.data, k)() for k in ("gapminder", "tips", "carshare")}
    pools = {k: sorted(set(range(len(df))) - blocked[k]) for k, df in frames.items()}
    for ids in pools.values():
        rng.shuffle(ids)
    batches: list[list[dict[str, Any]]] = []
    for batch in range(3):
        rows: list[dict[str, Any]] = []
        for i in range(7):
            domain = list(frames)[(batch + i) % 3]
            df, pool = frames[domain], pools[domain]
            case = None
            while case is None:
                a, b = pool.pop(), pool.pop()
                case = make_row(domain, df.iloc[a], df.iloc[b], a, b)
            rows.append(dict(writing=case))
            if i < 6:
                ids = [pools["gapminder"].pop() for _ in range(7)]
                values = [str(frames["gapminder"].iloc[j].lifeExp) for j in ids]
                rows.append(dict(indices=ids, values=values, op=i % 3))
            if i < 5:
                rows.append(dict(repair=defects.pop()))
        batches.append(rows)
    return (json.dumps(batches, ensure_ascii=False, indent=2) + "\n").encode()


def jobs_for(mode: str) -> list[tuple[str, str, str, str]]:
    data = INPUTS.read_bytes()
    if hashlib.sha256(data).hexdigest() != INPUTS.with_suffix(".sha256").read_text().strip():
        raise ValueError("changed pipeline inputs")
    jobs = []
    for row in json.loads(data)[PIPELINE.index(mode)]:
        if "writing" in row:
            case = row["writing"]
            jobs.append(
                ("writing", case["prompt"], json.dumps(case, ensure_ascii=False), "paired-record")
            )
        elif "repair" in row:
            jobs.append(("repair", f"hep-{row['repair']}", "", ""))
        else:
            label, op = (("总和", sum), ("中位数", statistics.median), ("最大值", max))[row["op"]]
            answer = op(list(map(Decimal, row["values"])))
            jobs.append(
                (
                    "stats",
                    f"计算以下数据的{label}，只输出数字。\n" + " ".join(row["values"]),
                    format(Decimal(answer).normalize(), "f"),
                    "",
                )
            )
    return jobs


if __name__ == "__main__":
    from scripts.concurrent_study import cases

    if generate() != INPUTS.read_bytes():
        raise ValueError("changed sources")
    seen = {job[1] for mode in ("mixed", "extended", "extra", *MODES, *MORE) for job in cases(mode)}
    fresh = {job[1] for mode in PIPELINE for job in jobs_for(mode)}
    if len(fresh) != 54 or fresh & seen:
        raise ValueError("duplicate inputs")
    print(INPUTS.with_suffix(".sha256").read_text().strip())
