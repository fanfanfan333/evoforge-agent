"""Run a fixed cohort through a disposable loopback workspace, including SSE and retrieval."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from scripts import decode_holdout

ROOT = Path("docs/quality/evolution")
PROJECTS = [16, 152, 93, 98, 21, 101, 133, 135, 41, 88, 163, 138]
# Random(0x77a7747).sample from the 164 Python rows excluding PROJECTS.
EXTRA_PROJECTS = [45, 89, 153, 33, 54, 44]
# Independently specified acceptance facts. Never sent to the server.
BRIEFS = [
    (
        "给产品负责人写一份上线评估，说明两个样本量和答对数，指出优先复查的业务。",
        "工单分类 60 条答对 41 条。小票识别 60 条答对 60 条。",
        "41 60 工单 小票",
        "复查|抽查|检查|核查|排查|优先",
    ),
    (
        "为维护者写修复方案评审，列出两个结果和新增通过数，明确是否扩大测试。",
        "同样的 60 个缺陷，原搜索通过 11 个，按历史排序通过 13 个。",
        "11 13 60 2",
        "扩大|扩展|增加|更多",
    ),
    (
        "替团队写一次实验复盘，列出两轮通过数、总数和倒退数量，给出保留意见。",
        "首轮 161 个任务通过 50 个，次轮相同任务通过 47 个。",
        "161 50 47 3",
        "保留|回退|回滚",
    ),
    (
        "给使用者写成本提醒，引用两次教学耗时与每次的任务数，说明偶尔使用的取舍。",
        "两次教学各 12 个任务，分别花了 7.79 秒和 8.38 秒。",
        "7.79 8.38 12",
        "偶尔|低频|少量|一次",
    ),
    (
        "写工单索引性能评审，引用样例数及两项中位数，提出上线前检查。",
        "工单索引有 2464 条样例，重建中位数 33.81855 毫秒，复用中位数 2.7923 毫秒。",
        "2464 33.81855 2.7923",
        "检查|验证|测试|监控|评估",
    ),
    (
        "写小票索引容量规划建议，引用样例数及两项中位数，指出还需测量的指标。",
        "小票索引有 736 条样例，重建中位数 35.5667 毫秒，复用中位数 1.99735 毫秒。",
        "736 35.5667 1.99735",
        "内存|并发|吞吐|负载|峰值|容量",
    ),
]


WRITING = [
    (
        "写一段面向新同事的教学说明，列出如何提供示例和遇到冲突时怎么办。分【做法】【注意】",
        "普通对话首行作为任务说明。至少需要两个不同输入和两个不同答案。新反馈与历史矛盾时暂停，撤回后重新判断。",
        "不同 暂停",
        "撤回|清除",
    ),
    (
        "替项目维护者写一份合并决策备忘，分【决策】【理由】【后续】",
        "业务候选仍为草稿。读取器修复通过了 41 次读取回放，尚未重新完成全部模型任务。",
        "41 回放",
        "复测|重跑|验证|测试|重新",
    ),
    (
        "写一段给普通用户的功能说明，突出人和工具各做什么，分【能做什么】【需要你做什么】",
        "工具先运行功能检查，发现回归会丢弃修改。原始文件保留，由人决定是否应用补丁。",
        "补丁 检查",
        "决定|选择|确认",
    ),
    (
        "起草一条内部发布提醒，分【变更】【依据】【限制】，说明哪些能力不宜外推。",
        "29 个旧版开源包的导入兼容性检查全部通过。每个包测试加载、常用功能和边界情况。",
        "29 导入",
        "其他|其它|仅|不代表|不能|无法",
    ),
    (
        "给产品经理写一条隐私问答，分【问题】【回答】【提醒】，区分经验库和会话。",
        "经验库仅保存输入和答案摘要及匹配规则标识，每个账号最多保留 2000 条普通对话示例。原始会话仍受原存储策略管理。",
        "2000 摘要 会话",
        "存储|策略|保留",
    ),
    (
        "为文档作者写截图使用提示，分【说明】【风险】【下一步】，避免读者误解。",
        "演示截图使用内置演示账号和 mock 模型。任务页面展示空状态，技能中心展示预置示例。",
        "演示 mock",
        "标注|注明|说明|区分|标明",
    ),
]


EXTRA_WRITING = [
    (
        "给同事写评测摘要，分【样本】【结果】【局限】，说明为何不能断言普遍有效。",
        "最后一轮使用 64 份材料。空历史通过 58 题，有历史通过 61 题。本轮只检查对照写作。",
        "64 58 61",
        "对照|写作",
    ),
    (
        "为工程师写故障交接，分【现象】【处理】，不要漏掉失败计分方式。",
        "两组各有 3 题的用车时数被误当成银行卡号，评测保留这些失败记录。",
        "3 银行卡",
        "失败",
    ),
    (
        "为发布会写测试范围说明，分【范围】【限制】，说明测量起点。",
        "测试使用 8 个客户端，登录后从提交第一条任务开始计时。耗时不含模型加载和浏览器渲染。",
        "8 登录 加载",
        "提交",
    ),
    (
        "给维护者写变更评审，分【检查】【保留条件】，交代如何处理回归。",
        "每个 Python 修复必须通过示例和测试两项检查。原始版本应有失败，发现回归则丢弃修改。",
        "示例 测试 回归",
        "丢弃|放弃|撤销|拒绝",
    ),
    (
        "给研究组写效果通报，分【现象】【建议】，指出应复查的方向。",
        "首轮跨领域验证使用 128 份材料，空历史通过 93 题，有历史通过 66 题。需要复查迁移后的退步。",
        "128 93 66",
        "复查|检查|排查|分析",
    ),
    (
        "给测试人员写复现提示，分【准备】【步骤】，保留重启和隔离要求。",
        "每轮重启 API 并使用新的空目录。同一组 18 个任务重复三轮，禁止复用答案。",
        "API 18 目录",
        "复用|缓存",
    ),
]


def prepare(path: Path, mode: str = "mixed") -> None:
    if mode in decode_holdout.DISPATCH + decode_holdout.GENERATION:
        from scripts.dispatch_inputs import prepare_projects as prepare_dispatch

        prepare_dispatch(path, mode)
        return
    if mode in decode_holdout.STREAM:
        from scripts.stream_inputs import prepare_projects as prepare_stream

        prepare_stream(path, mode)
        return
    if mode in decode_holdout.LATENCY:
        from scripts.latency_inputs import prepare_projects

        prepare_projects(path, mode)
        return
    if mode in decode_holdout.FUNCTION_BATCHES:
        from scripts.pipeline_inputs import prepare_functions

        prepare_functions(path, mode)
        return

    import pyarrow.parquet as pq

    from forgeflow.evaluation.repair import digest
    from scripts.repair_continual import SHA

    data = Path(".pytest_cache/humanevalpack.parquet")
    if digest(data.read_bytes()) != SHA:
        raise ValueError("dataset hash")
    rows = pq.read_table(
        data, columns=["prompt", "buggy_solution", "test_setup", "example_test", "test"]
    ).to_pylist()
    projects = EXTRA_PROJECTS if mode == "extra" else PROJECTS
    if mode in decode_holdout.SEALED:
        projects = [int(job[1][4:]) for job in cases(mode) if job[0] == "repair"]
    for i in projects:
        row = rows[i]
        folder = path / f"hep-{i}"
        (folder / "src").mkdir(parents=True, exist_ok=False)
        (folder / "src/subject.py").write_bytes(
            (row["prompt"] + row["buggy_solution"] + "\n").encode()
        )
        checks = {
            k: "from subject import *\n" + row["test_setup"] + "\n" + row[k]
            for k in ("example_test", "test")
        }
        (folder / "checks.json").write_bytes(json.dumps(checks).encode())


def cases(mode: str) -> list[tuple[str, str, str, str]]:
    if mode in decode_holdout.ALL_BATCHES:
        return decode_holdout.cases(mode)
    projects = EXTRA_PROJECTS if mode == "extra" else PROJECTS
    code = [("repair", f"hep-{i}", "", "") for i in projects]
    briefs = [
        (
            "brief",
            a
            + "仅依据下方材料，分【结论】【依据】【风险】【建议】四段，数字用原值，简洁作答。\n"
            + b,
            c,
            d,
        )
        for a, b, c, d in BRIEFS
    ]
    tasks = json.loads((ROOT / "adaptive/report.json").read_bytes())["tasks"]
    metrics = []
    for i, row in enumerate(list(tasks.values())[:20]):
        values = [r["tokens"] for r in row.values()]
        label, answer = [
            ("总和", sum(values)),
            ("最大值", max(values)),
            ("最小值", min(values)),
            ("中位数", statistics.median(values)),
        ][i % 4]
        metrics.append(
            (
                "stats",
                f"计算以下数据的{label}，只输出数字。\n" + " ".join(map(str, values)),
                str(answer),
                "",
            )
        )
    mixed = [item for triple in zip(briefs, metrics[:6], code[:6], strict=True) for item in triple]
    texts = EXTRA_WRITING if mode == "extra" else WRITING
    writing = [("writing", a + "仅根据以下内容，简洁作答。\n" + b, c, d) for a, b, c, d in texts]
    if mode == "extra":
        return [
            item for triple in zip(writing, metrics[12:18], code, strict=True) for item in triple
        ]
    if mode == "extended":
        return [
            item for triple in zip(writing, metrics[6:12], code[6:], strict=True) for item in triple
        ]
    return {"mixed": mixed, "stats": metrics, "repair": code, "brief": briefs, "writing": writing}[
        mode
    ]


def accepted(case: tuple[str, str, str, str], text: str, report: dict[str, Any]) -> bool:
    """Same acceptance rules for the live runner and archived first-request gate."""
    kind, prompt, expected, action = case
    if action == "release-note":
        from scripts.latency_inputs import accepted_note

        return accepted_note(prompt, text)
    if action == "record-review":
        from scripts.long_inputs import accepted_review

        return accepted_review(prompt, expected, text)
    if action == "paired-record":
        from scripts.unseen_domains import score

        return all(score(json.loads(expected), text).values())
    if kind == "repair":
        return report.get("outcome") == "verified" and "failed" in report["original"].values()
    if kind in ("brief", "writing"):
        return (
            all(
                re.search(r"(?<![\d.])" + re.escape(word) + r"(?!\d)", text)
                for word in expected.split()
            )
            and all(x in text for x in re.findall(r"【(.*?)】", prompt))
            and bool(re.search(action, text))
        )
    return text == expected


def main() -> None:
    import requests

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=18510)
    p.add_argument("--prepare", type=Path)
    p.add_argument(
        "--mode",
        choices=[
            "mixed",
            "extended",
            "extra",
            "stats",
            "repair",
            "brief",
            "writing",
            *decode_holdout.ALL_BATCHES,
        ],
        default="mixed",
    )
    p.add_argument("--out", type=Path)
    p.add_argument("--clients", type=int, default=8)
    p.add_argument(
        "--first",
        action="store_true",
        help="No task warmup. Require distinct inputs and reject answer reuse.",
    )
    args = p.parse_args()
    if (
        args.mode in decode_holdout.ALL_BATCHES
        and not args.prepare
        and (not args.first or not args.out or args.out.exists() or args.clients != 8)
    ):
        p.error("sealed batches require a fresh output, --first and eight clients")
    if args.prepare:
        prepare(args.prepare, args.mode)
        return
    base = f"http://127.0.0.1:{args.port}"
    with requests.Session() as client:
        client.trust_env = False
        auth = client.post(
            base + "/auth/login",
            json=dict(user_id="admin", password=os.environ["DEV_LOGIN_PASSWORD"]),
            timeout=15,
            allow_redirects=False,
        )
        auth.raise_for_status()
        token = auth.json()["access_token"]

    def submit(case: tuple[str, str, str, str]) -> dict[str, Any]:
        kind, prompt, expected, action = case
        start = time.perf_counter()
        row: dict[str, Any] = dict(
            kind=kind, prompt=prompt, expected=expected, action=action, ok=False
        )
        try:
            with requests.Session() as s:
                s.trust_env = False
                s.headers["Authorization"] = "Bearer " + token
                context = {"learning_task": "migration"} if kind == "repair" else {}
                res = s.post(
                    base + "/workspace/tasks",
                    json=dict(intent=prompt, context=context),
                    timeout=30,
                    allow_redirects=False,
                )
                res.raise_for_status()
                path = base + "/runs/" + res.json()["run_id"]
                submitted = time.perf_counter()
                with s.get(path + "/events", stream=True, timeout=240) as events:
                    events.raise_for_status()
                    for line in events.iter_lines():
                        if line == b"data: [DONE]":
                            break
                finished = time.perf_counter()
                res = s.get(path, timeout=30)
                res.raise_for_status()
                data = res.json()
                info = data.get("llm") or {}
                text = (info.get("final_answer") or {}).get("text", "").strip()
                report = info.get("workspace_learning", {}).get("report", {})
                valid = accepted(case, text, report)
                more = info.get("workspace_learning", {})
                if args.first and os.getenv("FF_WORKSPACE_TIMINGS") == "1":
                    row["phases_ms"] = dict(
                        submit=round((submitted - start) * 1000, 3),
                        events=round((finished - submitted) * 1000, 3),
                        read=round((time.perf_counter() - finished) * 1000, 3),
                        queue=more.get("queue_ms"),
                        execute=more.get("execute_ms"),
                    )
                if args.first and os.getenv("FF_LOCAL_BATCHING") == "1":
                    measurements = (report or more.get("review") or {}).get("inference", [])
                    calls = info.get("execution_budget", {}).get("model_calls", 0)
                    if len(measurements) != calls or any(
                        m.get("cache_n") != 0 or m.get("predicted_n", 0) < 1 for m in measurements
                    ):
                        if args.mode not in decode_holdout.ALL_BATCHES:
                            raise RuntimeError("missing or cached inference")
                        # A rejected request still counts. Preserve every row so the
                        # gate can reject the timing evidence without losing outcomes.
                        row["error"] = "missing or cached inference"
                        valid = False
                row.update(
                    status=data["status"],
                    ok=data["status"] == "completed" and valid,
                    answer=text,
                    report=report,
                    review=more.get("review"),
                    reused=bool(more.get("reused")),
                    calls=info.get("execution_budget", {}).get("model_calls"),
                )
        except (requests.RequestException, KeyError, ValueError) as exc:
            row["error"] = type(exc).__name__ + str(exc)[:55]
        row["ms"] = round((time.perf_counter() - start) * 1000, 2)
        print(kind, prompt[:12], row["ok"], row["ms"], row.get("error", ""), flush=True)
        return row

    if not args.first and not submit(("warmup", "请只回答数字 1。", "1", ""))["ok"]:
        raise RuntimeError("warmup")
    jobs = cases(args.mode)
    if args.first and len({x[1] for x in jobs}) != len(jobs):
        raise ValueError("duplicate inputs")
    start = time.perf_counter()
    with ThreadPoolExecutor(args.clients) as pool:
        rows = list(pool.map(submit, jobs))
    elapsed = time.perf_counter() - start
    if args.first and any(row.get("reused") for row in rows):
        raise ValueError("cached answer")
    lat = sorted(r["ms"] for r in rows)
    ok = sum(r["ok"] for r in rows)
    result = dict(
        first=args.first,
        mode=args.mode,
        clients=args.clients,
        total=len(rows),
        ok=ok,
        seconds=round(elapsed, 3),
        requests_s=round(len(rows) / elapsed, 4),
        verified_s=round(ok / elapsed, 4),
        median_ms=statistics.median(lat),
        p95_ms=lat[math.ceil(len(rows) * 0.95) - 1],
    )
    print(result)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(
        (json.dumps(dict(**result, rows=rows), ensure_ascii=False, indent=2) + "\n").encode()
    )


if __name__ == "__main__":
    main()
