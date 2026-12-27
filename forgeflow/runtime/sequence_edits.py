"""Build and check small alternative sequence transformations from public contracts."""

from __future__ import annotations

import ast
import re
from copy import deepcopy

from forgeflow.runtime.function_repair import replace
from forgeflow.runtime.migration import Files


def _membership(expr: ast.expr) -> tuple[str, str] | None:
    """Identify the operands of part in whole or all(x in whole for x in part)."""
    if (
        isinstance(expr, ast.Compare)
        and len(expr.ops) == 1
        and isinstance(expr.ops[0], ast.In)
        and isinstance(expr.left, ast.Name)
        and isinstance(expr.comparators[0], ast.Name)
    ):
        return expr.left.id, expr.comparators[0].id
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "all"
        and not expr.keywords
        and len(expr.args) == 1
        and isinstance(expr.args[0], (ast.GeneratorExp, ast.ListComp))
        and len(expr.args[0].generators) == 1
    ):
        gen = expr.args[0].generators[0]
        if (
            not gen.ifs
            and not gen.is_async
            and isinstance(gen.target, ast.Name)
            and isinstance(gen.iter, ast.Name)
            and isinstance(expr.args[0].elt, ast.Compare)
            and (operands := _membership(expr.args[0].elt))
            and gen.target.id == operands[0] != operands[1]
        ):
            return gen.iter.id, operands[1]
    return None


def column_projection(fn: ast.FunctionDef, value: ast.expr) -> str | None:
    """Recognize an unrolled transpose, retaining the fixed-width proposal first."""
    if not isinstance(value, ast.List) or not 2 <= len(value.elts) <= 8:
        return None
    args = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)]
    if len(args) != 1 or args[0] in {"list", "map", "zip"}:
        return None
    for index, column in enumerate(value.elts):
        if not isinstance(column, ast.ListComp) or len(column.generators) != 1:
            return None
        gen = column.generators[0]
        if gen.ifs or gen.is_async or not isinstance(gen.iter, ast.Name) or gen.iter.id != args[0]:
            return None
        if isinstance(gen.target, ast.Name):
            if ast.unparse(column.elt) != f"{gen.target.id}[{index}]":
                return None
        elif isinstance(gen.target, (ast.Tuple, ast.List)):
            names = [v.id for v in gen.target.elts if isinstance(v, ast.Name)]
            if (
                len(names) != len(gen.target.elts)
                or len(names) != len(value.elts)
                or names.count(names[index]) != 1
                or ast.unparse(column.elt) != names[index]
            ):
                return None
        else:
            return None
    return f"list(map(list, zip(*{args[0]})))"


def component_guard(fn: ast.FunctionDef, value: ast.expr) -> str | None:
    """Complete a partial two-field digit check using its own input and separator."""
    if not isinstance(value, ast.BoolOp) or not isinstance(value.op, ast.And):
        return None
    doc = (ast.get_docstring(fn) or "").lower()
    if not re.search(r"\b(numeric|numbers?|digits?|decimals?|integers?)\b", doc):
        return None
    if len(fn.args.args) != 1 or any(
        isinstance(node, (ast.Lambda, ast.comprehension)) for node in ast.walk(value)
    ):
        return None
    arg = fn.args.args[0].arg
    for term in value.values:
        if not (
            isinstance(term, ast.Compare)
            and len(term.ops) == 1
            and isinstance(term.ops[0], ast.Eq)
            and isinstance(term.left, ast.Call)
            and isinstance(term.left.func, ast.Attribute)
            and term.left.func.attr == "count"
            and isinstance(term.left.func.value, ast.Name)
            and term.left.func.value.id == arg
            and len(term.left.args) == 1
            and not term.left.keywords
            and isinstance(term.left.args[0], ast.Constant)
            and isinstance(term.left.args[0].value, str)
            and len(term.left.args[0].value) == 1
            and ast.unparse(term.comparators[0]) == "1"
        ):
            continue
        split = f"{arg}.split({ast.unparse(term.left.args[0])})"
        tests = [ast.unparse(test) for test in value.values]
        if f"{split}[1].isdigit()" not in tests or any(f"{split}[0]" in s for s in tests):
            continue
        head = f"{split}[0]"
        valid = f"{head}.isdigit()"
        if not re.search(r"\b(unsigned|positive|nonnegative|without signs?)\b", doc):
            valid = f"({valid} or ({head}[:1] in ('+', '-') and {head}[1:].isdigit()))"
        if re.search(r"\b(up to|at most|precision|maximum)\b", doc) and "exact" not in doc:
            prefix = f"len({split}[1]) == "
            tests = [
                s.replace(" == ", " <= ")
                if s.startswith(prefix) and s[len(prefix) :].isdigit()
                else s
                for s in tests
            ]
        return " and ".join(f"({s})" for s in [*tests, valid])
    return None


