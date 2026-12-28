"""Bounded, single-expression repair search. Only store abstract actions from verified patches."""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from forgeflow.experience.operator_learning import INVERSE, sites

History = dict[str, str]


@dataclass(frozen=True)
class Edit:
    path: str
    data: bytes
    action: str


def _alternatives(tree: ast.Module) -> Iterator[tuple[ast.expr, str, str]]:
    for site in sites(tree):
        if not isinstance(site.parent, (ast.Compare, ast.BinOp, ast.BoolOp)):
            continue
        other = INVERSE[site.op]
        site.set_op(other)
        value = ast.unparse(site.parent)
        site.set_op(site.op)
        yield site.parent, value, site.op + ">" + other
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value <= 100:
            for delta in (1, -1):
                yield node, str(node.value + delta), "integer" + str(delta)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "range"
            and node.args
        ):
            stop = node.args[min(1, len(node.args) - 1)]
            for op in ("+", "-"):
                yield stop, "(" + ast.unparse(stop) + ") " + op + " 1", "stop" + op
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            yield node, str(not node.value), "invert-bool"
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
            yield node, "abs(" + ast.unparse(node) + ")", "absolute-difference"
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            inverse = {
                "islower": "isupper",
                "isupper": "islower",
                "upper": "lower",
                "lower": "upper",
                "floor": "ceil",
                "ceil": "floor",
            }
            if node.attr in inverse:
                yield (
                    node,
                    ast.unparse(node.value) + "." + inverse[node.attr],
                    "attribute:" + node.attr,
                )
        elif (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id in ("min", "max")
        ):
            yield node, ("max" if node.id == "min" else "min"), "extremum"


