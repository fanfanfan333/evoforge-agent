"""Workspace executors share the study readers and the verified import migration loop."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from forgeflow.config import get_settings
from forgeflow.experience.reader_cache import indexed_reader
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.gate import check_code_permission


def notebook(tenant: str, owner: str) -> Notebook:
    return Notebook(get_settings().resource_store_path() / "workspace-learning", tenant, owner)


def projects(role: str) -> dict[str, Path]:
    # This directory is provisioned by the operator, outside of any writable workspace.
    configured = os.getenv("FF_WORKSPACE_MIGRATIONS")
    if not configured or not check_code_permission(role, "code.execute"):
        return {}
    root = Path(configured).resolve()
    if not root.is_dir():
        return {}
    return {
        p.name: p
        for p in sorted(root.iterdir())
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]{0,79}", p.name)
        and p.resolve().parent == root
        and (p / "src").is_dir()
        and (p / "checks.json").is_file()
        and (p / "checks.json").resolve().parent == p.resolve()
    }


def migrate(path: Path, before: str, run_id: str) -> tuple[str, dict[str, Any], str]:
    from forgeflow.evaluation.migration_checks import check_sources, probe_symbols
    from forgeflow.runtime.dispatcher import is_run_cancelled
    from forgeflow.runtime.execution_budget import current_budget
    from forgeflow.runtime.verified_repairs import recover
    from scripts.migration_agent import MODEL, patch, pin_image, propose

    def consume(kind: str) -> None:
        if is_run_cancelled(run_id):
            raise asyncio.CancelledError
        if budget := current_budget.get():
            budget.consume(kind)

    def ask(issue: Any, names: list[str]) -> tuple[Any, int]:
        consume("model")
        return propose(issue, names)

    def check(tree: dict[str, bytes]) -> dict[str, str]:
        consume("tool")
        return check_sources({**deps, **tree}, checks, image)

    def probe(module: str, target: str, names: list[str]) -> tuple[str, ...]:
        consume("tool")
        return probe_symbols(module, target, names, image=image)

    def sources(folder: Path) -> dict[str, bytes]:
        return {
            p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*.py")
            if not p.is_symlink() and p.resolve().is_relative_to(path.resolve())
        }

    files = sources(path / "src")
    deps = sources(path / "deps")
    checks = json.loads((path / "checks.json").read_bytes())
    image = pin_image(os.environ.get("FF_WORKSPACE_IMAGE", "python:3.11-slim"))
    result, updated = recover(files, check, ask, before, probe)
    report = result.report
    report["image"] = image
    report["model"] = MODEL if report["calls"] else None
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


async def execute(task: Any, ctx: Any, run_id: str) -> tuple[list[dict[str, Any]], list[str]]:
    from forgeflow.runtime.dispatcher import is_run_cancelled

    kind = task.context["_workspace_practice"]
    info: dict[str, Any] = {"kind": kind}
    errors = []
    if kind == "pattern":
        answer = task.context["_workspace_pattern"]["prediction"]
    elif kind == "migration":
        book = await asyncio.to_thread(notebook, ctx.tenant_id, ctx.user_id)
        path = projects(ctx.role).get(task.intent)
        if not path:
            raise ValueError("项目不可用")
        before = await asyncio.to_thread(book.history)
        answer, report, updated = await asyncio.to_thread(migrate, path, before, run_id)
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
