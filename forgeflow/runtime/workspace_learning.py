"""Workspace executors share the study readers and the verified import migration loop."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple

from forgeflow.config import get_settings
from forgeflow.experience.notebook_io import open_notebook
from forgeflow.experience.reader_cache import indexed_reader
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.gate import check_code_permission

_workers: ThreadPoolExecutor | None = None


@contextmanager
def serve_candidates(concurrency: int) -> Iterator[None]:
    """Keep a bounded pool for overlapping ranking and one-shot container checks."""
    global _workers
    if _workers is not None:
        raise RuntimeError("candidate pool already running")
    size = min(32, max(2, 2 * concurrency))
    with ThreadPoolExecutor(max_workers=size, thread_name_prefix="check-candidate") as pool:
        ready = threading.Barrier(size, timeout=10)
        list(pool.map(lambda _: ready.wait(), range(size)))
        _workers = pool
        try:
            yield
        finally:
            _workers = None


@contextmanager
def _candidates(size: int) -> Iterator[ThreadPoolExecutor]:
    if _workers is not None:
        yield _workers
    else:
        with ThreadPoolExecutor(max_workers=size, thread_name_prefix="check-candidate") as pool:
            yield pool


def notebook(tenant: str, owner: str) -> Notebook:
    return open_notebook(get_settings().resource_store_path() / "workspace-learning", tenant, owner)


def projects(role: str, name: str | None = None) -> dict[str, Path]:
    # This directory is provisioned by the operator, outside of any writable workspace.
    configured = os.getenv("FF_WORKSPACE_MIGRATIONS")
    if not configured or not check_code_permission(role, "code.execute"):
        return {}
    root = Path(configured).resolve()
    if not root.is_dir():
        return {}
    result = {}
    for p in sorted(root.iterdir()):
        if name is not None and p.name != name:
            continue
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]{0,79}", p.name):
            continue
        resolved = p.resolve()
        checks = p / "checks.json"
        if (
            resolved.parent == root
            and (p / "src").is_dir()
            and checks.is_file()
            and checks.resolve().parent == resolved
        ):
            result[p.name] = p
    return result


Snapshot = tuple[dict[str, bytes], dict[str, bytes], dict[str, str], str]


def load_project(path: Path) -> Snapshot:
    from forgeflow.evaluation.workspace_checks import workspace_image

    resolved = path.resolve()

    def sources(folder: Path) -> dict[str, bytes]:
        return {
            p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*.py")
            if not p.is_symlink() and p.resolve().is_relative_to(resolved)
        }

    files = sources(path / "src")
    deps = sources(path / "deps")
    checks = json.loads((path / "checks.json").read_bytes())
    image = workspace_image()
    return files, deps, checks, image


def _open_project(role: str, name: str) -> tuple[Path, Snapshot]:
    path = projects(role, name).get(name)
    if not path:
        raise ValueError("项目不可用")
    return path, load_project(path)


class Preparation(NamedTuple):
    scope: tuple[str, str, str, str | None]
    book: Future[Notebook]


def prepare(task: Any, ctx: Any) -> Preparation | None:
    """Open only the signed-in user's notebook. Do not read history or project files."""
    pool = _workers
    if pool is None:
        return None
    name = task.intent if task.context["_workspace_practice"] == "migration" else None
    return Preparation(
        (ctx.tenant_id, ctx.user_id, ctx.role, name),
        pool.submit(notebook, ctx.tenant_id, ctx.user_id),
    )


def version(snapshot: Snapshot) -> str:
    from forgeflow.runtime.migration import fingerprint
    from scripts.migration_agent import MODEL

    files, deps, checks, image = snapshot
    return json.dumps(
        [
            fingerprint(files),
            fingerprint(deps),
            checks,
            image,
            MODEL,
            os.getenv("FF_WORKSPACE_FUNCTION_REPAIR"),
            os.getenv("FF_WORKSPACE_PIPELINE"),
        ]
    )


