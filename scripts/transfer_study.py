"""Frozen, source-disjoint open writing tasks. Scoring never goes into the model context."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import time
from pathlib import Path
from typing import Any

ROOT = Path("docs/quality")
OUT = ROOT / "evolution/transfer"


def cases() -> dict[str, list[dict[str, str]]]:
    def row(
        source: str, question: str, evidence: str, required: str, decision: str
    ) -> dict[str, str]:
        return dict(
            source=source, prompt=question + "\n" + evidence, required=required, decision=decision
        )

    with (ROOT / "skill-paired-cases-2026-10-18.csv").open(encoding="utf8") as handle:
        records = list(csv.DictReader(handle))
    training = []
    for i in range(0, 16, 4):
        evidence = "\n".join(
            f"{r['case']} {r['variant']}：耗时 {r['seconds']} 秒，用量 {r['total_tokens']} tokens。"
            for r in records[i : i + 4]
        )
        training.append(
            row(
                "skill-paired-cases-2026-10-18.csv",
                "仅依据以下材料为评审会写效率简报，保留全部数字和编号，分【表现】【顾虑】【建议】，说明后续怎么验证。",
                evidence,
                " ".join(r[k] for r in records[i : i + 4] for k in ("seconds", "total_tokens")),
                "验证|复测|评估|扩大|测试",
            )
        )
    plan = json.loads((ROOT / "evolution/migrations/checked/plan.json").read_bytes())
    for i in [0, 4, 8]:
        ids = [r["inputs"][0]["url"].split("/")[-1] for r in plan["test"][i : i + 4]]
        training.append(
            row(
                "evolution/migrations/checked/plan.json",
                "仅依据以下材料给打包同事写核验提示，完整保留全部文件名，按【清单】【隐患】【操作】组织，建议一个检查步骤。",
                "\n".join(ids),
                " ".join(ids),
                "核对|检查|校验|验证|确认",
            )
        )

    holdout = [
        row(
            "evolution/adaptive/report.json",
            "仅使用下方数据写模型路线决策备忘，列出全部数值，说明成功与成本的取舍，分【结果】【取舍】【下一步】。",
            "同样的 60 题。\nbaseline 通过 44 题，消耗 27971 tokens。\ncompact 通过 41 题，消耗 17673 tokens。\nreproduce_first 通过 44 题，消耗 21818 tokens。",
            "60 44 27971 41 17673 21818",
            "选|优先|采用|考虑|对比|验证",
        ),
        row(
            "evolution/general/index.json",
            "仅根据以下内容替运维写容量评审，保留所有数字和原始精度。分【读数】【局限】【上线前】，提出待测的负载问题。",
            "工单样例 2464 条，重建累计 2236.678 毫秒，复用累计 200.108 毫秒。\n小票样例 736 条，重建累计 2416.687 毫秒，复用累计 158.438 毫秒。",
            "2464 2236.678 200.108 736 2416.687 158.438",
            "压力|负载|并发|吞吐|峰值|压测",
        ),
        row(
            "evolution/concurrent/repair-check.json + repair-control.json",
            "仅依据下方材料向负责人说明代码工具是否值得升级，保留全部数字，按【对比】【代价】【行动】分段。",
            "原版 12 个缺陷通过 3 个，耗时 12.086 秒，尾延迟 9615.81 毫秒。\n新版同批通过 11 个，耗时 17.648 秒，尾延迟 15212.45 毫秒。",
            "12 3 12.086 9615.81 11 17.648 15212.45",
            "升级|试用|评估|验证|优化|灰度",
        ),
        row(
            "evolution/concurrent/release-control.json + release-upgrade.json",
            "仅基于以下数据拟一份面向客户的性能说明，分【测量】【注意】【下一步】，不得省略任何数字，说明能否对外承诺。",
            "并发客户端 8 个，混合请求 18 个。\n旧版耗时 22.374 秒，达标 7 个，尾延迟 11671.81 毫秒。\n新版耗时 17.018 秒，达标 16 个，尾延迟 13232.71 毫秒。",
            "8 18 22.374 7 11671.81 17.018 16 13232.71",
            "承诺|验证|复测|压测|确认",
        ),
        row(
            "evolution/general/routes.json",
            "仅依据以下数据给客服主管写培训重点，保留所有数字，按【情况】【风险】【建议】分段。",
            "工单测试 77 条，学习前正确 27 条，学习后正确 36 条。其中 16 条改对，7 条改错。\n小票测试 95 条，正确数由 92 提升至 95。",
            "77 27 36 16 7 95 92",
            "复核|核查|检查|人工|抽查|培训",
        ),
        row(
            "evolution/concurrent/functions.json",
            "仅根据以下材料写算法实验复盘，保留全部数值和题号，分【观察】【解释】【后续】，区分方法变化与排序贡献。",
            "评测共 60 题，局部搜索通过 10 题，固定顺序与自适应排序都通过 36 题。\n新增通过 27 题，回退 1 题，回退题号 Python/70。",
            "60 10 36 27 1 Python/70",
            "排序|对照|比较|验证",
        ),
        row(
            "git log 3bafbcf..948cf6c and prior commits",
            "仅使用下方材料写给代码审阅者的交接，保留每个提交编号，按【变化】【关注点】【检查顺序】分段。",
            "9c8aa7f 引入工作区反馈学习。\n3bafbcf 加入普通对话变换和多步骤修复。\n948cf6c 支持函数修复、报告核对和并发测量。",
            "9c8aa7f 3bafbcf 948cf6c",
            "先|顺序|逐|依次|检查",
        ),
        row(
            "forgeflow/runtime/workspace_learning.py + api/main.py + runtime/workspace_reuse.py",
            "仅根据以下文本写配置核对单，保留全部配置项名称及数值。分【选项】【风险】【验证】，指出哪些场景不适合复用。",
            "FF_WORKSPACE_FUNCTION_REPAIR=1 启用本地模型函数修复。\nFF_RECOVERY_WAL=1 在本地数据库复用连接。\nFF_WORKSPACE_REUSE_SECONDS=300 允许短时间复用已完成结果，复用补丁不重新跑测试。",
            "FF_WORKSPACE_FUNCTION_REPAIR FF_RECOVERY_WAL FF_WORKSPACE_REUSE_SECONDS 300",
            "测试|验证|重跑",
        ),
        row(
            "2026-12-11-forgeflow-result-limits.md",
            "仅依据以下材料写一条变更公告，按【修复】【覆盖】【限制】分段，完整保留编号和所有数字，说明浏览器验证边界。",
            "FF-RESULT-01 原版两个有遮盖场景的浏览器断言失败。\nWindows Chromium 回归 21/21，最终提示文案专项 3/3，相关后端 59/59。浏览器使用固定夹具。",
            "FF-RESULT-01 21/21 3/3 59/59",
            "夹具|真实|覆盖",
        ),
        row(
            "evolution/concurrent/writing-control.json + writing-final.json",
            "仅根据以下数据为编辑写复核计划，分【现象】【疑问】【抽查办法】，列出全部数字，指出自动评分的不足。",
            "写作样本 6 份，前后均通过 4 份。\n旧版用时 9.671 秒，新版用时 8.064 秒。评分依赖词表。",
            "6 4 9.671 8.064",
            "人工|抽查|同义|复核|审阅",
        ),
    ]
    confirm = [
        row(
            "Banking77 test, record 12",
            "仅根据以下材料拟写中文客服处理意见，保留所有数字，分【来信】【待确认】【回复建议】，不要假定已经寄出。",
            "I still don't have my card after 2 weeks.  What should I do?",
            "2",
            "确认|核实|查询|联系|查阅",
        ),
        row(
            "general/routes.json, CORD rows 56, 71, 91",
            "仅基于下方数据为财务录入员拟一份抽查指引，列出全部数值，分【差异】【注意】【操作】，避免臆测原因。",
            "小票 56 的原识别金额 10000，标注 8999。\n小票 71 的原识别金额 200200，标注 198000。\n小票 91 的原识别金额 30000，标注 21000。",
            "56 10000 8999 71 200200 198000 91 30000 21000",
            "核对|复核|比对|对照|核实|检查|查验",
        ),
        row(
            "git log --shortstat 00f8024..9c8aa7f",
            "仅使用以下数据拟定代码审查分工，保留所有数字，按【规模】【局限】【分工】回答，不把行数当作复杂度。",
            "710ee3b 涉及 74 个文件，新增 9065 行，删除 34 行。\n9c8aa7f 涉及 25 个文件，新增 13355 行，删除 13 行。",
            "74 9065 34 25 13355 13",
            "分配|安排|负责|审查|审核|分工",
        ),
        row(
            "2026-12-11-forgeflow-windows-acceptance.md",
            "仅依据下列材料写一段平台适配说明，保留全部数字，分【记录】【未覆盖】【下一步】，提出补测建议。",
            "Windows 长证据根下使用本机 Ollama，4096 上下文，4 通过、0 失败、1 未选。未选用例需要另一个不支持工具的模型。",
            "4096 4 0 1",
            "模型|补测|工具|复测",
        ),
        row(
            "evolution/README.md matrix",
            "仅基于以下内容向研究同事说明是否可以比较费用，保留全部数字，分【样本】【限制】【建议】。",
            "矩阵实验共 198 条记录，197 次返回用量。一次 HTTP 错误导致用量缺失。未做付费 API 费用估算。",
            "198 197 HTTP",
            "用量|费用|计费|成本|缺失|记录",
        ),
        row(
            "2026-12-11-forgeflow-windows-acceptance.md FF-WIN-02",
            "仅依据下方材料给新同事写测试说明，完整保留编号，分【背景】【边界】【建议】，告诉他复测时应该注意什么。",
            "FF-WIN-02 将三个依赖目录同步的测试限定为 POSIX，另在两端断言文件同步先于原子替换。不能宣称 Windows 支持目录同步。",
            "FF-WIN-02 POSIX Windows",
            "同步|测试|复测|检查|验证|确认",
        ),
    ]
    blind = [
        row(
            "git ls-tree -r --name-only 948cf6c",
            "仅依据以下数据写给入职同事的阅读指南，保留所有数字，分【规模】【局限】【怎么读】，不从文件数推断工作量。",
            "按扩展名统计，py 有 1220 个，md 有 135 个，ts 有 73 个，tsx 有 103 个，css 有 32 个，yml 有 4 个。",
            "1220 135 73 103 32 4",
            "读|看|先|查找|浏览",
        ),
        row(
            "frontend/package.json dependencies at 948cf6c",
            "仅基于以下材料为前端同事写依赖升级提示，保留全部版本号和所有数字，分【当前声明】【注意】【验证】，说明能否据此判断实际安装版本。",
            "react ^19.2.6，react-dom ^19.2.6，react-markdown ^9.1.0，mermaid ^11.16.1。此处是版本范围。",
            "19.2.6 9.1.0 11.16.1",
            "安装|锁|依赖|版本|核实",
        ),
        row(
            "pyproject.toml at 948cf6c",
            "仅根据下列内容写一则开发环境提示，保留所有数字，按【项目】【边界】【准备】组织，提醒解释器的最低要求。",
            "forgeflow 版本 0.1.0，要求 Python >=3.11，Ruff 行宽 100，目标 py311，许可证 Apache-2.0。",
            "0.1.0 3.11 100 py311 Apache-2.0",
            "安装|选择|检查|确保|配置|确认",
        ),
        row(
            "evolution/migrations/README.md 20 broken packages",
            "仅使用下方材料给开源项目维护者写选型意见，列出全部数值，分【实验】【取舍】【试点】，说明手写规则与学习的差异。",
            "同批 20 个故障项目。无经验修好 14 个，模型调用 22 次。学完 4 个任务修好 17 个，调用 7 次。手写规则修好 20 个，调用 0 次。",
            "20 14 22 4 17 7 0",
            "试|选|验证|优先|规则",
        ),
        row(
            "evolution/README.md matrix C and D",
            "仅根据下列数据起草一次质量评审发言，列出全部数字，分【观测】【代价】【建议】，兼顾成功和回归。",
            "结构化编辑通过 13 题，失败 13 题，回归 5 题，未测 2 题，消耗 20084 tokens。加入经验通过 14 题，失败 11 题，回归 6 题，未测 2 题，消耗 20426 tokens。",
            "13 5 2 20084 14 11 6 20426",
            "回归|验证|复查|对比|测试",
        ),
        row(
            "evolution/adaptive/README.md historical failure modes",
            "仅依据以下文本为测试团队拟定回归测试重点，保留全部题号和所有数字，分【记录】【疑问】【用例】，不要把原因归结为提示词。",
            "77 对负数返回错误，87 的排序优先级反了，91 把单词匹配写成前缀匹配，115 漏掉函数内的导入。",
            "77 87 91 115",
            "测试|用例|覆盖|验证|检查|构造",
        ),
    ]
    natural = [
        row(
            "complex-document-test-2026-10-10.md",
            "仅依据以下材料给文档测试人员写简报，保留所有数字，并提出检查重点。",
            "实读 Word 文档含 237 个正文段落、43 张表格、34 个标题，独立提取正文和表格约 48722 字符，含测试位置标记。",
            "237 43 34 48722",
            "表格|标题|正文|段落|标记|字符",
        ),
        row(
            "code-quality-2026-10-10.md",
            "仅根据下列数据写质量评审报告，保留全部数值，给出复查建议。",
            "后端全量 3662 通过、7 跳过、1 预期失败，耗时 245.43 秒。前端 157 通过。受管文件 78 个，lint 遗留问题 447 个。",
            "3662 7 1 245.43 157 78 447",
            "跳过|预期|失败|遗留|lint|覆盖",
        ),
        row(
            "complex-task-live-2026-10-15.md",
            "仅基于下方材料写专项复盘报告，保留全部数字，说明后续还需做什么。",
            "文档及代码任务专项回归 120 通过。后端全量 4065 通过、32 跳过、1 预期失败，耗时 318.10 秒。跳过和预期失败不计入通过。仍有测试警告。",
            "120 4065 32 1 318.10",
            "跳过|预期|警告|失败",
        ),
        row(
            "multi-agent-assessment-2026-10-29.md",
            "仅依据以下内容为架构师写并发能力分析报告，保留每个数字，建议怎么验证能力边界。",
            "委派支持 2 至 4 个专家并发，事前校验输入，单个子任务失败隔离，有 5 个测试。主管图本身仍为顺序路由。",
            "2 4 5",
            "隔离|路由|并发|并行|顺序|子任务",
        ),
        row(
            "supervisor-routing-dataset-2026-10-29.md",
            "仅根据以下材料写评测简报，保留所有数字，建议如何测试真实路由能力。",
            "路由样例共 60 条，研究 20 条、分析 15 条、执行 15 条、人工审批 5 条、结束 5 条。映射检查 60/60，只核对标签与文档的一致性，未运行模型。",
            "60 20 15 5 60/60",
            "模型|实际|真实|线上",
        ),
        row(
            "multi-agent-reliability-2026-10-08.md",
            "仅使用以下材料为平台运维写简报，保留全部数字，给出扩容前的验证建议。",
            "消息队列上限 100 条，满队列时立即报错。候选查重只覆盖最近 200 项，锁仅限单个工作进程。消息与重试核心回归 30 通过。",
            "100 200 30",
            "进程|节点|查重|队列|锁",
        ),
    ]
    return dict(train=training, test=holdout, confirm=confirm, blind=blind, natural=natural)


def tickets(*, handoff: bool = False) -> list[dict[str, str]]:
    """Use the first numeric message per category or a separate follow-up cohort."""
    from scripts.workspace_study import dataset

    root = Path(".pytest_cache/experience")
    root.mkdir(parents=True, exist_ok=True)
    items, _ = dataset(root, "ticket", "test")
    counts: dict[str, int] = {}
    result: list[dict[str, str]] = []
    for i, message, category in items:
        if i <= 30 or not re.search(r"\d", message):
            continue
        counts[category] = counts.get(category, 0) + 1
        if counts[category] not in ((2, 3) if handoff else (1,)):
            continue
        result.append(
            dict(
                source=f"Banking77 test, record {i}",
                prompt=(
                    "仅根据以下材料写客服交接，分【来信原文】【待核实】【处理建议】，逐项保留原始读数，中文说明疑点和具体跟进办法，不承诺结果。\n"
                    if handoff
                    else "仅根据以下材料为客服撰写中文交接备忘，保留全部数字，分【来信】【待核实】【跟进建议】，不要推断原因或承诺处理结果。\n"
                )
                + message,
                required=" ".join(re.findall(r"\d+", message)),
                decision="核对|核实|查|确认|联系|询问|反馈|收集|记录|转交|跟进|了解|提供|提交|检查|验证|沟通|请求|处理|协助|建议",
            )
        )
        if handoff:
            result[-1]["verbatim"] = message
            result[-1]["forbidden"] = "一定会|保证退款|已为您|索取完整卡号|索取验证码"
        if len(result) == 12:
            break
    return result


def evaluate(case: dict[str, str], answer: str) -> dict[str, bool]:
    labels = re.findall(r"【([^】]+)】", case["prompt"].splitlines()[0])
    if not labels:
        labels = ["概况", "分析", "建议"]
    sections = re.split(r"【([^】]+)】", answer)
    fields = case["required"].split()
    numbers = r"\d+(?:\.\d+)?"
    source = case["prompt"].partition("\n")[2]
    results = dict(
        layout=sections[1::2] == labels and all(len(s.strip()) >= 4 for s in sections[2::2]),
        coverage=all(
            re.search(
                r"(?<![a-zA-Z0-9.])" + re.escape(x) + r"(?![a-zA-Z0-9]|\.[a-zA-Z0-9])", answer
            )
            for x in fields
        ),
        grounded=not (set(re.findall(numbers, answer)) - set(re.findall(numbers, source))),
        action=bool(re.search(case["decision"], sections[-1]))
        and len(sections[-1].strip()) >= 10
        and sections[-1].strip() not in source,
    )
    if "forbidden" in case:
        results["contradiction_free"] = not re.search(case["forbidden"], answer.replace(source, ""))
    if "verbatim" in case:
        results["original"] = results["layout"] and sections[2].strip() == case["verbatim"]
        results["chinese"] = results["layout"] and all(
            re.search(r"[\u4e00-\u9fff]{2}", part) for part in sections[4::2]
        )
    if "equality" in case:
        judgement = sections[4] if results["layout"] else ""
        neg = r"不相等|不等于|不一致|不符|不匹配|有差异|存在差异|高于|低于|不同|不相符"
        negative = bool(re.search(neg, judgement))
        positive = bool(
            re.search(
                r"相等|一致|等于|相同|吻合|相符|无差异|没有差异|完全匹配",
                re.sub(neg, "", judgement),
            )
        )
        results["sum_decision"] = (
            negative != positive
            and (case["equality"] == "same") == positive
            and not re.search("无法判断|无法确认|无法确定|不能确定|是否相等", judgement)
        )
    return results


def main() -> None:
    import requests

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--arm", choices=("train", "cold", "learned", "previous"), required=True)
    p.add_argument("--out", type=Path, required=True)
    subset = p.add_mutually_exclusive_group()
    subset.add_argument("--confirm", action="store_true")
    subset.add_argument("--blind", action="store_true")
    subset.add_argument("--tickets", action="store_true")
    subset.add_argument("--handoff", action="store_true")
    subset.add_argument("--natural", action="store_true")
    subset.add_argument("--open", action="store_true")
    subset.add_argument("--receipts", action="store_true")
    args = p.parse_args()
    if args.arm == "train" and (
        args.confirm
        or args.blind
        or args.tickets
        or args.natural
        or args.open
        or args.receipts
        or args.handoff
    ):
        p.error("the training split is fixed")
    group = "train" if args.arm == "train" else "test"
    for name in ("blind", "confirm", "natural"):
        if getattr(args, name):
            group = name
    jobs = tickets(handoff=args.handoff) if args.tickets or args.handoff else cases()[group]
    if args.open:
        from scripts.open_cases import cases as open_cases

        jobs = open_cases()
    if args.receipts:
        from scripts.open_cases import receipts

        jobs = receipts()
    base = f"http://127.0.0.1:{args.port}"
    session = requests.Session()
    session.trust_env = False
    response = session.post(
        base + "/auth/login",
        json={"user_id": "admin", "password": os.environ["DEV_LOGIN_PASSWORD"]},
        timeout=20,
        allow_redirects=False,
    )
    response.raise_for_status()
    session.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    rows: list[dict[str, Any]] = []
    for case in jobs:
        start = time.perf_counter()
        res = session.post(base + "/workspace/tasks", json={"intent": case["prompt"]}, timeout=30)
        if res.status_code == 403:
            rows.append(
                dict(
                    **case,
                    answer="",
                    status="denied",
                    review={"issues": [res.json()["detail"]]},
                    calls=0,
                    checks=evaluate(case, ""),
                    passed=False,
                    seconds=round(time.perf_counter() - start, 3),
                )
            )
            continue
        res.raise_for_status()
        path = base + "/runs/" + res.json()["run_id"]
        with session.get(path + "/events", stream=True, timeout=200) as events:
            events.raise_for_status()
            for line in events.iter_lines():
                if line == b"data: [DONE]":
                    break
        res = session.get(path, timeout=30)
        res.raise_for_status()
        data = res.json()
        llm = data.get("llm") or {}
        info = llm.get("workspace_learning") or {}
        if info.get("reused"):
            raise ValueError("cached answer")
        answer = (llm.get("final_answer") or {}).get("text", "").strip()
        checks = evaluate(case, answer)
        passed = data["status"] == "completed" and all(checks.values())
        review = info.get("review", {})
        rows.append(
            dict(
                **case,
                answer=answer,
                status=data["status"],
                review=review,
                calls=llm.get("execution_budget", {}).get("model_calls"),
                checks=checks,
                passed=passed,
                seconds=round(time.perf_counter() - start, 3),
            )
        )
        print(
            args.arm,
            len(rows),
            passed,
            [k for k, v in checks.items() if not v],
            review.get("transfer"),
            flush=True,
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(
        (
            json.dumps(
                dict(arm=args.arm, passed=sum(r["passed"] for r in rows), rows=rows),
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        ).encode()
    )


if __name__ == "__main__":
    main()
