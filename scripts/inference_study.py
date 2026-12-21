"""Paired first-pass writing tasks from recorded package trials, Git and Banking77."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts.transfer_study import evaluate

ROOT = Path("docs/quality/evolution")
REV = "2e6f735e7b9713d8d07208f2420baf0b371e60b4"


def tasks(holdout: bool = False, extra: bool = False) -> list[dict[str, str]]:
    from scripts.workspace_study import dataset

    packages: list[dict[str, str]] = []
    commits: list[dict[str, str]] = []
    messages: list[dict[str, str]] = []
    offset, count = (24, 6) if extra else (12 if holdout else 0, 12)
    for f in sorted((ROOT / "migrations/checked").glob("case-*.json"))[offset : offset + count]:
        rows = {d["arm"]: d for d in json.loads(f.read_bytes())}
        a, b = rows["cold"], rows["learned"]
        if len(packages) % 2:
            a, b = b, a
        facts = "；".join(
            f"{label}耗时 {r['elapsed_seconds']} 秒，模型调用 {r['calls']} 次"
            for label, r in (("甲组", a), ("乙组", b))
        )
        packages.append(
            dict(
                source=f.name,
                prompt="仅根据以下材料写依赖维护交接，分【记录】【解读】【复查】，列全版本、耗时和调用次数，说明实测哪组更快和还需验证什么。\n"
                + f"{a['case']} 单次对比。{facts}。",
                required=f"{a['case']} {a['elapsed_seconds']} {a['calls']} {b['elapsed_seconds']} {b['calls']}",
                decision="重复|复测|复核|验证|检查|核实|多次|多轮|样本|测试|核对|环境",
                faster="甲组" if a["elapsed_seconds"] < b["elapsed_seconds"] else "乙组",
                gap=str(
                    abs(Decimal(str(a["elapsed_seconds"])) - Decimal(str(b["elapsed_seconds"])))
                ),
                forbidden="零成本|完全免费|始终更快|一定更快|永久提升",
            )
        )

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], encoding="utf-8")

    for sha in git(
        "rev-list", "--no-merges", f"--max-count={count}", f"--skip={offset}", REV
    ).splitlines():
        lines = git("diff", "--numstat", sha + "^", sha).splitlines()
        nums = [line.split("\t") for line in lines if not line.startswith("-")]
        added, removed = [sum(int(row[k]) for row in nums) for k in range(2)]
        commits.append(
            dict(
                source=sha,
                prompt="仅根据以下材料写变更审查简报，分【变动】【局限】【下一步】，交代提交号、各项计数，说明是否可以据此认定质量提升，建议如何验证。\n"
                + f"提交 {sha[:10]}，涉及 {len(lines)} 个文件，文本增加 {added} 行，删减 {removed} 行。未提供测试结果。",
                required=f"{sha[:10]} {len(lines)} {added} {removed}",
                net=str(added - removed),
                decision="审查|检查|验证|测试|复核|对比|核对|评审|回归",
                forbidden="已通过测试|测试全部通过|没有回归|已证明质量提升|质量显著提升",
                uncertainty="无法|不足|不代表|不能|不应|没有足够|尚未|难以|不可|不宜|未能|缺乏|不支持",
            )
        )
    items, _ = dataset(Path(".pytest_cache/experience"), "ticket", "test")
    seen = set()
    for i, msg, category in items:
        if (
            i < (2400 if extra else 1600 if holdout else 300)
            or category in seen
            or re.search(r"\d", msg)
            or not 45 <= len(msg) <= 200
        ):
            continue
        seen.add(category)
        messages.append(
            dict(
                source=f"Banking77 test {i}",
                prompt="仅根据以下材料写客服交接，分【来信原文】【疑点】【跟进】，完整保留来信，中文说明待核实的问题和下一步，不替客户作决定。\n"
                + msg,
                required="",
                verbatim=msg,
                decision="查|核实|确认|联系|询问|反馈|记录|跟进|了解|提供|提交|验证|沟通|请求|处理|协助|建议|比对",
                forbidden="一定会|保证退款|已为您|索取完整卡号|索取验证码",
            )
        )
        if len(messages) == count:
            break
    return [row for group in zip(packages, commits, messages, strict=True) for row in group]


def score(case: dict[str, str], answer: str) -> dict[str, bool]:
    checks = evaluate(case, answer)
    parts = re.split(r"【([^】]+)】", answer)
    analysis = parts[4] if checks["layout"] else ""
    if "uncertainty" in case:
        checks["scope"] = bool(re.search(case["uncertainty"], analysis))
    if "net" in case:
        # Independent arithmetic oracle. Preserve the original extra-number check
        # everywhere except a correctly labelled and numerically verified delta.
        delta = int(case["net"])
        allowed = ["净变化", "净变动"] + (["净增", "净增加"] if delta >= 0 else ["净减", "净减少"])
        for label in allowed:
            value = delta if label in ("净变化", "净变动") else abs(delta)
            answer = re.sub(label + rf"量?[为是]?\s*{value}\s*行", "", answer)
        checks["grounded"] = evaluate(case, answer)["grounded"]
        checks["delta"] = not re.search(
            r"净(?:增加?|减少?|变化|变动)量?[为是]?\s*[+-]?\d+\s*行", answer
        )
    if "faster" in case:
        good = case["faster"]
        bad = "乙组" if good == "甲组" else "甲组"
        gap = Decimal(case["gap"])
        clean = re.sub(
            r"(?:相差|差异|差值|时间差)(?:为|是)?\s*(\d+(?:\.\d+)?)\s*(毫秒|秒)",
            lambda m: "" if Decimal(m[1]) == gap * (1000 if m[2] == "毫秒" else 1) else m[0],
            answer,
        )
        checks["grounded"] = evaluate(case, clean)["grounded"]
        checks["attribution"] = not any(
            re.search("源于|归因于|原因是|路径更高效", clause)
            and not re.search("不能|并非|不归因|是否|无法|可能|尚不|未必|难以|未涉及", clause)
            for clause in re.split(r"[，。；\n]", analysis)
        )

        def faster(label: str) -> bool:
            return bool(
                re.search(
                    r"(?<!比)(?<!相较)(?<!相对)"
                    + label
                    + r"[^甲乙，。；\n]{0,18}(?:(?:比|相较)[甲乙]组)?[^甲乙，。；\n]{0,24}(?<!不)(?:快|更短|较短|缩短|耗时更低|用时较少|耗时减少|用时少|优于)",
                    analysis,
                )
            )

        checks["direction"] = faster(good) and not faster(bad)
    return checks


def meaning_checks(case: dict[str, str], answer: str) -> dict[str, bool]:
    """Secondary rescore of the same text, allowing equivalent zero and follow-up wording."""
    checks = score(case, answer)
    if not checks["layout"]:
        return checks
    record, analysis, follow_up = re.split(r"【[^】]+】", answer)[1:]
    if "net" in case and not checks["coverage"]:
        _, _, added, deleted = case["required"].split()
        if added == deleted == "0" and "无增删" in record:
            record = record.replace("无增删", "增加 0 行，删减 0 行")
        if deleted == "0" and "无删减" in record:
            record = record.replace("无删减", "删减 0 行")
        checks["coverage"] = evaluate(case, record)["coverage"]
    if "faster" in case and not checks["action"]:
        action = re.search(
            r"(?:还需|需要|建议|需)(?:确认|验证|复测|核实)[^。；\n]{6,}",
            analysis + "\n" + follow_up,
        )
        checks["action"] = bool(action) and not re.search("无需|不必|不需要", follow_up)
    return checks


def practice() -> list[dict[str, str]]:
    """Use only prior software telemetry. The service never sees evaluation results."""
    jobs = []
    for n in (1, 2):
        rows = json.loads((ROOT / f"inference/final{n}.json").read_bytes())["rows"]
        sampled = [r for r in rows if r["kind"] != "stats"]
        for k in range(0, len(sampled), 2):
            records = []
            for tag, row in zip(("请求A", "请求B"), sampled[k : k + 2], strict=True):
                v = (row["review"] or row["report"])["inference"][0]
                records.append(
                    f"{tag}输入量{v['prompt_n']}，预填充耗时{v['prompt_ms']}毫秒，输出量{v['predicted_n']}，生成耗时{v['predicted_ms']}毫秒，任务总耗时{row['ms']}毫秒"
                )
            title = "仅根据以下材料写推理负载复盘，分【监控记录】【发现】【建议】，列明各请求各项实测值，指出生成耗时较长的一方并说明需要追加什么测试。"
            jobs.append(
                dict(source=f"final{n}/{k}", prompt=title + "\n" + "；".join(records) + "。")
            )
    return jobs


def main() -> None:
    import requests

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--clients", type=int, default=8)
    parser.add_argument("--part", type=int, choices=range(1, 9), required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--holdout", action="store_true")
    group.add_argument("--extra", action="store_true")
    group.add_argument("--unseen", action="store_true")
    group.add_argument("--reserve", action="store_true")
    group.add_argument("--final-set", action="store_true")
    parser.add_argument("--arm", choices=("cold", "learned", "train"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.arm == "train":
        if (
            args.unseen
            or args.reserve
            or args.final_set
            or args.holdout
            or args.extra
            or args.clients != 1
        ):
            parser.error("practice requires --clients 1 and no evaluation selection")
        jobs = practice()
        size = batch = len(jobs)

        def judge(case: dict[str, str], answer: str) -> dict[str, bool]:
            return {"response": bool(answer.strip())}
    elif args.unseen or args.reserve or args.final_set:
        from scripts.unseen_domains import digest, final_set, reserve, verified
        from scripts.unseen_domains import score as judge

        generator, manifest, size = (
            (final_set, "final", 64)
            if args.final_set
            else ((reserve, "reserve", 128) if args.reserve else (verified, "manifest", 128))
        )
        jobs, batch = generator(), 16
        if digest(jobs) != (ROOT / f"transfer-gpu/{manifest}.sha256").read_text().strip():
            raise ValueError("evaluation digest mismatch")
        if args.out.exists():
            parser.error("refusing to overwrite an unseen evaluation")
    else:
        jobs, size, batch = tasks(args.holdout, args.extra), 18 if args.extra else 36, 18
        judge = score
    if args.part * batch > size:
        parser.error("part is outside the selected evaluation")
    if len(jobs) != size or len({r["prompt"].split("\n", 1)[1] for r in jobs}) != size:
        raise ValueError(f"expected {size} distinct sources")
    # Respect the default account admission limit. Use a separate first batch per part.
    jobs = jobs[(args.part - 1) * batch : args.part * batch]
    base = f"http://127.0.0.1:{args.port}"
    with requests.Session() as s:
        s.trust_env = False
        login = s.post(
            base + "/auth/login",
            json={"user_id": "admin", "password": os.environ["DEV_LOGIN_PASSWORD"]},
            timeout=15,
        )
        login.raise_for_status()
        token = login.json()["access_token"]

    def run(case: dict[str, str]) -> dict[str, Any]:
        start = time.perf_counter()
        with requests.Session() as client:
            client.trust_env = False
            client.headers["Authorization"] = "Bearer " + token
            res = client.post(
                base + "/workspace/tasks",
                json={"intent": case["prompt"]},
                timeout=30,
                allow_redirects=False,
            )
            answer, status, calls, review = "", "denied", 0, {}
            if res.status_code in (403, 429):
                if res.status_code == 429:
                    status = "rate_limited"
                review = {"issues": [res.json()["detail"]]}
            else:
                res.raise_for_status()
                path = base + "/runs/" + res.json()["run_id"]
                with client.get(path + "/events", stream=True, timeout=180) as events:
                    events.raise_for_status()
                    for line in events.iter_lines():
                        if line == b"data: [DONE]":
                            break
                detail = client.get(path, timeout=20)
                detail.raise_for_status()
                data = detail.json()
                llm = data.get("llm") or {}
                info = llm.get("workspace_learning") or {}
                review = info.get("review") or {}
                if info.get("reused"):
                    raise ValueError("reused")
                answer = (llm.get("final_answer") or {}).get("text", "")
                status = data["status"]
                calls = llm.get("execution_budget", {}).get("model_calls", 0)
                if status == "completed" and not calls:
                    raise ValueError("missing model call")
                if os.getenv("FF_LOCAL_BATCHING") == "1" and status == "completed":
                    measurements = review.get("inference", [])
                    if len(measurements) != calls or any(
                        item.get("cache_n") != 0 or item.get("predicted_n", 0) < 1
                        for item in measurements
                    ):
                        raise ValueError("missing or cached inference")
            checks = judge(case, answer)
            passed = status == "completed" and all(checks.values())
            print(case["source"][:16], passed, status, flush=True)
            return dict(
                **case,
                answer=answer,
                review=review,
                status=status,
                checks=checks,
                calls=calls,
                passed=passed,
                seconds=round(time.perf_counter() - start, 3),
            )

    start = time.perf_counter()
    with ThreadPoolExecutor(args.clients) as executor:
        rows = list(executor.map(run, jobs))
    result = dict(
        arm=args.arm,
        holdout=args.holdout,
        extra=args.extra,
        unseen=args.unseen or args.reserve or args.final_set,
        final_set=args.final_set,
        reserve=args.reserve,
        part=args.part,
        clients=args.clients,
        seconds=round(time.perf_counter() - start, 3),
        passed=sum(row["passed"] for row in rows),
        rows=rows,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
    print(result["passed"], result["seconds"])


if __name__ == "__main__":
    main()