def sequence_shape(fn: ast.FunctionDef, value: ast.expr) -> str | None:
    """Offer one alternative when the model's result shape conflicts with the docstring."""
    doc = " ".join((ast.get_docstring(fn) or "").lower().split())
    params = {a.arg for a in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]}
    if re.search(r"\b(?:avoid|except|without|non[- ]?contiguous|not a|do not)\b", doc):
        return None
    if re.search(r"\b(?:contiguous|sublist|subarray)\b", doc) and (pair := _membership(value)):
        part, whole = pair
        if (
            part != whole
            and {part, whole} <= params
            and not {"_i", "len", "range", "any", "all"} & params
        ):
            return (
                f"any({whole}[_i:_i+len({part})] == {part} "
                f"for _i in range(len({whole})-len({part})+1))"
            )
    if not isinstance(value, ast.Call) or value.keywords or len(value.args) != 1:
        return None
    inner = value.args[0]
    if (
        isinstance(value.func, ast.Attribute)
        and value.func.attr == "join"
        and isinstance(value.func.value, ast.Constant)
        and value.func.value.value == ""
        and re.search(r"\bsplit\b.*\binto (?:characters|a list|words|tokens)\b", doc)
        and isinstance(inner, (ast.GeneratorExp, ast.ListComp))
        and "list" not in params
    ):
        return (
            ast.unparse(inner) if isinstance(inner, ast.ListComp) else f"list({ast.unparse(inner)})"
        )
    if (
        isinstance(value.func, ast.Name)
        and value.func.id in {"list", "tuple"}
        and isinstance(inner, ast.Call)
        and isinstance(inner.func, ast.Name)
        and inner.func.id == "zip"
        and not {"_row", "_item", "list", "tuple", "zip"} & params
        and re.search(r"\bflat(?:tened)? (list|tuple|sequence)\b", doc)
    ):
        items = f"_item for _row in {ast.unparse(inner)} for _item in _row"
        return f"[{items}]" if value.func.id == "list" else f"tuple({items})"
    return None


def result_shape(fn: ast.FunctionDef, expr: ast.expr) -> str | None:
    """Preserve the generated operations and test one alternate result container."""
    doc = (ast.get_docstring(fn) or "").lower()
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "tuple"
        and len(expr.args) == 1
        and not expr.keywords
        and isinstance(inner := expr.args[0], (ast.GeneratorExp, ast.ListComp))
        and any(g.ifs for g in inner.generators)
        and re.search(r"\blist\b", doc)
        and not re.search(r"\b(?:into|as|return|output) (?:a )?tuple\b", doc)
    ):
        return ast.unparse(ast.ListComp(inner.elt, inner.generators))
    if not re.search(r"\bcount\b", doc) or re.search(r"\b(total|combined|together)\b", doc):
        return None
    # Several independent counts may be expected separately, not added up.
    terms: list[ast.expr] = []
    while isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add) and len(terms) < 4:
        terms.append(expr.right)
        expr = expr.left
    terms.append(expr)
    if not 2 <= len(terms) <= 4:
        return None
    for term in terms:
        if not (
            isinstance(term, ast.Call)
            and isinstance(term.func, ast.Name)
            and term.func.id == "sum"
            and len(term.args) == 1
            and not term.keywords
            and isinstance(gen := term.args[0], ast.GeneratorExp)
            and (
                isinstance(gen.elt, ast.Compare)
                or (ast.unparse(gen.elt) == "1" and any(g.ifs for g in gen.generators))
            )
        ):
            return None
    return ast.unparse(ast.Tuple(terms[::-1], ast.Load()))


