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
MORE = ("supplement1", "supplement2", "supplement3")
PIPELINE = ("pipeline1", "pipeline2", "pipeline3")
FOLLOWUP = ("followup1", "followup2", "followup3")
LONG = ("long1", "long2", "long3")
CONFIRM = ("confirm",)
BLOCK = ("block1", "block2", "block3")
GUIDED = ("guided",)
FUNCTION_BATCHES = FOLLOWUP + LONG + CONFIRM + BLOCK + GUIDED
LATENCY = tuple(f"latency{i}" for i in range(1, 7))
SEALED = MODES + MORE + PIPELINE + FUNCTION_BATCHES + LATENCY
# Keep the historical exclusion set stable when rebuilding latency/inputs.json.
STREAM = ("stream1", "stream2", "stream3", "stream4")
DISPATCH = tuple(f"dispatch{i}" for i in range(1, 5))
GENERATION = tuple(f"generation{i}" for i in range(1, 5))
CHECKPOINT = tuple(f"checkpoint{i}" for i in range(1, 5))
FLEX = tuple(f"flex{i}" for i in range(1, 5))
PROJECT_BATCHES = DISPATCH + GENERATION + CHECKPOINT + FLEX
ALL_BATCHES = SEALED + STREAM + PROJECT_BATCHES


def sample(supplement: bool = False) -> list[dict[str, Any]]:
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
    rng = random.Random(0xE7930C6 if supplement else 0xCEC5D2D)
    excluded = json.loads(MANIFEST.read_bytes()) if supplement else []
    used_codes.update(row["repair"] for row in excluded)
    defects = rng.sample(sorted(set(range(164)) - used_codes), 27 if supplement else 18)
    used: dict[str, set[int]] = {}
    for prior in verified() + reserve() + final_set() + [r["writing"] for r in excluded]:
        domain, a, b = prior["source"].split("/")
        used.setdefault(domain, set()).update((int(a), int(b)))
    for row in excluded:
        used["gapminder"].update(row["population_rows"])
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
        if supplement:
            result.append(dict(writing=case, repair=defect))
            continue
        ids = [pools["gapminder"].pop() for _ in range(7)]
        numbers = [int(frames["gapminder"].iloc[j]["pop"]) for j in ids]
        result.append(dict(writing=case, repair=defect, population_rows=ids, values=numbers))
    return result


def encode(supplement: bool = False) -> bytes:
    return (json.dumps(sample(supplement), ensure_ascii=False, indent=2) + "\n").encode()


def cases(mode: str) -> list[tuple[str, str, str, str]]:
    if mode in PROJECT_BATCHES:
        from scripts.dispatch_inputs import jobs as dispatch_jobs

        return dispatch_jobs(mode)
    if mode in STREAM:
        from scripts.stream_inputs import jobs as stream_jobs

        return stream_jobs(mode)
    if mode in LATENCY:
        from scripts.latency_inputs import jobs as latency_jobs

        return latency_jobs(mode)
    if mode in PIPELINE + FUNCTION_BATCHES:
        from scripts.pipeline_inputs import jobs_for

        return jobs_for(mode)
    manifest, modes, count = (
        (ROOT / "supplement.json", MORE, 9) if mode in MORE else (MANIFEST, MODES, 6)
    )
    body = manifest.read_bytes()
    if hashlib.sha256(body).hexdigest() != manifest.with_suffix(".sha256").read_text().strip():
        raise ValueError("sealed inputs changed")
    start = modes.index(mode) * count
    jobs = []
    for i, row in enumerate(json.loads(body)[start : start + count]):
        w = row["writing"]
        jobs.append(("writing", w["prompt"], json.dumps(w, ensure_ascii=False), "paired-record"))
        if mode in MODES:
            values = row["values"]
            label, op = (("总和", sum), ("中位数", statistics.median), ("最大值", max))[i % 3]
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
    for path in (MANIFEST, ROOT / "supplement.json"):
        data = encode(path != MANIFEST)
        if data != path.read_bytes():
            raise ValueError("source records changed")
        print(hashlib.sha256(data).hexdigest())
