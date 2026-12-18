"""Infer local Python operator corrections from trusted before/after repairs."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterable, Iterator
from typing import NamedTuple

# Fixed, human-readable confusion pairs are also the no-history fallback.
PAIRS = (
    ("Add", "Sub"),
    ("Mult", "Div"),
    ("Mod", "FloorDiv"),
    ("Eq", "NotEq"),
    ("Lt", "LtE"),
    ("Gt", "GtE"),
    ("And", "Or"),
)
INVERSE = {k: v for a, b in PAIRS for k, v in ((a, b), (b, a))}
GROUPS = (
    ("Add", "Sub", "Mult", "Div", "Mod", "FloorDiv"),
    ("Eq", "NotEq", "Lt", "LtE", "Gt", "GtE"),
    ("And", "Or"),
)
Policy = dict[str, dict[str, int]]


class Site(NamedTuple):
    parent: ast.BinOp | ast.Compare | ast.BoolOp | ast.AugAssign
    slot: int
    op: str
    context: str

    def set_op(self, key: str) -> None:
        if not any(self.op in group and key in group for group in GROUPS):
            raise ValueError("operator outside allowed family")
        value = getattr(ast, key)()
        if isinstance(self.parent, ast.Compare):
            self.parent.ops[self.slot] = value
        else:
            self.parent.op = value


def sites(tree: ast.AST) -> Iterator[Site]:
    for node in ast.walk(tree):
        operators: list[ast.AST]
        if isinstance(node, ast.Compare):
            operators = list(node.ops)
        elif isinstance(node, (ast.BinOp, ast.BoolOp, ast.AugAssign)):
            operators = [node.op]
        else:
            continue
        context = ":".join(
            [type(node).__name__]
            + [type(c).__name__ for c in ast.iter_child_nodes(node) if isinstance(c, ast.expr)]
        )
        for i, op in enumerate(operators):
            name = type(op).__name__
            if name in INVERSE:
                yield Site(node, i, name, context)


def induce(pairs: Iterable[tuple[str, str, str]]) -> Policy:
    """Require a single structural delta. Retain counts, never source text or names."""
    observations: Counter[str] = Counter()
    edits: Counter[str] = Counter()
    seen = set()
    for uid, before, after in pairs:
        if not uid or uid in seen:
            raise ValueError("duplicate source")
        seen.add(uid)
        a, b = ast.parse(before), ast.parse(after)
        changed = []
        for old, new in zip(sites(a), sites(b), strict=True):
            observations[old.op] += 1
            observations[old.op + ":" + old.context] += 1
            if old.op != new.op:
                changed.append((old, new))
        ((src, dst),) = changed
        src.set_op(dst.op)
        if ast.dump(a) != ast.dump(b):
            raise ValueError("not a single operator correction")
        edits[src.op + ">" + dst.op] += 1
        edits[src.op + ":" + src.context + ">" + dst.op] += 1
    return {"observations": dict(observations), "edits": dict(edits)}


def suggest(source: str, policy: Policy) -> str | None:
    """Rank all legal single edits, backing off from local context to global evidence."""
    tree = ast.parse(source)
    opportunities, edits = policy["observations"], policy["edits"]
    best = None
    for pos, site in enumerate(sites(tree)):
        name = site.op
        ctx = name + ":" + site.context
        group = next(g for g in GROUPS if name in g)
        for target in group:
            if target == name:
                continue
            fallback = target == INVERSE[name]
            rate = (edits.get(name + ">" + target, 0) + 0.25 + 0.25 * fallback) / (
                opportunities.get(name, 0) + 3
            )
            score = (edits.get(ctx + ">" + target, 0) + 4 * rate) / (opportunities.get(ctx, 0) + 4)
            rank = (score, fallback, -pos, target)
            if best is None or rank > best[0]:
                best = (rank, site, target)
    if best is None:
        return None
    best[1].set_op(best[2])
    return ast.unparse(tree)