def migrate(
    path: Path, before: str, run_id: str, book: Notebook, snapshot: Snapshot
) -> tuple[str, dict[str, Any], str]:
    from forgeflow.evaluation.migration_checks import probe_symbols
    from forgeflow.evaluation.workspace_checks import can_overlap, check_sources
    from forgeflow.experience.strategy import rank, record
    from forgeflow.runtime.dispatcher import is_run_cancelled
    from forgeflow.runtime.edit_plan import plan, select
    from forgeflow.runtime.execution_budget import current_budget
    from forgeflow.runtime.function_repair import local_hypothesis, local_model
    from forgeflow.runtime.migration import Files, fingerprint
    from forgeflow.runtime.verified_repairs import recover
    from scripts.migration_agent import MODEL, patch, propose

    def consume(kind: str) -> None:
        if is_run_cancelled(run_id):
            raise asyncio.CancelledError
        if budget := current_budget.get():
            budget.consume(kind)

    def ask(issue: Any, names: list[str]) -> tuple[Any, int]:
        consume("model")
        if parallel:
            from forgeflow.runtime.local_inference import migrate_import

            return migrate_import(issue, names, inference)
        return propose(issue, names)

    pending: Future[dict[str, str]] | None = None
    selection: Future[tuple[list[tuple[str, Files]], int]] | None = None
    predicted: dict[str, bytes] | None = None

    checks_ms: list[float] = []
    ahead: dict[str, Future[dict[str, str]]] = {}
    started_ahead = 0

    def prefetch(trees: list[dict[str, bytes]]) -> None:
        nonlocal started_ahead
        for tree in trees:
            # Leave room for the model proposal. Each actual check uses a
            # separate worker and consumes budget on the owning thread.
            if started_ahead >= 2 or not can_overlap(image):
                break
            budget = current_budget.get()
            if (
                budget
                and budget.tool_calls + budget.reserved_tool_calls + len(trees) + 1
                > budget.tool_limit
            ):
                break
            key = fingerprint(tree)
            if key not in ahead:
                consume("tool")
                ahead[key] = executor.submit(check_sources, {**deps, **tree}, checks, image)
                started_ahead += 1

    def check(tree: dict[str, bytes]) -> dict[str, str]:
        started = time.perf_counter()
        try:
            return run_check(tree)
        finally:
            checks_ms.append(round((time.perf_counter() - started) * 1000, 3))

    def run_check(tree: dict[str, bytes]) -> dict[str, str]:
        nonlocal pending, predicted, selection
        if ahead and (ready := ahead.pop(fingerprint(tree), None)) is not None:
            if is_run_cancelled(run_id):
                raise asyncio.CancelledError
            return ready.result()
        if pending is not None and tree == predicted:
            if is_run_cancelled(run_id):
                raise asyncio.CancelledError
            future, pending = pending, None
            return future.result()
        if tree is files and options:
            if is_run_cancelled(run_id):
                raise asyncio.CancelledError
            overlap = bool(options.choices) and can_overlap(image)
            if budget := current_budget.get():
                if overlap:
                    budget.consume_group("model", "tool", "tool")
                else:
                    budget.consume_group("model", "tool")
            # The selector sees source alone. Only the original and the actual
            # candidate's own test verdicts can authorize a verified repair.
            selection = executor.submit(select, options, files, decision_trace)
            if overlap:
                predicted = options.choices[0][1]
                pending = executor.submit(check_sources, {**deps, **predicted}, checks, image)
            return check_sources({**deps, **tree}, checks, image)
        consume("tool")
        # A syntax-only edit can be tested alongside the original. Both executions
        # are billed here. Only recover() can accept the edit after checking both.
        if tree is files and enabled and can_overlap(image):
            budget = current_budget.get()
            spare = not budget or budget.tool_calls + budget.reserved_tool_calls < budget.tool_limit
            hypothesis = local_hypothesis(files)
            if spare and hypothesis:
                consume("tool")
                predicted = hypothesis[1]
                pending = executor.submit(check_sources, {**deps, **predicted}, checks, image)
        return check_sources({**deps, **tree}, checks, image)

    def probe(module: str, target: str, names: list[str]) -> tuple[str, ...]:
        consume("tool")
        return probe_symbols(module, target, names, image=image)

    files, deps, checks, image = snapshot
    parallel = os.environ.get("FF_LOCAL_BATCHING") == "1"
    inference: list[dict[str, Any]] = []

    def suggest(prompt: str) -> tuple[str, int]:
        consume("model")
        if parallel:
            from forgeflow.runtime.local_inference import complete

            return complete(prompt, inference)
        try:
            return local_model(prompt, num_ctx=get_settings().ollama_num_ctx)
        except (OSError, KeyError, ValueError):
            return "", 0

    enabled = os.getenv("FF_WORKSPACE_FUNCTION_REPAIR") == "1"

    options = None
    budget = current_budget.get()
    if (
        parallel
        and enabled
        and os.getenv("FF_WORKSPACE_PLAN") == "1"
        and not local_hypothesis(files)
        and (
            not budget
            or (
                budget.model_limit - budget.model_calls - budget.reserved_model_calls >= 3
                and budget.tool_limit - budget.tool_calls - budget.reserved_tool_calls >= 5
            )
        )
    ):
        options = plan(files)

    def select_edits() -> list[tuple[str, Files]]:
        return selection.result()[0] if selection else []

    def parallel_edits(
        tree: Files, errors: dict[str, str], strategies: tuple[str, ...]
    ) -> dict[str, tuple[Files | None, int]]:
        from forgeflow.models.provider import OpenAICompatibleError
        from forgeflow.runtime.function_repair import propose as propose_function
        from forgeflow.runtime.function_repair import targets
        from forgeflow.runtime.local_inference import complete

        if len(strategies) != 2 or set(strategies) != {"minimal", "rewrite"}:
            return {}
        # Both strategies must have a single, small target and an identical
        # starting point. Large rewrites can depend on a prior failed edit.
        functions = targets(tree)
        if len(functions) != 1 or len(tree[functions[0][0]]) > 1024:
            return {}
        if is_run_cancelled(run_id):
            raise asyncio.CancelledError
        if active := current_budget.get():
            if (
                active.model_limit - active.model_calls - active.reserved_model_calls < 2
                or active.tool_limit - active.tool_calls - active.reserved_tool_calls < 2
            ):
                return {}
            # Charge both on the owning thread before either worker sends a request.
            active.consume_group("model", "model")

        def draft(action: str) -> tuple[tuple[Files | None, int], list[dict[str, Any]]]:
            trace: list[dict[str, Any]] = []
            if is_run_cancelled(run_id):
                raise asyncio.CancelledError
            try:
                return propose_function(tree, errors, action, lambda p: complete(p, trace)), trace
            except OpenAICompatibleError:
                # Keep the sibling's verified edit usable. Missing telemetry stays
                # missing so the measurement gate rejects this batch.
                return (None, 0), trace

        first, second = strategies
        other = executor.submit(draft, second)
        try:
            left, first_trace = draft(first)
        finally:
            wait([other])
        right, second_trace = other.result()
        if is_run_cancelled(run_id):
            raise asyncio.CancelledError
        inference.extend(first_trace)
        inference.extend(second_trace)
        return {first: left, second: right}

    subject = fingerprint(files)

    def can_refine() -> bool:
        active = current_budget.get()
        return not active or active.tool_calls + active.reserved_tool_calls < active.tool_limit

    order, count = (
        rank(book, "function", subject, ("minimal", "rewrite")) if book and enabled else ([], 0)
    )
    with _candidates(2 if options else 1) as executor:
        decision_trace: list[dict[str, Any]] = []
        try:
            result, updated = recover(
                files,
                check,
                ask,
                before,
                probe,
                suggest=suggest if enabled else None,
                order=tuple(order),
                select_edits=select_edits if options else None,
                can_refine=can_refine
                if parallel and enabled and os.getenv("FF_WORKSPACE_COMPACT_REPAIR") == "1"
                else None,
                parallel_edits=parallel_edits
                if parallel
                and enabled
                and os.getenv("FF_WORKSPACE_PLAN") == "1"
                and os.getenv("FF_WORKSPACE_PARALLEL_REWRITE") == "1"
                else None,
                prefetch=prefetch
                if parallel and enabled and os.getenv("FF_WORKSPACE_PIPELINE") == "1"
                else None,
            )
        finally:
            # A task must not outlive any work it submitted to the shared pool.
            submitted: list[Future[Any]] = list(ahead.values())
            if selection is not None:
                submitted.append(selection)
            if pending is not None:
                submitted.append(pending)
            wait(submitted)
    report = result.report
    if selection is not None:
        _, cost = selection.result()
        report["calls"] += 1
        report["tokens"] += cost
        inference[:0] = decision_trace
    if os.getenv("FF_WORKSPACE_TIMINGS") == "1":
        report["checks_ms"] = checks_ms
        report["checks_ahead"] = started_ahead
    report["parallel_candidate"] = predicted is not None
    report["prior_tasks"] = count
    if enabled and book and not is_run_cancelled(run_id):
        record(book, "function", subject, run_id, report["strategies"])
    report["image"] = image
    report["model"] = (
        (os.environ.get("OPENAI_COMPATIBLE_MODEL") if parallel else MODEL)
        if report["calls"]
        else None
    )
    if parallel:
        report["inference"] = inference
    if report["outcome"] == "verified":
        diff = patch(files, result.files)
        answer = (
            f"{path.name} 的补丁通过了 {len(checks)} 项检查。原文件未改动。\n\n```diff\n{diff}\n```"
        )
    elif report["outcome"] == "already_passed":
        answer = "原项目已通过全部检查，无需修改。"
    else:
        answer = "未找到通过检查的补丁，保留原文件。"
    return answer, report, updated


