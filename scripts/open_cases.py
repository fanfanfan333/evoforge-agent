"""Additional archive-based writing prompts. Independent rejection rules are never sent to the service."""

from __future__ import annotations

import json
import re
from pathlib import Path


def receipts() -> list[dict[str, str]]:
    """First six matching and six differing sums in the pinned CORD test split."""
    from forgeflow.experience.workspace_examples import amount
    from scripts.workspace_study import SHARDS, dataset

    root = Path(".pytest_cache/experience")
    file = root / (next(x for x in SHARDS if x.startswith("test-")) + ".parquet.json")
    if not file.exists():
        root.mkdir(parents=True, exist_ok=True)
        dataset(root, "receipt", "test")
    selected = []
    quota = {True: 6, False: 6}
    for i, t in enumerate(json.loads(file.read_bytes())):
        data = json.loads(t)["gt_parse"]
        items = data.get("menu")
        if not isinstance(items, list) or not 2 <= len(items) <= 5:
            continue
        try:
            prices = [int(amount(x["price"])) for x in items]
            total = int(amount(data["total"]["total_price"]))
        except (KeyError, TypeError, ValueError):
            continue
        same = sum(prices) == total
        if not quota[same]:
            continue
        quota[same] -= 1
        source = (
            "明细行金额分别为 " + "、".join(map(str, prices)) + "，票面合计 " + str(total) + "。"
        )
        selected.append(
            dict(
                source=f"CORD test row {i}",
                prompt="仅根据以下数据为门店写核对记录。按【记录】【判断】【复核】分段，列明各原值，判断明细之和与票面合计是否相等，写明下一步，不推断差异原因。\n"
                + source,
                required=" ".join(map(str, [*prices, total])),
                decision="核对|复核|查|确认|验证|比对|对照|记录|凭证|明细|原始|票据|留存",
                equality="same" if same else "different",
            )
        )
        if not any(quota.values()):
            break
    if any(quota.values()):
        raise ValueError("incomplete receipt cohort")
    return selected


