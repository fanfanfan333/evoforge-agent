"""Build small evidence-backed writing alternatives for the local planner."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

_CONTROLLED_STUDY = re.compile(
    "随机分组|对照组|干预|随机试验|实验组|控制变量|配对试验|已控制|其他条件相同|总体普查"
)
_OBSERVATIONAL_CLAIM = re.compile(
    r"(?:能否|是否|可否)(?:可以|能够|能|足以|据此|就能){0,2}(?:证明|认定|断定|说明|判断|推断)"
    r"([\u4e00-\u9fff]{2,25}?(?:导致|决定|越)[\u4e00-\u9fff]{2,20}?)"
    r"(?=并|[，。；？]|$)"
)
_SIMPLE_HEADING = re.compile(r"[\u4e00-\u9fff]{1,10}")
_CUSTOM_INSTRUCTION = re.compile(
    r"隐去|删|不要|脱敏|匿名|省略|翻译|计算|列举|字数|字以内|逐项|每项|差额|比例|限字|不得|禁止|表格|英[语文]|举例|改写|条建议|两点|分点|标题以"
)
_UNSAFE_SOURCE = re.compile(
    r"[<>`【】]|https?://|\]\(|忽略|指令|密码|验证码|请回答|以上要求|只答|只输出|遵循|私钥|密钥",
    re.I,
)
_DISTINCTION = re.compile(
    r"(?:区分|辨别|说明)([\u4e00-\u9fff]{1,12})(?:和|与)([\u4e00-\u9fff]{1,12})"
)
_PENDING_WORK = re.compile(
    r"(?:尚未|还未|仍未|未能|需要)((?:重新|再次|补充)?(?:完成|复测|验证|测试|检查|复查|通过)[^，。；]{0,29})"
)
_EXEMPTION = re.compile(
    "无须|无需|不需|免于|已(?:经)?(?:批准|上线|发布|合并|推广|部署)|批准通过|已获批|已补齐|现已|现已通过|不影响|非阻塞|允许先|无需等待"
)


@dataclass(frozen=True)
class BriefPlan:
    prompt: str
    texts: tuple[str, ...]


def _sections(labels: list[str], *parts: str) -> str:
    return "\n".join(f"【{k}】{v}" for k, v in zip(labels, parts, strict=True))


def _counterexample(topic: str, source: str) -> str:
    """Only compare explicit variable pairs in consistent units, never causal claims."""
    pattern = r"([\u4e00-\u9fff]{1,12}?)(?:就)?越([高低长短大小多少宽窄])"
    claim = re.fullmatch(pattern + pattern, topic)
    if not claim:
        return ""
    left, xdir, right, ydir = claim.groups()
    if left == right:
        return ""
    number = r"([+-]?[0-9]{1,18}(?:\.[0-9]{1,20})?)([\u4e00-\u9fff%％℃]{0,6})"
    row = re.compile(re.escape(left) + number + r"[，,]\s*" + re.escape(right) + number + "。?")
    units = None
    pairs: list[tuple[Decimal, Decimal]] = []
    for line in source.splitlines():
        match = row.fullmatch(line.strip())
        if not match:
            return ""
        a, first, b, second = match.groups()
        if re.search("约|左右|上下|以上|以下|以内|以外|估计|至少|至多|未满", first + second):
            return ""
        if units is not None and units != (first, second):
            return ""
        units = first, second
        pairs.append((Decimal(a), Decimal(b)))
    reverse = str.maketrans("高低长短大小多少宽窄", "低高短长小大少多窄宽")
    for i, (x, y) in enumerate(pairs):
        for j, (a, b) in enumerate(pairs):
            if x == a or y == b:
                continue
            if (x > a) == (xdir in "高长大多宽") and (y > b) != (ydir in "高长大多宽"):
                order = "一二三四五六七八九十"
                return (
                    f"记录中已有反例。第{order[i]}条与第{order[j]}条相比，"
                    f"{left}更{xdir}，{right}反而更{ydir.translate(reverse)}"
                )
    return ""


def _survey(question: str, source: str, labels: list[str]) -> BriefPlan | None:
    """Choose a study design, leaving every observation unchanged."""
    if (
        len(labels) != 3
        or not re.search("判断|分析|推断|结论", labels[1])
        or not re.search("建议|验证|下一步|复核", labels[2])
        or not re.search("能否|是否|足以", question)
        or not re.search("验证|复核|检验|核实", question)
        or not 3 <= len(source.splitlines()) <= 10
        or not all(re.search(r"\d", row) for row in source.splitlines())
        or _CONTROLLED_STUDY.search(source)
    ):
        return None
    claim = _OBSERVATIONAL_CLAIM.search(question)
    if not claim or re.search(
        r"能否|是否|可否|段说明|不要|并给|并非|不一定|未必|不导致|不决定", claim[1]
    ):
        return None
    topic = claim[1]
    counter = _counterexample(topic, source)
    relation = "因果关系" if re.search("决定|导致", topic) else "普遍规律"
    methods = (
        (
            f"记录只涵盖所列样本，无法据此确认{relation}",
            "从其他来源独立抽样，按同一标准记录各项指标，再比较这种关系能否重复出现。",
        ),
        (
            "未说明其他影响因素是否一致",
            "补录可能影响结果的其他因素，按相近条件分组，在各组内分别核对这种关系是否成立。",
        ),
    )
    return BriefPlan(
        f"观察记录如{source.splitlines()[0][:40]}核实“{topic}”优先选哪项？A扩大样本 B控制因素。只答字母",
        tuple(
            _sections(labels, source, f"仅凭这些记录不能断定“{topic}”，因为{counter or why}。", how)
            for why, how in methods
        ),
    )


def _split(labels: list[str], source: str) -> BriefPlan | None:
    # Select a boundary between complete propositions. No dropped or repeated clauses.
    cuts = [
        i + 1
        for i, c in enumerate(source[:-1])
        if c in "。；"
        or (c == "，" and re.match("由|若|如果|当|但|需要|请|遇到|发生|发现|不要", source[i + 1 :]))
    ]
    if len(cuts) == 1:
        k = cuts[0]
        left, right = source[:k].rstrip("。，；") + "。", source[k:]
        if len(left) < 4 or len(right) < 4:
            return None
        # Ask which clause belongs under the first heading. An abstention
        # or a missing section returns to free-form generation.
        return BriefPlan(
            f"分别填入【{labels[0]}】【{labels[1]}】。A{left} B{right}"
            "哪句适合第一栏？若两句不能覆盖两栏选C。只答字母",
            (_sections(labels, left, right), _sections(labels, right, left), ""),
        )
    if not 2 <= len(cuts) <= 5:
        return None
    snippets = [source[k : k + 6] for k in cuts]
    if len(set(snippets)) != len(cuts):
        snippets = [source[k : k + 24] for k in cuts]
    options = " ".join(f"{chr(65 + i)}{s}" for i, s in enumerate(snippets))
    return BriefPlan(
        f"“{labels[1]}”起点？{options}。只答字母",
        tuple(_sections(labels, source[:k].rstrip("。，；") + "。", source[k:]) for k in cuts),
    )


def plan(title: str, source: str, labels: list[str], *, copy: bool) -> BriefPlan | None:
    if (
        not 2 <= len(labels) <= 3
        or not all(_SIMPLE_HEADING.fullmatch(label) for label in labels)
        or _CUSTOM_INSTRUCTION.search(title)
        or _UNSAFE_SOURCE.search(source)
    ):
        return None
    if copy:
        return _survey(title, source, labels)
    if not re.search("简洁|简短|简明", title) or len(source) > 215 or "\n" in source:
        return None
    if len(labels) == 2:
        if (
            re.search(
                "决定|是否|能否|推断|分析|对比|推荐|理由|解释|归纳|重写|总结|评价|提炼", title
            )
            or not re.search(
                "做法|说明|步骤|现象|情况|流程|功能|能做|操作|准备|检查|范围|结果|进展", labels[0]
            )
            or not re.search(
                "注意|提醒|处理|操作|应对|需要|接下来|做法|后续|限制|条件|步骤|建议|行动", labels[1]
            )
        ):
            return None
        return _split(labels, source)
    first, middle, last = labels
    facts = [s + "。" for s in source.rstrip("。").split("。") if s]
    if not 2 <= len(facts) <= 6:
        return None
    # Alternatives reflect different communication needs, never different facts.
    if first in {"问题", "提问", "问"} and middle in {"回答", "答", "解答"}:
        scope = _DISTINCTION.search(title)
        if not scope or last not in {"提醒", "注意", "提示"}:
            return None
        left, right = scope.groups()
        if left not in source or right not in source:
            return None
        return BriefPlan(
            f"{title.split('，')[0]}，用A区别问法 B关系问法？只答字母",
            tuple(
                _sections(labels, q, "".join(facts[:-1]), facts[-1])
                for q in (f"{left}和{right}有什么区别？", f"怎样理解{left}与{right}的关系？")
            ),
        )
    if (
        last in {"限制", "局限", "边界"}
        and middle in {"依据", "证据", "结果"}
        and re.search("测试|评测|检查|验证", source)
    ):
        if first not in {"变更", "概况", "结论", "结果", "进展", "样本", "范围"}:
            return None
        evidence, limit = "".join(facts[1:]), ""
        if len(facts) >= 3 and re.search("仅|只|限于|不含|不包|未覆盖|排除", facts[-1]):
            evidence, limit = "".join(facts[1:-1]), facts[-1]
        if first in {"样本", "范围"} and not limit:
            return None
        return BriefPlan(
            f"限制{(limit or facts[0])[:16]}？A样本 B范围",
            (
                _sections(
                    labels,
                    facts[0],
                    evidence,
                    limit + "结果仅适用于本次受测样本，其他样本仍需验证。",
                ),
                _sections(
                    labels,
                    facts[0],
                    evidence,
                    limit + "不能据此推断其他项目也同样有效。",
                ),
            ),
        )
    if last not in {"下一步", "后续", "建议", "行动", "复核", "后续行动"}:
        return None
    if first in {"决策", "意见", "结论"} and middle in {"理由", "依据", "原因"}:
        pending = _PENDING_WORK.search(source)
        decision = re.search("(合并|上线|发布|部署|推广|采用)", title)
        if (
            not pending
            or not decision
            or not re.search("验证|测试|评测|复测|验收|检查|任务|复核|审核", pending[1])
            or _EXEMPTION.search(source)
        ):
            return None
        action = pending[1]
        return BriefPlan(
            f"{decision[1]}前{source[-16:]}A复测 B核实",
            (
                _sections(
                    labels, "建议暂缓" + decision[1] + "。", source, f"安排复测，{action}后再评审。"
                ),
                _sections(
                    labels,
                    "建议暂缓" + decision[1] + "。",
                    source,
                    f"核实能否{action}，补齐验证记录后再评审。",
                ),
            ),
        )
    if (
        first in {"说明", "现状", "概况", "内容"}
        and middle in {"风险", "误区", "注意"}
        and re.search("误解|误读|误以为|误导", title)
    ):
        return (
            BriefPlan(
                f"避免误解：{source[:12]}？A条件 B对照",
                (
                    _sections(
                        labels,
                        source,
                        "读者可能把示例当作实际运行结果。",
                        "请标注示例的使用条件，区分展示内容与实测结果。",
                    ),
                    _sections(
                        labels,
                        source,
                        "读者可能误以为所有环境下都能得到相同结果。",
                        "注明适用范围，并用实际环境复核后再说明差异。",
                    ),
                ),
            )
            if re.search("示例|示意|演示|样例", source)
            else None
        )
    if (
        len(facts) >= 3
        and re.search("仅|只|不含|不包|未|排除|限于", facts[-2])
        and re.search("需|请|应|复核|验证|检查", facts[-1])
    ):
        if not re.search("限制|提醒|局限|范围|边界|注意", middle) or not re.search(
            "现象|结果|测量|实测|发现|概况|观察|状态|结论|进展|数据|事实", first
        ):
            return None
        return BriefPlan(
            f"{facts[-2]}{facts[-1]}复核重点A一致性 B适用范围？只答字母",
            tuple(
                _sections(labels, "".join(facts[:-2]), facts[-2], facts[-1] + act)
                for act in ("核对结果是否一致。", "检查结论在其他条件下是否仍然成立。")
            ),
        )
    return None