async def execute(
    task: Any, ctx: Any, run_id: str, *, opening: Preparation | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    from forgeflow.runtime.dispatcher import is_run_cancelled
    from forgeflow.runtime.workspace_reuse import identity, previous, remember, seconds

    kind = task.context["_workspace_practice"]
    if opening and opening.scope != (
        ctx.tenant_id,
        ctx.user_id,
        ctx.role,
        task.intent if kind == "migration" else None,
    ):
        raise ValueError("任务输入范围已变化")
    started = time.perf_counter()
    info: dict[str, Any] = {"kind": kind}
    errors = []

    token = ""
    prior = None
    if kind == "migration":

        def prepare_migration() -> tuple[Path, Snapshot, Notebook, str]:
            project, snapshot = _open_project(ctx.role, task.intent)
            book = opening.book.result() if opening else notebook(ctx.tenant_id, ctx.user_id)
            return project, snapshot, book, book.history()

        path, snapshot, book, before = await asyncio.to_thread(prepare_migration)
        if seconds():
            token = identity(ctx, kind, task.intent, await asyncio.to_thread(version, snapshot))
    elif kind == "brief" and seconds():
        settings = get_settings()
        token = identity(
            ctx, kind, task.intent, json.dumps([settings.llm_provider, settings.ollama_model])
        )
    if token:
        prior = await previous(token, ctx, kind)
    if prior:
        answer, info = prior
    elif kind == "pattern":
        answer = task.context["_workspace_pattern"]["prediction"]
    elif kind == "statistics":
        from forgeflow.runtime.grounded import calculate

        value = task.context.get("_workspace_aggregate")
        if value is None:
            value = calculate(task.intent)
        if value is None:
            raise ValueError("无法核算")
        if value == "":
            answer = "部分数字已脱敏，无法核算唯一结果。请仅提交不含敏感信息的数值。"
            errors.append(answer)
        else:
            answer = value
    elif kind == "brief":
        from forgeflow.runtime.grounded import write

        if opening:
            book = await asyncio.wrap_future(opening.book)
        else:
            book = await asyncio.to_thread(notebook, ctx.tenant_id, ctx.user_id)
        answer, review = await write(
            task.intent, book, run_id, task.context.setdefault("llm_usage", [])
        )
        info["review"] = review
        if review["issues"]:
            errors.extend(review["issues"])
            answer = "未通过材料核对，以下为草稿。\n" + "\n".join(errors) + "\n\n" + answer
    elif kind == "migration":
        answer, report, updated = await asyncio.to_thread(
            migrate, path, before, run_id, book, snapshot
        )
        info["report"] = report
        if report["outcome"] not in ("verified", "already_passed"):
            errors.append(answer)
        if updated != before and not is_run_cancelled(run_id):
            info["saved"] = await asyncio.to_thread(book.update_history, before, updated)
            answer += (
                "\n\n已更新个人修复经验。"
                if info["saved"]
                else "\n\n经验已被其他任务更新，本次未写入。"
            )
        sources = {
            "model": "模型",
            "skill": "已验证规则",
            "transfer": "相似项目经验",
            "learned-edit": "历史修复优先",
            "search": "尝试局部修复",
            "function": "模型修复函数",
        }
        origins = [sources.get(a["origin"], a["origin"]) for a in report["attempts"]]
        if origins:
            answer += "\n\n尝试顺序：" + " → ".join(origins)
    else:

        def predict() -> tuple[str, int]:
            reader = indexed_reader(notebook(ctx.tenant_id, ctx.user_id), kind)
            return reader.predict(task.intent), reader.count

        prediction, count = await asyncio.to_thread(predict)
        info.update(prediction=prediction, count=count)
        title = "工单类别" if kind == "ticket" else "小票总额"
        answer = f"{title}：{prediction or '无法判断，请补充正确答案'}\n\n本次可用经验 {count} 条。"
    if token and not errors and not prior and not is_run_cancelled(run_id):
        remember(token, run_id, answer)
    if os.getenv("FF_WORKSPACE_TIMINGS") == "1":
        info["queue_ms"] = task.context.get("_queue_ms")
        info["execute_ms"] = round((time.perf_counter() - started) * 1000, 3)
    task.context["llm_runtime"] = {
        "final_answer": {"text": answer, "iteration": 1},
        **({"workspace_learning": info} if kind != "pattern" else {}),
    }
    step = dict(
        step_id="workspace-learning",
        tool="workspace." + kind,
        status="failed" if errors else "ok",
        executed=True,
        observation={"executed": True, "kind": kind},
    )
    return [step], errors