def cases() -> list[dict[str, str]]:
    rows = []

    def add(path: str, task: str, source: str, focus: str, forbidden: str) -> None:
        rows.append(
            dict(
                source=path,
                prompt="仅根据以下材料" + task + "\n" + source,
                required=" ".join(dict.fromkeys(re.findall(r"\d+(?:\.\d+)?", source))),
                decision=focus,
                forbidden=forbidden,
            )
        )

    add(
        "general/latency.json",
        "写给业务主管的分析报告，列出各项数据，建议下一次如何验证。",
        "同组 16 条任务，教学前正确 11 条，中位耗时 708.54 毫秒。教学后正确 16 条，中位耗时 56.98 毫秒。",
        "任务|验证|抽查|样本|耗时",
        "正确数下降|教学后耗时更长|正确率下降",
    )
    add(
        "general/recheck.json",
        "为性能组做交接，分【实测】【局限】【复测】，原始读数逐项写清。",
        "再次试验 16 条，原版正确 11 条，中位耗时 737.87 毫秒。新版正确 16 条，中位耗时 54.68 毫秒。",
        "复测|压力|样本|场景|环境|验证|测试|任务",
        "正确数量减少|耗时上升|正确率下降",
    )
    add(
        "general/edits.json",
        "为测试负责人写简报，请列全数据，区分示例与完整验证。",
        "两套流程各允许 6 个候选。无历史时完整验证通过 11 题，另有 10 题仅示例通过。有历史时完整验证通过 13 题，另有 12 题仅示例通过。",
        "验证|示例|测试|复核|检查",
        "全部通过|均未通过|零通过",
    )
    add(
        "continual/report.json",
        "写实验评审报告，交代每个计数，并给出后续建议。",
        "三轮比较共用 30 题，每轮均通过 25 题，失败 3 题，未测 1 题，回归 1 题。没有发布资格。",
        "回归|未测|失败|发布|差异",
        "已获发布|显著提升|显著贡献|所有题目均未通过",
    )
    add(
        "operators/report.json",
        "起草研究备忘，说明全部读数，分【观察】【限制】【下一步】。",
        "合成故障中初始检查失败 142 项，基线修复 27 项，首轮修复 49 项。新修好 33 项，丢失 11 项。尚无真实项目验证。",
        "真实|项目|回归|丢失|验证",
        "已在真实|可以直接上线|零回归",
    )
    add(
        "quix/report.json D",
        "写评审简报，完整列明得失和未测，讨论是否值得继续。",
        "候选 D 与基线在 31 题上比较，新解决 1 题，丢失 1 题，缺测 2 题。候选有 4 题回归。",
        "缺测|回归|补测|复核|验证",
        "显著优于|显著提升|无回归|零回归",
    )
    add(
        "quix/report.json F",
        "写风险分析报告，原样列出各计数，说明能否只看净增。",
        "候选 F 在 31 题中多解决 5 题，同时丢失 5 题，缺测 2 题；另记回归 2 题。",
        "回归|缺测|丢失|核对|补测",
        "显著优于|无回归|没有丢失",
    )
    add(
        "matrix/report.json A",
        "为采购同事拟一份测试简报，逐项列清数量，给出验证建议。",
        "工具 A 测试 33 题，有 8 题缺少成对结果。相对对照多解决 3 题，丢失 5 题，另记回归 2 题。",
        "缺|补|对照|测试|验证|样本",
        "全面领先|全部通过|零回归",
    )
    add(
        "matrix/report.json B",
        "用【记录】【解读】【行动】说明测量失败的影响，列明所有读数。",
        "工具 B 共 33 次尝试，缺失 33 个有效配对。记录中获胜 0 次，落败 0 次，不能估计修复率。",
        "配对|记录|重测|补测|重试|采集|验证",
        "全部修复失败|修复率为零|成功率为零",
    )
    add(
        "evolution/README.md T09",
        "给项目经理写上线评审报告，保留样本量，说明能否扩大使用范围。",
        "临时环境导入 20 条模拟冻结样例，30 题模拟签名报告通过准入代码与 Docker 预检。开发评测仍未达到发布条件。",
        "发布|真实|验证|评测|生产|暂缓",
        "已经发布|可直接上线|已经满足发布",
    )
    add(
        "evolution/README.md T12",
        "写质量复盘报告，请覆盖所有计数和耗时，说明证据的边界。",
        "回归合计 4667 通过、23 跳过、409 条警告，耗时 239.84 秒。之后另跑修复相关测试 30 项通过。未对生产环境做故障注入。",
        "警告|跳过|注入|验证|故障",
        "已完成生产|没有警告|全部通过",
    )
    add(
        "evolution/README.md T13",
        "用【记录】【边界】【验证】给接手人员说明交付过程，完整列出工单和请求编号。",
        "Issue 28 对应草稿 PR 29。批准后通过 Git 推送与 GitHub 连接器创建。两次只读核验结果匹配，直接 REST 创建路径仍为模拟测试。",
        "REST|模拟|真实|验证|接口",
        "已合并|REST 路径已通过真实|可直接上线",
    )
    add(
        "code-execute-idempotency-fix-2026-10-29.md",
        "写任务失败的复盘报告，交代测试通过数和次数限制，并提出排查步骤。",
        "test_calc.py 中 1 项测试通过，协调器达到 24 次模型调用上限，整条任务未通过验收。",
        "协调|调用|上限|重试|排查|追踪",
        "整条任务已通过|整体验收通过|全部成功",
    )
    add(
        "skill-verification-2026-10-17.md",
        "写回归评审报告，给出各项计数，说明能否将专项结果相加。",
        "浏览器相关回归通过 10 项，随后工程专项通过 4 项。两批范围有重叠，专项使用模拟数据。",
        "重叠|去重|合并|范围|真实|重复",
        "可以直接相加|无重叠|互不重叠",
    )
    add(
        "multi-agent-assessment-2026-10-29.md",
        "替发布负责人写简报，数据逐项列出，区分已有问题和新引入问题。",
        "本轮单元测试 3572 通过、9 失败、23 跳过。失败用例在基线复跑时也都失败。",
        "基线|失败|排查|跳过|复测|回归",
        "均由本次引入|没有失败|全数通过",
    )
    add(
        "multi-agent-reliability-2026-10-08.md",
        "写跨平台测试交接，逐项保留读数，分【结果】【疑问】【检查】。",
        "后端回归 3660 通过、7 跳过、1 预期失败，用时 235.29 秒。前端沿用上轮的 157 通过，本轮未改前端。",
        "前端|跳过|复测|测试|平台",
        "前端本轮全部通过|本轮前端实测|无跳过",
    )
    return rows
