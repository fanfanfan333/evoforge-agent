"""Verified recovery after an incomplete migration or a reproducible logic failure."""

from __future__ import annotations

import ast
import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from forgeflow.experience.edit_search import Edit, History, candidates, optional_import
from forgeflow.experience.operator_learning import INVERSE
from forgeflow.runtime.function_repair import Suggest, local_hypothesis, propose, replace, targets
from forgeflow.runtime.migration import Check, Files, Probe, Propose, Result, fingerprint, solve
from forgeflow.skills.import_migration import Library

ParallelEdits = Callable[
    [Files, dict[str, str], tuple[str, ...]], dict[str, tuple[Files | None, int]]
]


def _offset_edits(repeated: Files, history: History) -> list[Edit]:
    """When two drafts agree on a failed formula, try its other literal as the offset."""
    found = targets(repeated)
    if len(found) != 1:
        return []
    path, fn = found[0]
    body = fn.body[int(ast.get_docstring(fn) is not None) :]
    if (
        len(repeated[path]) > 4096
        or len(body) != 1
        or not isinstance(body[0], ast.Return)
        or not isinstance(expr := body[0].value, ast.BinOp)
        or not isinstance(expr.op, (ast.Add, ast.Sub))
        or not isinstance(expr.right, ast.Constant)
        or type(expr.right.value) is not int
        or not isinstance(expr.left, ast.BinOp)
    ):
        return []
    literals = {
        node.value
        for node in ast.walk(expr.left)
        if isinstance(node, ast.Constant) and type(node.value) is int and node.value > 0
    }
    literals.discard(expr.right.value)
    if len(literals) != 1:
        return []
    expr.right.value = literals.pop()
    result = []
    for op in (ast.Sub(), ast.Add()):
        expr.op = op
        data = replace(repeated[path], deepcopy(fn), ast.unparse(fn))
        result.append(Edit(path, data, "offset/" + type(op).__name__))
    return sorted(result, key=lambda e: -list(history.values()).count(e.action))


def _nearby(partial: Files, history: History) -> list[Edit]:
    """Apply learned operator corrections to just one model-proposed body."""
    found = targets(partial)
    if len(found) != 1:
        return []
    path, fn = found[0]
    if len(partial[path]) > 4096:
        return []
    edits = []
    for edit in candidates({path: ast.unparse(fn).encode()}, history, limit=12):
        before, _, after = edit.action.partition(">")
        if INVERSE.get(before) != after:
            continue
        try:
            data = replace(partial[path], deepcopy(fn), edit.data.decode())
        except (SyntaxError, ValueError, RecursionError):
            continue
        edits.append(Edit(path, data, edit.action))
        if len(edits) == 2:
            break
    return edits