def position_edits(
    files: Files, path: str, fn: ast.FunctionDef
) -> tuple[str, tuple[tuple[str, Files], ...]] | None:
    """Recover a first-match loop, keeping its predicate and both argument names."""
    args = fn.args
    names = {p.arg for p in args.args}
    if (
        len(names) != 2
        or args.posonlyargs
        or args.kwonlyargs
        or args.vararg
        or args.kwarg
        or names & {"self", "cls", "next", "enumerate", "len", "range", "_value", "_index"}
    ):
        return None
    body = fn.body[int(ast.get_docstring(fn) is not None) :]
    # Resolve only a single assignment of the form size = len(sequence).
    lengths = {f"len({name})": name for name in names}
    if body and isinstance(first := body[0], ast.Assign) and len(first.targets) == 1:
        dest, length = first.targets[0], ast.unparse(first.value)
        if not isinstance(dest, ast.Name) or dest.id in names or length not in lengths:
            return None
        lengths[dest.id] = lengths[length]
        body = body[1:]
    guard = None
    if len(body) == 1 and isinstance(body[0], ast.If):
        test = body[0]
        if len(test.orelse) != 1 or ast.unparse(test.orelse[0]) not in {
            "return None",
            "return -1",
            "return 0",
        }:
            return None
        guard, body = ast.unparse(test.test), test.body
    if len(body) != 2 or not isinstance(body[0], ast.For) or not isinstance(body[1], ast.Return):
        return None
    loop = body[0]
    if not isinstance(loop.target, ast.Name) or loop.orelse or loop.target.id in names:
        return None
    iterator = loop.iter
    if (
        isinstance(iterator, ast.Call)
        and ast.unparse(iterator.func) == "range"
        and len(iterator.args) == 1
        and not iterator.keywords
    ):
        iterator = iterator.args[0]
    seq = lengths.get(ast.unparse(iterator))
    if not seq or guard not in (None, seq):
        return None
    index = loop.target.id
    other = next(iter(names - {seq}))
    item = f"{seq}[{index}]"
    statements = loop.body
    if len(statements) == 2 and isinstance(alias := statements[0], ast.Assign):
        if (
            len(alias.targets) != 1
            or not isinstance(alias.targets[0], ast.Name)
            or alias.targets[0].id in names | {index}
            or ast.unparse(alias.value) != item
        ):
            return None
        item = alias.targets[0].id
        statements = statements[1:]
    if len(statements) != 1 or not isinstance(statements[0], ast.If):
        return None
    branch = statements[0]
    cond = branch.test
    if (
        branch.orelse
        or len(branch.body) != 1
        or ast.unparse(branch.body[0]) != f"return {index}"
        or not isinstance(cond, ast.Compare)
        or len(cond.ops) != 1
        or not isinstance(cond.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq))
        or {ast.unparse(cond.left), ast.unparse(cond.comparators[0])} != {item, other}
    ):
        return None
    miss = ast.unparse(body[1])
    if miss not in {
        "return",
        "return None",
        "return -1",
        "return 0",
        *(
            f"return {key}{suffix}"
            for key, v in lengths.items()
            if v == seq
            for suffix in ("", " + 1", " - 1")
        ),
    }:
        return None
    predicate = deepcopy(cond)
    if ast.unparse(cond.left) == item:
        predicate.left = ast.Name("_value", ast.Load())
    else:
        predicate.comparators[0] = ast.Name("_value", ast.Load())
    expr = f"(_index for _index, _value in enumerate({seq}) if {ast.unparse(predicate)})"
    choices = []
    for label, default in (("length", f"len({seq})"), ("negative", "-1")):
        proposal = deepcopy(fn)
        proposal.body = ast.parse(f"return next({expr}, {default})").body
        data = replace(files[path], deepcopy(fn), ast.unparse(proposal))
        choices.append((f"position/{label}", {**files, path: data}))
    return f"{fn.name}: {miss}. No match? A len({seq}) B -1", tuple(choices)


