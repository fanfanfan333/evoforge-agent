"""Independent workspace cohort. Generate from pinned sources before development."""

from __future__ import annotations

import ast
import hashlib
import json
import random
import re
import statistics
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts.decode_holdout import BLOCK, CONFIRM, FOLLOWUP, GUIDED, LONG, MODES, MORE, PIPELINE
from scripts.decode_holdout import ROOT as PREVIOUS
from scripts.unseen_domains import final_set, make_row, reserve, verified

ROOT = Path("docs/quality/evolution/pipeline")
INPUTS = ROOT / "inputs.json"
ADDITIONAL = ROOT / "followup.json"
LONG_INPUTS = ROOT.parent / "long-generation" / "inputs.json"


def generate(*, followup: bool = False) -> bytes:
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
    if followup:
        for batch in json.loads(INPUTS.read_bytes()):
            for item in batch:
                if "writing" in item:
                    domain, left, right = item["writing"]["source"].split("/")
                    for idx in (left, right):
                        pools[domain].remove(int(idx))
                else:
                    for idx in item.get("indices", []):
                        pools["gapminder"].remove(idx)
        wind = px.data.wind()
        wind_ids = list(range(len(wind)))
        rng.shuffle(wind_ids)
        functions = list(unused_functions())
        rng.shuffle(functions)
    batches: list[list[dict[str, Any]]] = []
    for batch in range(3):
        rows: list[dict[str, Any]] = []
        for i in range(6 if followup else 7):
            domain = list(frames)[(batch + i) % 3]
            df, pool = frames[domain], pools[domain]
            case = None
            while case is None:
                a, b = pool.pop(), pool.pop()
                case = make_row(domain, df.iloc[a], df.iloc[b], a, b)
            rows.append(dict(writing=case))
            if followup:
                ids = [wind_ids.pop() for _ in range(7)]
                values = [str(wind.iloc[j].frequency) for j in ids]
                rows.append(dict(wind=ids, values=values, op=i % 3))
                rows.append(dict(mbpp=functions.pop()))
                continue
            if i < 6:
                ids = [pools["gapminder"].pop() for _ in range(7)]
                values = [str(frames["gapminder"].iloc[j].lifeExp) for j in ids]
                rows.append(dict(indices=ids, values=values, op=i % 3))
            if i < 5:
                rows.append(dict(repair=defects.pop()))
        batches.append(rows)
    return (json.dumps(batches, ensure_ascii=False, indent=2) + "\n").encode()


def unused_functions(*, reserve: bool = False) -> dict[str, tuple[bytes, dict[str, str]]]:
    """Exclude both splits used in the operator study. Keep only the public signature."""
    import pyarrow.parquet as pq

    from scripts.operator_study import tasks

    data = Path(".pytest_cache")
    previous = [item for items in tasks(data).values() for item in items]
    excluded = {item["id"] for item in previous}
    seen = {item["fingerprint"] for item in previous}
    projects = {}
    rows = pq.read_table(data / "mbpp-test.parquet").to_pylist()
    if reserve:
        # Exclude even the functions that didn't qualify for earlier test batches.
        for row in rows:
            excluded.add(str(row["task_id"]))
            try:
                seen.add(hashlib.sha256(ast.dump(ast.parse(row["code"])).encode()).hexdigest())
            except SyntaxError:
                pass
        rows = pq.read_table(data / "mbpp-train.parquet").to_pylist()
    for row in rows:
        key, tests = str(row["task_id"]), row["test_list"]
        if key in excluded or len(tests) < 3 or row["test_imports"]:
            continue
        try:
            tree = ast.parse(row["code"])
        except SyntaxError:
            continue
        if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
            continue
        fn = tree.body[0]
        digest = hashlib.sha256(ast.dump(tree).encode()).hexdigest()
        if digest in seen or fn.decorator_list or fn.name.startswith("test_"):
            continue
        seen.add(digest)
        fn.body = [ast.Expr(ast.Constant(row["prompt"])), ast.Pass()]
        stub = (ast.unparse(ast.fix_missing_locations(fn)) + "\n").encode()
        prefix = "from subject import *\n"
        checks = {"example_test": prefix + tests[0], "test": prefix + "\n".join(tests[1:])}
        projects[key] = stub, checks
    return projects


def prepare_functions(path: Path, mode: str) -> None:
    projects = unused_functions(reserve=mode in GUIDED)
    for kind, name, _, _ in jobs_for(mode):
        if kind != "repair":
            continue
        stub, checks = projects[name.removeprefix("mbpp-")]
        folder = path / name
        (folder / "src").mkdir(parents=True, exist_ok=False)
        (folder / "src/subject.py").write_bytes(stub)
        (folder / "checks.json").write_bytes(json.dumps(checks).encode())


def jobs_for(mode: str) -> list[tuple[str, str, str, str]]:
    modes: tuple[str, ...]
    path, modes = (ADDITIONAL, FOLLOWUP) if mode in FOLLOWUP else (INPUTS, PIPELINE)
    if mode in LONG:
        path, modes = LONG_INPUTS, LONG
    if mode in CONFIRM:
        path, modes = LONG_INPUTS.with_name("confirm.json"), CONFIRM
    if mode in BLOCK:
        path, modes = ROOT.parent / "block-decoding" / "inputs.json", BLOCK
    if mode in GUIDED:
        path, modes = ROOT.parent / "block-decoding" / "guided.json", GUIDED
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != path.with_suffix(".sha256").read_text().strip():
        raise ValueError("changed pipeline inputs")
    jobs = []
    for row in json.loads(data)[modes.index(mode)]:
        if "review" in row:
            jobs.append(("writing", row["review"], row["topic"], "record-review"))
        elif "writing" in row:
            case = row["writing"]
            jobs.append(
                ("writing", case["prompt"], json.dumps(case, ensure_ascii=False), "paired-record")
            )
        elif "repair" in row:
            jobs.append(("repair", f"hep-{row['repair']}", "", ""))
        elif "mbpp" in row:
            jobs.append(("repair", f"mbpp-{row['mbpp']}", "", ""))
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

    if generate() != INPUTS.read_bytes() or generate(followup=True) != ADDITIONAL.read_bytes():
        raise ValueError("changed sources")
    seen = {job[1] for mode in ("mixed", "extended", "extra", *MODES, *MORE) for job in cases(mode)}
    fresh = {job[1] for mode in PIPELINE + FOLLOWUP for job in jobs_for(mode)}
    if len(fresh) != 108 or fresh & seen:
        raise ValueError("duplicate inputs")
    print(INPUTS.with_suffix(".sha256").read_text().strip())