def recover(
    files: Files,
    check: Check,
    model: Propose,
    before: str,
    probe: Probe,
    *,
    suggest: Suggest | None = None,
    order: tuple[str, ...] = ("minimal", "rewrite"),
    prefetch: Callable[[list[Files]], None] | None = None,
    select_edits: Callable[[], list[tuple[str, Files]]] | None = None,
    parallel_edits: ParallelEdits | None = None,
    can_refine: Callable[[], bool] | None = None,
) -> tuple[Result, str]:
    library = Library.from_json(before)
    history: History = json.loads(before).get("edits", {})
    if not isinstance(history, dict):
        raise ValueError("invalid edit history")
    initial = fingerprint(files)
    errors = check(files)
    if not errors or any(not isinstance(v, str) for v in errors.values()):
        raise ValueError("incomplete verification")
    original = errors.copy()
    attempted = {initial}
    trace: list[dict[str, Any]] = []
    steps: list[str] = []
    trials: dict[str, bool] = {}
    calls = tokens = probes = 0
    current = files
    outcome = "unsupported" if any(errors.values()) else "already_passed"
    partial: Files | None = None
    repeated: Files | None = None
    fewest = sum(bool(v) for v in original.values())

    def evaluate(tree: Files, *, generated: bool = False) -> dict[str, str]:
        nonlocal partial, fewest
        result = check(tree)
        if (
            not original
            or set(result) != set(original)
            or any(not isinstance(v, str) for v in result.values())
        ):
            raise ValueError("incomplete verification")
        attempted.add(fingerprint(tree))
        if generated and can_refine and not regression(result):
            failures = [v for v in result.values() if v]
            if 0 < len(failures) < fewest and all(
                v.split(":", 1)[0] == "AssertionError" for v in failures
            ):
                partial, fewest = tree, len(failures)
        return result

    def regression(result: dict[str, str]) -> bool:
        return any(not original[k] and result[k] for k in original)

    for _ in range(3):
        if not any(errors.values()):
            break
        # A failed second import can mask a useful first edit. Only continue from
        # intermediate trees which kept every original passing check green.
        trial = current
        observed = errors

        def cached(
            tree: Files, base: Files = current, prior: dict[str, str] = errors
        ) -> dict[str, str]:
            nonlocal trial, observed
            if tree == base:
                return prior
            r = evaluate(tree)
            if not regression(r) and r != prior:
                trial, observed = tree, r
            return r

        part = solve(current, cached, model, library, learn=True, probe=probe)
        report = part.report
        trace.extend(report["attempts"])
        calls += report["calls"]
        tokens += report["tokens"]
        probes += report["probes"]
        outcome = report["outcome"]
        if outcome == "verified":
            current = part.files
            break
        current, errors = trial, observed
        guard = next((edit for e in errors.values() if (edit := optional_import(current, e))), None)
        if guard:
            edits = [guard]
        elif (
            suggest
            and not trials
            and any(
                e and not e.startswith(("ImportError", "ModuleNotFoundError", "SyntaxError"))
                for e in errors.values()
            )
        ):
            lookup = local_hypothesis(current)
            if select_edits and not lookup and current == files:
                for action, tree in select_edits():
                    if fingerprint(tree) in attempted:
                        continue
                    checked = evaluate(tree, generated=True)
                    valid = not any(checked.values())
                    trials[action] = valid
                    trace.append(
                        dict(
                            origin="function",
                            action=action,
                            candidate=fingerprint(tree),
                            outcome="verified"
                            if valid
                            else "regression"
                            if regression(checked)
                            else "failed",
                            result={k: "failed" if v else "passed" for k, v in checked.items()},
                        )
                    )
                    if valid:
                        current, outcome = tree, "verified"
                        break
                if outcome == "verified":
                    break
            changed_tree: Files | None
            fallback = None
            # Only start independent rewrites after the smaller edits have failed.
            # Both see the original failure, never the other branch's response.
            pending = (
                parallel_edits(current, errors, order)
                if parallel_edits and not lookup and current == files
                else {}
            )
            previous_draft: Files | None = None
            for strategy in (lookup[0], *order) if lookup else order:
                local = lookup is not None and strategy == lookup[0]
                if local and lookup:
                    changed_tree = lookup[1]
                else:
                    if prefetch and calls and fallback is None:
                        fallback = candidates(current, history, limit=2, idioms=True) + candidates(
                            current, history
                        )
                        trees = [{**current, e.path: e.data} for e in fallback]
                        prefetch([tree for tree in trees if fingerprint(tree) not in attempted])
                    if strategy in pending:
                        changed_tree, cost = pending.pop(strategy)
                    else:
                        changed_tree, cost = propose(current, errors, strategy, suggest)
                        if not cost:
                            break
                    calls += 1
                    tokens += cost
                trials[strategy] = False
                if not local and changed_tree and changed_tree != current:
                    if previous_draft == changed_tree:
                        repeated = changed_tree
                    previous_draft = changed_tree
                if not changed_tree or fingerprint(changed_tree) in attempted:
                    trace.append(dict(origin="function", action=strategy, outcome="rejected"))
                    continue
                checked = evaluate(changed_tree, generated=not local)
                outcome = (
                    "regression"
                    if regression(checked)
                    else ("failed" if any(checked.values()) else "verified")
                )
                trace.append(
                    dict(
                        origin="search" if local else "function",
                        action=strategy,
                        candidate=fingerprint(changed_tree),
                        outcome=outcome,
                        result={k: "failed" if v else "passed" for k, v in checked.items()},
                    )
                )
                if outcome == "verified":
                    trials[strategy] = True
                    current = changed_tree
                    break
            # A verified earlier edit can make the other proposal unnecessary.
            # Bill its actual inference without treating it as a tested edit.
            calls += len(pending)
            tokens += sum(cost for _, cost in pending.values())
            if outcome == "verified":
                break
            edits = fallback if fallback is not None else candidates(current, history)
        elif any(
            e.startswith(
                ("AssertionError", "TypeError", "ValueError", "IndexError", "ZeroDivisionError")
            )
            for e in errors.values()
        ):
            edits = candidates(current, history)
        else:
            break
        original_count = len(edits)
        if partial and not guard and can_refine and can_refine():
            extra = _offset_edits(repeated, history) if repeated else []
            edits = [*edits, *(extra or _nearby(partial, history))]
        for index, edit in enumerate(edits):
            if index >= original_count and (not can_refine or not can_refine()):
                break
            changed = {**current, edit.path: edit.data}
            if fingerprint(changed) in attempted:
                continue
            checked = evaluate(changed)
            outcome = (
                "regression"
                if regression(checked)
                else ("failed" if any(checked.values()) else "verified")
            )
            trace.append(
                dict(
                    origin="learned-edit" if edit.action in history.values() else "search",
                    action=edit.action,
                    candidate=fingerprint(changed),
                    outcome=outcome,
                    result={k: "failed" if error else "passed" for k, error in checked.items()},
                )
            )
            if outcome == "verified" or (guard and outcome == "failed" and checked != errors):
                current, errors = changed, checked
                steps.append(edit.action)
                break
        else:
            break
    if outcome != "verified":
        current = files
    elif steps:
        history.pop(initial, None)
        history[initial] = steps[-1]
        history = dict(list(history.items())[-256:])
    # Also preserve retirements made by the import engine on failed runs.
    state = json.loads(library.to_json())
    if history:
        state["edits"] = history
    updated = before if state == json.loads(before) else json.dumps(state, indent=2)
    return Result(
        current,
        dict(
            source=initial,
            original={k: "failed" if v else "passed" for k, v in original.items()},
            calls=calls,
            tokens=tokens,
            probes=probes,
            outcome=outcome,
            attempts=trace,
            candidate=fingerprint(current),
            learned_edits=len(history),
            strategies=trials,
        ),
    ), updated