def pair_comparisons(fn: ast.FunctionDef) -> tuple[str, tuple[str, str]] | None:
    """Lower an explicit pair quantifier to a loop, leaving the relation to the model."""
    doc = " ".join((ast.get_docstring(fn) or "").lower().split())
    args = fn.args
    if (
        not 1 <= len(args.args) <= 2
        or args.vararg
        or args.kwarg
        or args.kwonlyargs
        or args.posonlyargs
        or args.defaults
        or any(
            a.arg.startswith("_")
            or a.arg in {"self", "cls", "zip", "range", "all", "any", "sum", "len"}
            for a in args.args
        )
        or not re.search(r"\b(?:array|list|tuple|sequence)\b", doc)
        or re.search(
            r"\b(?:key|indices|index|mutate|in.place|threshold|matrix|nested|absolute|modulo)\b",
            doc,
        )
    ):
        return None
    seq = args.args[0].arg
    if (
        len(args.args) == 1
        and re.search(r"\b(?:check|whether|boolean)\b", doc)
        and re.search(r"\b(?:sorted|ascending|descending|monotonic)\b", doc)
    ):
        ops = ("<", ">") if re.search(r"\bstrict(?:ly)?\b", doc) else ("<=", ">=")
        expression = f"all(_a {{}} _b for _a, _b in zip({seq}, {seq}[1:]))"
    elif (
        re.search(r"\bunordered pairs?\b", doc)
        and re.search(r"\b(?:equal|unequal|different|identical|same)\b", doc)
        and re.search(r"\b(?:counts?|number of|how many)\b", doc)
    ):
        length = f"len({seq})"
        if len(args.args) == 2:
            length = args.args[1].arg
            if length.lower() not in {"n", "size", "length"}:
                return None
        ops = ("!=", "==")
        expression = (
            f"sum({seq}[_i] {{}} {seq}[_j] for _i in range({length}) "
            f"for _j in range(_i + 1, {length}))"
        )
    else:
        return None
    prompt = f"{doc[:190]} Which comparison? A{ops[0]} B{ops[1]}"
    return prompt, (expression.format(ops[0]), expression.format(ops[1]))


def _field(fn: ast.FunctionDef, seq: str) -> int | None:
    """Keep the projection in comparisons or a key function, not an example's data."""
    indices: set[int] = set()
    for parent in ast.walk(fn):
        if not isinstance(parent, (ast.Compare, ast.Lambda)):
            continue
        for value in (
            [parent.body] if isinstance(parent, ast.Lambda) else [parent.left, *parent.comparators]
        ):
            if (
                isinstance(value, ast.Subscript)
                and isinstance(value.slice, ast.Constant)
                and type(value.slice.value) is int
                and 0 <= value.slice.value < 16
                and not (isinstance(value.value, ast.Name) and value.value.id == seq)
            ):
                indices.add(value.slice.value)
    return next(iter(indices)) if len(indices) == 1 else None


def _order(seq: str, key: str, cap: str, reverse: bool, manual: bool) -> str:
    if not manual:
        projection = f", key=lambda _x: _x{key}" if key else ""
        return f"return sorted({seq}{projection}, reverse={reverse}){cap}"
    # Stable insertion also works for unhashable records. No imports, helper
    # functions, mutation of input, or built-in sorting in a restricted task.
    op = ">" if reverse else "<"
    return (
        "_out = []\n"
        f"for _x in {seq}:\n"
        "    _i = len(_out)\n"
        f"    while _i and _x{key} {op} _out[_i - 1]{key}:\n"
        "        _i -= 1\n"
        "    _out.insert(_i, _x)\n"
        f"return _out{cap}"
    )


def reductions(fn: ast.FunctionDef) -> tuple[str, tuple[str, str]] | None:
    """When a nested input has one reduction, distinguish scalar and row results."""
    doc = " ".join((ast.get_docstring(fn) or "").lower().split())
    args = fn.args
    if (
        len(args.args) != 1
        or args.posonlyargs
        or args.kwonlyargs
        or args.vararg
        or args.kwarg
        or args.defaults
        or args.args[0].arg.startswith("_")
        or args.args[0].arg in {"min", "max", "sum", "self", "cls"}
        or not re.search(
            r"\b(matrix|nested (?:list|array|tuple)|(?:list|tuple) of (?:lists|tuples)|tuple list)\b",
            doc,
        )
        or re.search(
            r"\b(?:ignor\w*|except|unless|without|sort\w*|index|indices|subset|running|prefix|positive|negative|distinct|unique|column\w*)\b",
            doc,
        )
    ):
        return None
    actions = {
        "min": r"\bmin(?:imum)?\b",
        "max": r"\bmax(?:imum)?\b",
        "sum": r"\b(?:sum|total)\b",
    }
    matches = [op for op, pattern in actions.items() if re.search(pattern, doc)]
    if len(matches) != 1 or not re.search(r"\b(?:all|each|every|rows?)\b", doc):
        return None
    op, seq = matches[0], args.args[0].arg
    return f"{doc[:170]} A one {op} B {op} per row?", (
        f"{op}(_item for _row in {seq} for _item in _row)",
        f"[{op}(_row) for _row in {seq}]",
    )


