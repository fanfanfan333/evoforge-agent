"""Freeze a new cohort drawn from three Vega datasets and unused MBPP functions."""

from __future__ import annotations

import csv
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from scripts.concurrent_study import cases
from scripts.decode_holdout import BLOCK, GUIDED, SEALED
from scripts.pipeline_inputs import unused_functions

ROOT = Path("docs/quality/evolution/block-decoding")
INPUTS = ROOT / "inputs.json"
REV = "26a83be04c055de257b9807d189a8ee409a14935"
SOURCES = {
    "cars.json": "f686a53678b21f4231e2f6a5ba7ce5761d9d39204fccdea1caa29fb8c460e319",
    "penguins.json": "0facf769609f1205b82cbceb8238c36af3e6147a0ca0e163902cc6281ce3e917",
    "seattle-weather.csv": "0845078a290b48e3149ab8639966824110a251db4e06fc144c06ebb534af23be",
}


def source(name: str) -> bytes:
    data = (Path(".pytest_cache") / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCES[name]:
        raise ValueError("source changed")
    return data


def previous() -> set[str]:
    return {
        t[1]
        for m in (*SEALED, "extra", "mixed", "extended")
        if m not in BLOCK + GUIDED
        for t in cases(m)
    }


def generate(*, guided: bool = False) -> bytes:
    rng = random.Random(0x07DE6B3)
    used = previous()
    functions = sorted(k for k in unused_functions() if f"mbpp-{k}" not in used)
    if len(functions) != 15:
        raise ValueError("unexpected MBPP remainder")
    rng.shuffle(functions)
    tables: dict[str, list[dict[str, Any]]] = {
        "cars": json.loads(source("cars.json")),
        "birds": json.loads(source("penguins.json")),
        "weather": list(csv.DictReader(source("seattle-weather.csv").decode().splitlines())),
    }
    pools = {
        name: [i for i, r in enumerate(rows) if None not in r.values()]
        for name, rows in tables.items()
    }
    for pool in pools.values():
        rng.shuffle(pool)
    batches = []
    for index in range(4 if guided else 3):
        if index == 3:
            functions = sorted(k for k in unused_functions(reserve=True) if f"mbpp-{k}" not in used)
            rng.shuffle(functions)
        tasks: list[dict[str, Any]] = []
        for i in range(7):
            name = ("cars", "birds", "weather")[(index + i) % 3]
            indices = [pools[name].pop() for _ in range(6)]
            rows = [tables[name][j] for j in indices]
            if name == "cars":
                ask, topic = "能否认定马力越大就一定越耗油", "马力|耗油|油耗|燃油"
                facts = [
                    f"{r['Name']}，马力{r['Horsepower']}，每加仑行驶{r['Miles_per_Gallon']}英里。"
                    for r in rows
                ]
            elif name == "birds":
                ask, topic = "是否足以断定鳍肢长度决定企鹅体重", "鳍肢|体重"
                facts = [
                    f"{r['Species']}，鳍肢长{r['Flipper Length (mm)']}毫米，体重{r['Body Mass (g)']}克。"
                    for r in rows
                ]
            else:
                ask, topic = "能否据此证明降水导致最高气温降低", "降水|气温|温度"
                facts = [
                    f"{r['date']}，降水量{r['precipitation']}毫米，最高气温{r['temp_max']}摄氏度。"
                    for r in rows
                ]
            prompt = (
                "仅根据以下数据写调查简报，分【记录】【判断】【建议】。记录段原样保留全部数据。"
                f"判断段说明{ask}并给出理由。建议段写出可行的验证方法。\n" + "\n".join(facts)
            )
            tasks.append(dict(domain=name, indices=indices, review=prompt, topic=topic))
            if i < 6:
                sample = [pools["weather"].pop() for _ in range(7)]
                values = [tables["weather"][j]["wind"] for j in sample]
                tasks.append(dict(wind=sample, values=values, op=i % 3))
            if i < 5:
                tasks.append(dict(mbpp=functions.pop()))
        batches.append(tasks)
    return (
        json.dumps(batches[3:] if guided else batches, ensure_ascii=False, indent=2) + "\n"
    ).encode()


if __name__ == "__main__":
    if (
        generate() != INPUTS.read_bytes()
        or generate(guided=True) != (ROOT / "guided.json").read_bytes()
    ):
        raise ValueError("changed inputs")
    fresh = {t[1] for m in BLOCK + GUIDED for t in cases(m)}
    if len(fresh) != 72 or fresh & previous():
        raise ValueError("duplicate input")
    print("72 distinct tasks verified")
