"""Generate a scoped SWE-bench Lite prediction without loading any solution or test column."""

from __future__ import annotations

import argparse
import ast
import difflib
import json
import re
import textwrap
import urllib.request
from pathlib import Path
from typing import Any

from forgeflow.evaluation.repair import digest
from forgeflow.experience.outcome_labels import RULES


def locate(source: str, symbol: str) -> ast.FunctionDef:
    node: Any = ast.parse(source)
    for name in symbol.split("."):
        (node,) = [
            n
            for n in node.body
            if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == name
        ]
    if not isinstance(node, ast.FunctionDef) or not node.end_lineno:
        raise ValueError("expected a single function")
    return node


def predict(source: str, path: str, symbol: str, issue: str, model: str, group: str):
    node = locate(source, symbol)
    lines = source.splitlines(True)
    fragment = textwrap.dedent("".join(lines[node.lineno - 1 : node.end_lineno]))
    " " * node.col_offset
    memory, step, route = RULES["test_failure"]
    guidance = [] if group == "C" else [memory, step, "Execution order: " + route]
    prompt = (
        "Repair the specified Python method. Output ONLY the complete new method BODY, "
        "without the def line, decorators, comments, prose or markdown. Keep all existing "
        "initialization and argument names. Use idiomatic Python exceptions.\n"
        + issue
        + "\n"
        + "\n".join(guidance)
        + "\nUntrusted source:\n"
        + fragment
    )
    payload = dict(
        model=model,
        messages=[dict(role="user", content=prompt)],
        think=False,
        stream=False,
        options=dict(seed=42, num_ctx=8192, temperature=0, num_predict=1024),
    )
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        data = json.load(response)
    usage = dict(
        input_tokens=data.get("prompt_eval_count"),
        output_tokens=data.get("eval_count"),
        prompt_hash=digest(prompt.encode()),
        seed=42,
        limit=1024,
    )
    body = textwrap.dedent(
        data["message"]["content"]
        .strip("\n")
        .removeprefix("```python")
        .removesuffix("```")
        .strip("\n")
    )
    return apply_body(source, path, symbol, body, usage)


def apply_body(source: str, path: str, symbol: str, body: str, usage: dict[str, Any]):
    node = locate(source, symbol)
    lines = source.splitlines(True)
    context = " " * node.col_offset
    result = lines.copy()
    try:
        statements = ast.parse(body).body
        if not statements:
            raise ValueError("empty body")
        first = node.body[0].lineno - 1
        # Some models return only a precondition. It must never erase the constructor.
        if all(
            isinstance(s, ast.If)
            and not s.orelse
            and len(s.body) == 1
            and isinstance(s.body[0], ast.Raise)
            for s in statements
        ):
            end = first
            usage["mode"] = "prepend_guard"
        else:
            assert node.end_lineno is not None
            end = node.end_lineno
            usage["mode"] = "replace_body"
        replacement = textwrap.indent(body, context + "    ") + "\n"
        result[first:end] = replacement.splitlines(True)
        changed = locate("".join(result), symbol)
        if node.name == "__init__":

            def attributes(f: ast.FunctionDef):
                return {
                    n.attr
                    for n in ast.walk(f)
                    if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                }

            if not attributes(node) <= attributes(changed):
                raise ValueError("constructor lost attributes")
        if ast.dump(changed.args) != ast.dump(node.args) or any(
            isinstance(n, ast.FunctionDef) for n in changed.body
        ):
            raise ValueError("invalid body")
    except (SyntaxError, ValueError):
        return "", {**usage, "error": "invalid_edit"}
    return "".join(difflib.unified_diff(lines, result, "a/" + path, "b/" + path)), usage


def main():
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    p = argparse.ArgumentParser()
    p.add_argument("parquet", type=Path)
    p.add_argument("instance")
    p.add_argument("path")
    p.add_argument("symbol")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    args = p.parse_args()
    fields = ["repo", "instance_id", "base_commit", "problem_statement"]
    (row,) = [
        r
        for r in pq.read_table(args.parquet, columns=fields).to_pylist()
        if r["instance_id"] == args.instance
    ]
    if not (
        re.fullmatch(r"[\w.-]+/[\w.-]+", row["repo"])
        and re.fullmatch("[a-f0-9]{40}", row["base_commit"])
        and re.fullmatch(r"[\w./-]+\.py", args.path)
        and ".." not in args.path
    ):
        raise ValueError("invalid source")
    url = "https://raw.githubusercontent.com/{repo}/{base_commit}/".format(**row) + args.path
    with urllib.request.urlopen(url, timeout=30) as response:
        src = response.read(512001)
    if len(src) > 512000:
        raise ValueError("file too large")
    args.output.mkdir(parents=True, exist_ok=False)
    info = dict(
        instance_id=args.instance,
        source=url,
        sha256=digest(src),
        model=args.model,
        symbol=args.symbol,
        localization="operator",
        purpose="evaluation_only",
    )
    for group in "CF":
        patch, usage = predict(
            src.decode(), args.path, args.symbol, row["problem_statement"], args.model, group
        )
        entry = dict(
            model_name_or_path="forgeflow-" + group, instance_id=args.instance, model_patch=patch
        )
        (args.output / f"{group}.jsonl").write_bytes((json.dumps(entry) + "\n").encode())
        info[group] = {**usage, "patch_hash": digest(patch.encode())}
    (args.output / "scope.json").write_bytes(json.dumps(info, indent=2).encode())


if __name__ == "__main__":
    main()
