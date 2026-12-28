"""Rank small expression deltas with the local model before generating a whole function."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any

from forgeflow.runtime.function_repair import replace, targets
from forgeflow.runtime.migration import Files


@dataclass(frozen=True)
class EditPlan:
    prompt: str
    choices: tuple[tuple[str, Files], ...]


def _single_result(fn: ast.FunctionDef) -> bool:
    """An explicit public contract and exactly one result or empty statement."""
    if not ast.get_docstring(fn) or len(fn.body) != 2:
        return False
    tail = fn.body[-1]
    return (
        isinstance(tail, ast.Pass)
        or (
            isinstance(tail, ast.Return)
            and not any(
                isinstance(n, (ast.Call, ast.Yield, ast.YieldFrom, ast.NamedExpr))
                for n in ast.walk(tail)
            )
        )
        or (
            isinstance(tail, ast.Expr)
            and isinstance(tail.value, ast.Constant)
            and tail.value.value is Ellipsis
        )
        or (
            isinstance(tail, ast.Raise)
            and isinstance(tail.exc, ast.Name)
            and tail.exc.id == "NotImplementedError"
        )
    )


def _expression(files: Files, answer: str) -> Files | None:
    """Transplant one expression through the normal function-body safety checks."""
    try:
        ((path, fn),) = targets(files)
        if not _single_result(fn) or not answer.strip() or "\n" in answer.strip():
            return None
        value = ast.parse(answer.strip().removeprefix("return ").strip(), mode="eval").body
        if any(
            isinstance(node, (ast.Yield, ast.YieldFrom, ast.Await, ast.NamedExpr))
            for node in ast.walk(value)
        ):
            return None
        code = ast.unparse(fn).rsplit("\n", 1)[0] + "\n    return " + ast.unparse(value)
        return {**files, path: replace(files[path], fn, code)}
    except (ValueError, SyntaxError, RecursionError):
        return None


def select(
    options: EditPlan, files: Files, inference: list[dict[str, Any]]
) -> tuple[list[tuple[str, Files]], int]:
    from forgeflow.runtime.local_inference import complete
    from forgeflow.runtime.plan_choice import choose

    if not options.choices:
        from forgeflow.runtime.sequence_edits import (
            column_projection,
            component_guard,
            result_shape,
            sequence_shape,
        )

        answer, cost = complete(options.prompt, inference, expression=True)
        tree = _expression(files, answer)
        if tree is None:
            return [], cost
        proposals = [("expression", tree)]
        ((_, fn),) = targets(tree)
        result = fn.body[-1]
        if isinstance(result, ast.Return) and result.value is not None:
            alternative = sequence_shape(fn, result.value)
            if alternative and (other := _expression(files, alternative)) and other != tree:
                proposals.insert(0, ("expression/shape", other))
            else:
                fallback = (
                    column_projection(fn, result.value)
                    or component_guard(fn, result.value)
                    or result_shape(fn, result.value)
                )
                if fallback and (other := _expression(files, fallback)) and other != tree:
                    proposals.append(("expression/alternative", other))
        return proposals, cost
    index, cost = choose(options.prompt, len(options.choices), inference)
    if index is None:
        return [], cost
    ranked = list(options.choices)
    ranked.insert(0, ranked.pop(index))
    return ranked, cost


def _changes(fn: ast.FunctionDef) -> tuple[ast.stmt | ast.expr, str, str, str] | None:
    # Never modify annotations, defaults, decorators or a nested scope.
    nodes = list(ast.walk(ast.Module(body=fn.body, type_ignores=[])))
    if any(
        isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
        for n in nodes
    ):
        return None
    # Equality of sequences may refer to elements or to multiplicities.
    # Compare only two declared sequence parameters, never arbitrary calls.
    seq = {
        p.arg
        for p in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
        if p.annotation
        and ast.unparse(p.annotation).split("[")[0]
        in {"str", "tuple", "list", "List", "Tuple", "Sequence", "bytes"}
    }
    if len(fn.body) == 2 and ast.get_docstring(fn) and isinstance(fn.body[-1], ast.Return):
        expr = fn.body[-1].value
        if (
            isinstance(expr, ast.Compare)
            and len(expr.ops) == 1
            and isinstance(expr.ops[0], (ast.Eq, ast.NotEq))
            and isinstance(expr.left, ast.Name)
            and isinstance(expr.comparators[0], ast.Name)
        ):
            a, b = expr.left.id, expr.comparators[0].id
            if a != b and {a, b} <= seq:
                op = "==" if isinstance(expr.ops[0], ast.Eq) else "!="
                return expr, "elements", f"set({a}) {op} set({b})", f"sorted({a}) {op} sorted({b})"
    # A conditional assignment followed by an unconditional offset often
    # corrupts the saved position on the next iteration.
    for loop in nodes:
        if not isinstance(loop, (ast.For, ast.While)):
            continue
        assigned = {
            n.id
            for branch in loop.body
            if isinstance(branch, ast.If)
            for n in ast.walk(branch)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        }
        for item in loop.body[1:]:
            if (
                isinstance(item, ast.AugAssign)
                and isinstance(item.target, ast.Name)
                and item.target.id in assigned
                and isinstance(item.op, (ast.Add, ast.Sub))
                and isinstance(item.value, ast.Constant)
                and type(item.value.value) is int
                and not any(
                    isinstance(n, ast.Name) and n.id == item.target.id
                    for n in ast.walk(loop.test if isinstance(loop, ast.While) else loop.iter)
                )
            ):
                sign = "-" if isinstance(item.op, ast.Add) else "+"
                return item, "offset", "", f"{item.target.id} {sign}= {item.value.value}"
    for test in nodes:
        if not isinstance(test, ast.BoolOp) or not isinstance(test.op, ast.And):
            continue
        terms = [
            n
            for n in test.values
            if isinstance(n, ast.Compare)
            and len(n.ops) == 1
            and isinstance(n.left, ast.Name)
            and isinstance(n.comparators[0], ast.Constant)
        ]
        for lower in terms:
            for upper in terms:
                if not (
                    isinstance(lower.ops[0], ast.GtE)
                    and isinstance(upper.ops[0], ast.LtE)
                    and ast.dump(lower.left) == ast.dump(upper.left)
                    and ast.dump(lower.comparators[0]) == ast.dump(upper.comparators[0])
                ):
                    continue

                def without(skip: ast.expr, terms: list[ast.expr] = test.values) -> str:
                    return " and ".join(f"({ast.unparse(v)})" for v in terms if v is not skip)

                return test, "bounds", without(upper), without(lower)
    for node in nodes:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "range"
            and len(node.args) in (1, 2)
        ):
            end = node.args[-1]
            if isinstance(end, ast.Name):
                return end, "endpoint", f"{end.id} + 1", f"{end.id} - 1"
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.right, ast.Constant)
            and type(node.right.value) is int
        ):
            k = node.right.value
            if isinstance(node.op, ast.Pow) and 2 <= k <= 8:
                return node.right, "degree", str(k - 1), str(k + 1)
            if (
                isinstance(node.op, ast.Mult)
                and 2 <= k <= 4
                and not isinstance(node.left, (ast.List, ast.Tuple, ast.Constant))
            ):
                base = ast.unparse(node.left)
                return node, "product", f"({base}) ** {k}", f"({base}) * {k - 1}"
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and isinstance(node.left, ast.BinOp)
            and isinstance(node.left.op, ast.Mod)
            and isinstance(node.ops[0], (ast.Eq, ast.NotEq))
        ):
            cmp = "!=" if isinstance(node.ops[0], ast.Eq) else "=="
            if (
                not isinstance(node.left.right, ast.Constant)
                or type(node.left.right.value) is not int
            ):
                continue
            value = node.left.right.value
            if not 2 <= value <= 32:
                continue
            other = ast.unparse(node.comparators[0])
            original = "==" if cmp == "!=" else "!="
            return (
                node,
                "remainder",
                f"{ast.unparse(node.left)} {cmp} {other}",
                f"{ast.unparse(node.left.left)} % {value + 1} {original} {other}",
            )
    return None


def plan(files: Files) -> EditPlan | None:
    from forgeflow.runtime.sequence_edits import (
        collection_pair,
        pair_comparisons,
        position_edits,
        reductions,
        sequence_edits,
    )

    found = targets(files)
    if len(found) != 1:
        return None
    path, fn = found[0]
    if len(files[path]) > 4096:
        return None
    if positions := position_edits(files, path, fn):
        return EditPlan(*positions)
    changes = _changes(fn)
    # A range endpoint is only a guess. Prefer an explicit output contract.
    if (not changes or changes[1] == "endpoint") and (sequence := sequence_edits(files, path, fn)):
        return EditPlan(*sequence)
    if not changes and _single_result(fn):
        pair = collection_pair(fn)
        label = "collection"
        if not pair:
            pair, label = pair_comparisons(fn), "pairs"
        if not pair:
            pair, label = reductions(fn), "reduction"
        if pair:
            question, (first, second) = pair
            a, b = _expression(files, first), _expression(files, second)
            if a and b:
                return EditPlan(question, ((f"{label}/0", a), (f"{label}/1", b)))
        prompt = (
            "Complete this Python function using builtins. Output ONLY one Python expression "
            "after return, on a single line. No markdown, statements or imports.\n"
            + ast.unparse(fn).rsplit("\n", 1)[0]
            + "\n    return "
        )
        return EditPlan(prompt, ()) if len(prompt) <= 1400 else None
    if not changes:
        return None
    node, action, one, two = changes
    if node.lineno != node.end_lineno or node.end_col_offset is None:
        return None
    lines = files[path].splitlines(keepends=True)
    line = lines[node.lineno - 1]
    delta = line[node.col_offset : node.end_col_offset].decode()
    choices = []
    for index, value in enumerate((one, two)):
        if not value and (line[: node.col_offset].strip() or line[node.end_col_offset :].strip()):
            return None
        replacement = f"({value})" if isinstance(node, ast.expr) else value
        modified = (
            line[: node.col_offset] + replacement.encode() + line[node.end_col_offset :]
            if value
            else b""
        )
        source = b"".join([*lines[: node.lineno - 1], modified, *lines[node.lineno :]])
        try:
            ast.parse(source)
        except (ValueError, SyntaxError, RecursionError):
            return None
        choices.append((f"delta/{action}/{index}", {**files, path: source}))
    if one == two or delta in (one, two):
        return None
    # The expression already identifies the operands. Do not repeat a whole
    # conditional twice when it is enough to describe the operator edits.
    labels = {
        "bounds": ("去上界", "去下界"),
        "remainder": ("反转判断", "模数加一"),
        "degree": ("指数减一", "指数加一"),
        "offset": ("删除偏移", "反向偏移"),
        "endpoint": ("终点加一", "终点减一"),
        "elements": ("比较元素集合", "比较各元素个数"),
    }
    left, right = labels.get(action, (one, two))
    location = "range终点" + delta if action == "endpoint" else delta
    if action == "degree":
        location = "指数" + delta
    prompt = f"修正{fn.name}的{location}：A{left} B{right}。只答字母"
    return EditPlan(prompt, tuple(choices)) if len(prompt) <= 230 else None