def _idioms(tree: ast.Module) -> Iterator[tuple[ast.expr, str, str]]:
    """Propose, never assume, the intended semantics of common list/string operations."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Call):
            call = node.value
            if (
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "sort"
                and not call.args
                and all(kw.arg in {"key", "reverse"} for kw in call.keywords)
            ):
                # list.sort mutates its receiver and returns None.
                base = ast.unparse(call.func.value)
                args = "".join(", " + ast.unparse(kw) for kw in call.keywords)
                yield call, f"sorted({base}{args})", "return-sorted"
                if any(kw.arg == "reverse" for kw in call.keywords):
                    args = "".join(
                        ", " + ast.unparse(kw) for kw in call.keywords if kw.arg != "reverse"
                    )
                    yield call, f"sorted({base}{args})", "return-sorted-default"
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"split", "rsplit"}
            and not node.keywords
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == " "
        ):
            yield node, ast.unparse(node.func) + "()", "split-whitespace"


def candidates(
    files: dict[str, bytes], history: History, limit: int = 6, *, idioms: bool = False
) -> list[Edit]:
    """Keep the rest of the file byte-identical, including comments and formatting."""
    scores = Counter(history.values())
    options: list[Edit] = []
    seen: set[tuple[str, bytes]] = set()
    for path, data in sorted(files.items()):
        if not path.endswith(".py") or len(data) > 64000 or len(options) >= 128:
            continue
        try:
            tree = ast.parse(data.decode("utf8"))
        except (UnicodeError, SyntaxError, RecursionError):
            continue
        # A passing body must not depend on silently changing its public signature.
        protected: set[ast.AST] = set()
        for definition in ast.walk(tree):
            if isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                protected.update(ast.walk(definition.args))
                if not isinstance(definition, ast.Lambda):
                    for deco in definition.decorator_list:
                        protected.update(ast.walk(deco))
                    if definition.returns:
                        protected.update(ast.walk(definition.returns))
        lines = data.splitlines(keepends=True)
        start = 0
        offsets = []
        for line in lines:
            offsets.append(start)
            start += len(line)
        for node, value, action in _idioms(tree) if idioms else _alternatives(tree):
            if node in protected or node.lineno != node.end_lineno or node.end_col_offset is None:
                continue
            offset = offsets[node.lineno - 1]
            left, right = offset + node.col_offset, offset + node.end_col_offset
            patch = data[:left] + b"(" + value.encode() + b")" + data[right:]
            if (path, patch) in seen:
                continue
            try:
                ast.parse(patch)
            except (SyntaxError, ValueError, RecursionError):
                continue
            seen.add((path, patch))
            options.append(Edit(path, patch, action))
            if len(options) >= 128:
                break
    return sorted(options, key=lambda edit: -scores[edit.action])[:limit]


def optional_import(files: dict[str, bytes], failure: str) -> Edit | None:
    """Recover a fallback explicitly present in another branch. Never drop a required import."""
    missing = re.match(r"ImportError: cannot import name '(\w+)' from '([\w.]+)'", failure)
    circular = re.match(
        r"AttributeError: partially initialized module '(\w+)' has no attribute '(\w+)'", failure
    )
    if not missing and not circular:
        return None
    for path, data in sorted(files.items()):
        if not path.endswith(".py") or len(data) > 512000:
            continue
        try:
            text = data.decode()
            tree = ast.parse(text)
        except (SyntaxError, UnicodeError, RecursionError):
            continue
        lines = text.splitlines(keepends=True)
        for branch in ast.walk(tree):
            if not isinstance(branch, ast.Try) or len(branch.handlers) != 1:
                continue
            handler = branch.handlers[0]
            if (
                not isinstance(handler.type, ast.Name)
                or handler.type.id != "ImportError"
                or len(handler.body) != 1
            ):
                continue
            stmt = handler.body[0]
            if (
                missing
                and isinstance(stmt, ast.ImportFrom)
                and not stmt.level
                and stmt.module == missing[2]
                and len(stmt.names) == 1
                and stmt.names[0].name == missing[1]
            ):
                alias = stmt.names[0].asname or missing[1]
                for parent in ast.walk(tree):
                    if (
                        not isinstance(parent, ast.If)
                        or parent.orelse != [branch]
                        or len(parent.body) != 1
                    ):
                        continue
                    fallback = parent.body[0]
                    if not (
                        isinstance(fallback, ast.Assign)
                        and len(fallback.targets) == 1
                        and isinstance(fallback.targets[0], ast.Name)
                        and fallback.targets[0].id == alias
                        and isinstance(fallback.value, ast.Constant)
                        and fallback.value.value is None
                    ):
                        continue
                    if (
                        len(branch.body) != 1
                        or not isinstance(branch.body[0], ast.ImportFrom)
                        or len(branch.body[0].names) != 1
                    ):
                        continue
                    first = branch.body[0].names[0]
                    if first.name != missing[1] or (first.asname or first.name) != alias:
                        continue
                    return _guard(
                        path,
                        lines,
                        stmt,
                        "try:",
                        f"except ImportError:\n    {alias} = None",
                        "optional-import",
                    )
            if circular and isinstance(stmt, ast.Pass) and len(branch.body) == 2:
                imp, call = branch.body
                if (
                    not isinstance(imp, ast.Import)
                    or len(imp.names) != 1
                    or imp.names[0].name != circular[1]
                    or imp.names[0].asname
                ):
                    continue
                if not isinstance(call, ast.Expr) or not isinstance(call.value, ast.Call):
                    continue
                if ast.unparse(call.value.func) != circular[1] + "." + circular[2]:
                    continue
                return _guard(
                    path,
                    lines,
                    call,
                    f"if hasattr({circular[1]}, '{circular[2]}'):",
                    "",
                    "optional-attribute",
                )
    return None


def _guard(
    path: str, lines: list[str], node: ast.stmt, header: str, tail: str, action: str
) -> Edit | None:
    if node.lineno != node.end_lineno:
        return None
    line = lines[node.lineno - 1]
    indent = line[: len(line) - len(line.lstrip())]
    if len(indent) != node.col_offset or line[node.end_col_offset :].strip().lstrip().startswith(
        ";"
    ):
        return None
    block = [header, "    " + line.strip(), *tail.splitlines()]
    lines[node.lineno - 1] = "".join(indent + row + "\n" for row in block)
    patched = "".join(lines)
    try:
        ast.parse(patched)
    except SyntaxError:
        return None
    return Edit(path, patched.encode(), action)
