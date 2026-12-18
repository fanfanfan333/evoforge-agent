"""Separate low-priority process for bounded, operator-curated evaluation suites."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import subprocess
from pathlib import Path
from typing import Any

from forgeflow.database import close_pool
from forgeflow.evaluation.experiments import (
    claim,
    complete,
    renew,
    schedule_drafts,
    suite_spec,
    summarize,
)
from forgeflow.experience.repair_store import enabled, process_signal
from scripts.run_evolution_benchmark import run_case


async def execute(
    job: dict[str, Any],
    repo: Path,
    output: Path,
    model: str,
    image: str,
    variants: str = "CDEF",
    *,
    demo: bool = False,
) -> dict[str, Any]:
    paths, spec = suite_spec(job["suite"])
    from forgeflow.evaluation.release import signed_result, verify_plan

    plan = None if demo else verify_plan(job, paths, image, model)
    if spec != job["spec_hash"]:
        raise ValueError("suite changed")
    root = output / job["id"] / str(job["fence"])
    root.mkdir(parents=True, exist_ok=False)
    ids = [json.loads(p.read_bytes())["instance_id"] for p in paths]
    draft = job["draft"]
    if set(ids).intersection(draft["sources"]):
        raise ValueError("overlap with learning set")
    memory = [draft["memory"]]
    steps = memory + draft["steps"]
    guidance = {
        "C": [],
        "D": memory,
        "E": steps,
        "F": steps + ["Execution order: " + draft["route"]],
    }
    (root / "experiment.json").write_text(
        json.dumps(
            dict(
                ids=ids,
                version=job["version"],
                spec_hash=spec,
                model=model,
                image=image,
                variants=variants,
                synthetic_sources=demo,
            ),
            indent=2,
        ),
        encoding="utf8",
    )
    receipts = []
    rng = random.Random(42)
    for i, path in enumerate(paths):
        order = list(variants)
        rng.shuffle(order)
        for group in order:
            if not demo and not await renew(job):
                raise RuntimeError("lease expired or source revoked")
            selected_repo = repo
            if plan:
                case = json.loads(path.read_bytes())
                selected_repo = Path(plan["repositories"][case["repository"]])
            row = await asyncio.to_thread(
                run_case,
                selected_repo,
                path,
                model,
                image,
                guidance[group],
                root / f"{i:04d}-{group}",
            )
            row["variant"] = group
            receipts.append(row)
            with (root / "results.jsonl").open("a", encoding="utf8") as f:
                f.write(json.dumps(row) + "\n")
    if suite_spec(job["suite"])[1] != spec:
        raise ValueError("suite changed during execution")
    report = summarize(ids, receipts)
    report["version"] = job["version"]
    report["ablation"] = {
        group: summarize(ids, receipts, "C", group) for group in variants if group not in "CF"
    }
    report["purpose"] = "development"
    report["synthetic_sources"] = demo
    report["release_eligible"] = False
    if not plan:
        report["patches"] = {
            row["instance_id"]: dict(index=ids.index(row["instance_id"]), hash=row["patch_hash"])
            for row in receipts
            if row["variant"] == "F" and row["outcome"] == "verified"
        }
    report["measurements"] = [
        {
            k: row.get(k)
            for k in (
                "variant",
                "instance_id",
                "elapsed",
                "input_tokens",
                "output_tokens",
                "patch_hash",
                "guidance_hash",
                "outcome",
            )
        }
        for row in receipts
    ]
    if plan:
        if plan != verify_plan(job, paths, image, model):
            raise ValueError("release manifest changed")
        signed_result(job, report, plan, receipts)
    (root / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


async def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tenant")
    mode.add_argument(
        "--demo",
        action="store_true",
        help="Run one isolated development comparison without database writes",
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    parser.add_argument("--paired-only", action="store_true")
    parser.add_argument("--demo-suite", default="example")
    parser.add_argument(
        "--auto-suite", help="Automatically schedule new drafts on this development suite"
    )
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if not args.demo and not enabled():
        parser.error("FF_REPAIR_LEARNING must be enabled")
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()
    if args.demo:
        from forgeflow.experience.outcome_labels import propose

        draft = propose([(f"fixture{i}", {"label": "test_failure"}) for i in range(1, 4)])
        if draft is None:
            raise RuntimeError("demo signals do not meet current thresholds")
        if args.demo_suite.casefold().startswith("holdout-"):
            parser.error("holdout suites are reserved")
        demo_job = {
            "suite": args.demo_suite,
            "id": "demo",
            "fence": 1,
            "draft": draft,
            "version": draft["version"],
            "spec_hash": suite_spec(args.demo_suite)[1],
        }
        report = await execute(
            demo_job,
            args.repo,
            args.output,
            args.model,
            image,
            "CF" if args.paired_only else "CDEF",
            demo=True,
        )
        print(json.dumps(report["groups"]))
        return
    try:
        while True:
            for _ in range(100):
                if not await process_signal(args.tenant):
                    break
            if args.auto_suite:
                await schedule_drafts(args.tenant, args.auto_suite)
            job = await claim(args.tenant)
            if job:
                try:
                    report = await execute(
                        job,
                        args.repo,
                        args.output,
                        args.model,
                        image,
                        "CF" if args.paired_only else "CDEF",
                    )
                    if not await complete(job, report):
                        raise RuntimeError("result superseded")
                    if report.get("release_eligible"):
                        from forgeflow.evaluation.release import configuration
                        from forgeflow.rollout.repair import approve
                        from forgeflow.sandbox.real_isolation import check_runtime

                        try:
                            plan = configuration(args.tenant, job["suite"])
                            if plan and plan.get("auto_publish") is True:
                                await asyncio.to_thread(check_runtime, args.tenant)
                                await approve(
                                    args.tenant,
                                    job["owner_id"],
                                    job["id"],
                                    "system",
                                    automatic=True,
                                )
                        except Exception:
                            logging.exception("Auto publication blocked. Experiment preserved.")
                except Exception as exc:
                    await complete(job, {"error": type(exc).__name__}, failed=True)
                    if args.once:
                        raise
                    logging.exception("Experiment failed")
            if args.once:
                break
            await asyncio.sleep(3)
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