def sequence_edits(
    files: Files, path: str, fn: ast.FunctionDef
) -> tuple[str, tuple[tuple[str, Files], ...]] | None:
    """Offer a bounded choice only for list-valued, side-effect-free contracts."""
    doc = " ".join((ast.get_docstring(fn) or "").split())
    args = fn.args
    if (
        not 1 <= len(args.args) <= 2
        or args.kwonlyargs
        or args.posonlyargs
        or args.vararg
        or args.kwarg
        or args.defaults
        or not re.search(r"\b(lists?|arrays?|sequences?)\b", doc, re.I)
        or re.search(r"\b(in.place|mutate|modify|print|whether|boolean|infinite)\b", doc, re.I)
        or any(
            isinstance(n, (ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom, ast.Await))
            for n in ast.walk(fn)
        )
    ):
        return None
    seq = args.args[0].arg
    if any(a.arg.startswith("_") or a.arg in {"self", "cls", "sorted", "len"} for a in args.args):
        return None
    cap = ""
    if len(args.args) == 2:
        limit = args.args[1].arg
        if not re.search(
            rf"\b(top|first|largest|greatest|smallest|lowest|highest|last)\s+{re.escape(limit)}\b",
            doc,
            re.I,
        ):
            return None
        cap = f"[:{limit}]"
    unique = re.search(r"\b(duplicates?|distinct|unique|repeated occurrences)\b", doc, re.I)
    order = re.search(
        r"\b(sort(?:ed|ing|s)?|ascending|descending|largest|smallest|highest|lowest)\b", doc, re.I
    )
    if bool(unique) == bool(order):
        return None
    bodies: tuple[str, ...]
    if unique:
        action = "multiplicity"
        names = ("retain first", "retain singletons")
        bodies = (
            f"_out = []\nfor _x in {seq}:\n    if _x not in _out:\n        _out.append(_x)\nreturn _out{cap}",
            f"return [_x for _x in {seq} if {seq}.count(_x) == 1]{cap}",
        )
    else:
        if not re.search(r"\b(return\w*|order|sort\w*)\b", doc, re.I):
            return None
        field = _field(fn, seq)
        key = f"[{field}]" if field is not None else ""
        manual = bool(
            re.search(
                r"\b(without|forbid\w*|not|avoid|cannot|no|never|don't)\b[^.]{0,60}\bsort",
                doc,
                re.I,
            )
        )
        if (
            not manual
            and not key
            and not cap
            and seq not in {"map", "int", "float"}
            and re.search(r"\bstrings?\b", doc, re.I)
            and re.search(r"\b(?:numeric\w*|numbers?|integers?|decimals?|floats?)\b", doc, re.I)
            and not re.search(r"\b(?:by length|lexicograph\w*|leading zero\w*|mixed)\b", doc, re.I)
        ):
            action = "numeric"
            names = ("keep strings", "return numbers")
            cast = "float" if re.search(r"\b(?:decimals?|floats?)\b", doc, re.I) else "int"
            reverse = bool(re.search(r"\b(?:descending|decreasing|reverse)\b", doc, re.I))
            bodies = (
                f"return sorted({seq}, key={cast}, reverse={reverse})",
                f"return sorted(map({cast}, {seq}), reverse={reverse})",
            )
        else:
            action = "order"
            names = ("descending", "ascending")
            bodies = tuple(_order(seq, key, cap, reverse, manual) for reverse in (True, False))
    choices = []
    for name, body in zip(names, bodies, strict=True):
        proposal = deepcopy(fn)
        proposal.body = ast.parse(body).body
        data = replace(files[path], deepcopy(fn), ast.unparse(proposal))
        choices.append((f"sequence/{action}/{name.replace(' ', '-')}", {**files, path: data}))
    spec = re.split(r"\b(?:for example|an example|e\.g\.)\b", doc, flags=re.I)[0]
    prompt = f"{spec[-160:]}\nA {names[0]} B {names[1]}? 只答字母"
    return prompt, tuple(choices)
