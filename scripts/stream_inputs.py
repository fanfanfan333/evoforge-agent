"""Another independently seeded, balanced set for cold workspace runs."""

from __future__ import annotations

import json
import random
import statistics
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts import latency_inputs as previous
from scripts.decode_holdout import SEALED, STREAM
from scripts.latency_inputs import Job, Project

ROOT = previous.ROOT.parent / "stream"
MANIFEST = ROOT / "inputs.json"


def jobs(mode: str) -> list[Job]:
    return previous.read_jobs(MANIFEST, STREAM.index(mode))


def projects() -> dict[str, Project]:
    with zipfile.ZipFile(previous.source("lat-refactory.zip")) as archive:
        return {**previous.projects(), **dict(previous.refactory(archive, 1))}


def prepare_projects(path: Path, mode: str) -> None:
    previous.write_projects(path, jobs(mode), projects())


def review(domain: str, rows: list[dict[str, Any]]) -> Job:
    if domain == "stocks":
        topic, keywords = "甲指标越高乙指标就越高", "指标|甲|乙"
        lines = [f"甲指标{r['AAPL']:.4f}，乙指标{r['MSFT']:.4f}。" for r in rows]
    elif domain == "experiment":
        topic, keywords = "首次测量结果决定后一次测量结果", "测量|结果"
        lines = [
            f"首次测量{r['experiment_1']:.2f}，后一次测量{r['experiment_2']:.2f}。" for r in rows
        ]
    else:
        topic, keywords = "账单金额越大小费就越多", "金额|小费"
        lines = [f"账单金额{r['total_bill']:.2f}，小费{r['tip']:.2f}。" for r in rows]
    title = (
        "仅根据以下材料写分析简报，分【记录】【判断】【建议】。记录段完整列出所有记录。"
        f"判断段说明能否断定{topic}并解释理由。建议段给出可操作的验证方法。"
    )
    return "writing", "\n".join([title, *lines]), keywords, "record-review"


def generate() -> bytes:
    import plotly.express as px

    from scripts.concurrent_study import cases

    rng = random.Random(0x3DFC79A)
    used = {j[1] for m in (*SEALED, "mixed", "extra", "extended") for j in cases(m)}
    pool = projects()
    used.add("ref-wrong_4_313")
    available = sorted(set(pool) - used)
    rng.shuffle(available)
    functions = [n for n in available if n.startswith("mbpp-")]
    submissions = {
        q: [n for n in available if n.startswith(f"ref-wrong_{q}_")] for q in (1, 3, 4, 5)
    }
    values = [Decimal(str(x)) for x in px.data.gapminder()["lifeExp"]]
    rng.shuffle(values)
    frames = {
        name: getattr(px.data, name)().to_dict("records")
        for name in ("stocks", "experiment", "tips")
    }
    for rows in frames.values():
        rng.shuffle(rows)
    batches = []
    for skip, stem in zip(submissions, ("prior", "run", "common", "tuned"), strict=True):
        batch: list[Job] = []
        assignments = [q for q in submissions if q != skip]
        for i, (domain, question) in enumerate(zip(frames, assignments, strict=True), 1):
            measured = json.loads((previous.ROOT / f"{stem}{i}.json").read_bytes())
            note = previous.make_note("latency-" + stem, i, measured)
            analysis = review(domain, [frames[domain].pop() for _ in range(5)])
            for writing, code in ((note, functions.pop()), (analysis, submissions[question].pop())):
                label, op = (("总和", sum), ("中位数", statistics.median), ("最大值", max))[
                    len(batch) // 3 % 3
                ]
                sample = [values.pop() for _ in range(9)]
                text = f"求下列数字的{label}，只输出数字。\n" + " ".join(map(str, sample))
                answer = format(Decimal(op(sample)).normalize(), "f")
                batch.extend(
                    [
                        writing,
                        ("stats", text, answer, ""),
                        ("repair", code, previous.digest(pool[code]), ""),
                    ]
                )
        fresh = {item[1] for item in batch}
        if len(fresh) != 18 or fresh & used:
            raise ValueError("repeated input")
        used.update(fresh)
        batches.append(batch)
    return (json.dumps(batches, ensure_ascii=False, indent=2) + "\n").encode()


if __name__ == "__main__":
    if generate() != MANIFEST.read_bytes() or sum(len(jobs(m)) for m in STREAM) != 72:
        raise ValueError("source records changed")
    print("72 distinct tasks verified")
