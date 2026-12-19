"""Repair Python import breaks locally. The source stays read-only. No network except loopback Ollama."""

from __future__ import annotations

import argparse
import difflib
import json
import subprocess
import urllib.request
from functools import partial
from pathlib import Path
from typing import Any

from forgeflow.evaluation.migration_checks import check_sources, probe_symbols
from forgeflow.runtime.migration import Files, solve
from forgeflow.skills.import_migration import Failure, Library, Move
from forgeflow.skills.spec_validator import validate_skill_md

MODEL = "qwen3:4b-instruct-2507-q4_K_M"


def ollama(endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/" + endpoint,
        data=json.dumps(payload).encode() if payload else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def propose(issue: Failure, names: list[str]) -> tuple[Move | None, int]:
    prompt = (
        f"Fix a Python 3.11 compatibility error: {issue.module}.{issue.name} is missing. "
        f"The project refers to these symbols of {issue.module}: {', '.join(names)}. "
        "Find the standard library submodule where the missing symbol moved. "
        "List ALL listed symbols which moved to that same submodule, excluding those still available in the old module. "
        'Return JSON only, {"target":"fully.qualified.submodule","names":["symbol"]}.'
    )
    data = ollama(
        "chat",
        dict(
            model=MODEL,
            messages=[dict(role="user", content=prompt)],
            stream=False,
            format="json",
            think=False,
            options=dict(temperature=0, seed=42, num_ctx=4096, num_predict=256),
        ),
    )
    cost = data["prompt_eval_count"] + data["eval_count"]
    try:
        answer = json.loads(data["message"]["content"])
        if not isinstance(answer["names"], list) or not isinstance(answer["target"], str):
            return None, cost
        return Move(issue.module, answer["target"], tuple(sorted(set(answer["names"])))), cost
    except (KeyError, TypeError, ValueError):
        return None, cost


def pin_image(tag: str) -> str:
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True
    ).strip()


def patch(before: Files, after: Files) -> str:
    return "".join(
        line
        for k in sorted(before)
        if before[k] != after[k]
        for line in difflib.unified_diff(
            before[k].decode().splitlines(True),
            after[k].decode().splitlines(True),
            "a/" + k,
            "b/" + k,
        )
    )


def export(library: Library, directory: Path) -> None:
    text = library.markdown()
    if not validate_skill_md(text).ok:
        raise ValueError("invalid skill document")
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "SKILL.md").write_bytes(text.encode())
    (directory / "history.json").write_bytes(library.to_json().encode())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Python source root with importable modules")
    parser.add_argument(
        "checks", type=Path, help="Trusted JSON object mapping check IDs to Python assertions"
    )
    parser.add_argument("output", type=Path, help="New directory for report and proposed diff")
    parser.add_argument("--library", type=Path, help="Prior workspace history.json")
    parser.add_argument(
        "--image",
        default="python:3.11-slim",
        help="Existing local Docker image running CPython 3.11",
    )
    parser.add_argument(
        "--learn", action="store_true", help="Write an updated local draft, never publish"
    )
    args = parser.parse_args()
    image = pin_image(args.image)
    files = {
        p.relative_to(args.source).as_posix(): p.read_bytes()
        for p in args.source.rglob("*.py")
        if not p.is_symlink() and p.resolve().is_relative_to(args.source.resolve())
    }
    checks = json.loads(args.checks.read_bytes())
    lib = Library.from_json(args.library.read_text(encoding="utf8")) if args.library else Library()
    args.output.mkdir(parents=True, exist_ok=False)
    result = solve(
        files,
        lambda state: check_sources(state, checks, image),
        propose,
        lib,
        learn=args.learn,
        probe=partial(probe_symbols, image=image),
    )
    (args.output / "report.json").write_bytes(
        json.dumps(dict(result.report, image=image), indent=2).encode()
    )
    if result.report["outcome"] == "verified":
        (args.output / "proposal.diff").write_bytes(patch(files, result.files).encode())
    if args.learn:
        export(lib, args.output / "draft")
    print(json.dumps(result.report, ensure_ascii=False))
    if result.report["outcome"] not in ("verified", "already_passed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
