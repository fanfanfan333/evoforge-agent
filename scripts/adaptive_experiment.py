"""Offline public-input repair candidates with a separate, post-generation test phase."""

from __future__ import annotations

import ast
import json
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from forgeflow.evaluation.repair import adjudicate, digest, isolated_tests
from forgeflow.experience.adaptive_repair import compact_prompt
from forgeflow.experience.repair_policy import procedures
from scripts.quix_evolution import freeze
from scripts.repair_continual import SHA, split_case
from scripts.run_evolution_benchmark import generate

MODEL = "qwen3:4b-instruct-2507-q4_K_M"


def apply_function(src: str, name: str, output: str) -> str:
    (old,) = [f for f in ast.parse(src).body if isinstance(f, ast.FunctionDef) and f.name == name]
    cleaned = output.strip().removeprefix("```python").removesuffix("```").strip()
    imports = {
        ast.dump(n) for n in ast.parse(src).body if isinstance(n, (ast.Import, ast.ImportFrom))
    }
    (func,) = [n for n in ast.parse(cleaned).body if ast.dump(n) not in imports]
    if (
        not isinstance(func, ast.FunctionDef)
        or func.name != name
        or func.decorator_list
        or ast.dump(func.args) != ast.dump(old.args)
    ):
        raise ValueError("changed signature or scope")
    lines = src.splitlines(True)
    lines[old.lineno - 1 : old.end_lineno] = [(ast.get_source_segment(cleaned, func) or "") + "\n"]
    changed = "".join(lines)
    ast.parse(changed)
    return changed


def candidate(src: bytes, case: dict[str, Any], route: str) -> tuple[bytes, dict[str, Any]]:
    if route != "compact":
        patch, usage = generate({"subject.py": src}, case, MODEL, procedures()[route], limit=1024)
        if not patch:
            return b"", usage
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "subject.py"
            file.write_bytes(src)
            subprocess.run(
                ["git", "apply", "--whitespace=nowarn", "-"], cwd=d, input=patch, check=True
            )
            return file.read_bytes(), usage
    prompt = compact_prompt(src.decode(), case["symbol"], case["issue"])
    payload = dict(
        model=MODEL,
        messages=[dict(role="user", content=prompt)],
        stream=False,
        think=False,
        options=dict(seed=42, num_ctx=8192, num_predict=1024, temperature=0),
    )
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=240) as response:
        data = json.load(response)
    usage = dict(
        input_tokens=data.get("prompt_eval_count"),
        output_tokens=data.get("eval_count"),
        seed=42,
        limit=1024,
        prompt_hash=digest(prompt.encode()),
    )
    try:
        updated = apply_function(src.decode(), case["symbol"], data["message"]["content"]).encode()
        return updated if updated != src else b"", usage
    except (ValueError, SyntaxError):
        return b"", {**usage, "error": "invalid_edit"}


def rows(path: Path):
    import pyarrow.parquet as pq

    if digest(path.read_bytes()) != SHA:
        raise ValueError("unexpected dataset")
    return pq.read_table(
        path,
        columns=[
            "task_id",
            "entry_point",
            "prompt",
            "buggy_solution",
            "instruction",
            "test_setup",
            "test",
        ],
    ).to_pylist()


def score(before, after):
    targets = sorted(k for k, v in before.items() if v == "failed")
    result = adjudicate(before, after, targets)
    return "unmeasured" if result == "not_reproduced" else result


def check(src: bytes, contract: bytes, image: str) -> dict[str, str]:
    if not src:
        return {}
    try:
        return isolated_tests({"subject.py": src}, contract, image, timeout=15)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return {}


def run_one(row, route, image, folder):
    src, case, contract = split_case(row)
    receipt = folder / (route + ".json")
    if not receipt.exists():
        start = time.monotonic()
        code, usage = candidate(src, case, route)
        after = check(code, contract, image)
        freeze(
            receipt,
            dict(
                sha=digest(src),
                contract=digest(contract),
                code_hash=digest(code),
                usage=usage,
                after=after,
                seconds=round(time.monotonic() - start, 3),
            ),
        )
    result = json.loads(receipt.read_bytes())
    if result["sha"] != digest(src) or result["contract"] != digest(contract):
        raise ValueError("source or tests changed")
    return result
