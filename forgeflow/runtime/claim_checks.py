"""Conservative checks on conclusions, separate from copying the evidence."""

from __future__ import annotations

import re
from collections import defaultdict

OUTCOME = r"通过|成功|失败|回归|跳过|未测|答对|合格|完成|修复|修好|正确|错误|达标|未选"
AGE = re.compile(r"\d+\s*(?:岁|[- ]?years?[- ]old\b)", re.I)
COUNT = re.compile(
    rf"(?<![未不没])({OUTCOME})(?:数|数量)?\s*(\d+)\s*(?:题|个|例|份|项|条|次|人|件|笔|单|张)(?![\d.])"
    rf"|(?<![\d.])(\d+)\s*(?:题|个|例|份|项|条|次|人|件|笔|单|张)?\s*({OUTCOME})(?!率|\s*\d)"
)
TIED = re.compile(
    r"(?:都|均|同为|各自|两者|一样|相同|持平)(?:为|是|有)?\s*(?:通过|答对|完成|成功|达标|正确|合格|修复|修好)\s*\d+"
)
LIMIT = re.compile(
    r"未(?:经|做|运行|完成|测试|覆盖|上线|验证|实测|启用)|仅(?:限|在|做|验证)|模拟|夹具|样例|抽样|回放|草稿|待审|mock",
    re.I,
)

GUIDANCE = {
    "count": "逐个核对指标所属对象。通过、失败、跳过和总数不可替换，不能把部分结果说成全部。",
    "attribution": "相同成绩不能证明某种方法有额外贡献。明确说明现有对照不能区分的因素。",
    "scope": "说明未测范围，不能把局部验证说成已上线、已核准或覆盖全部场景。",
    "cost": "调用量或耗时不等于总成本，不能据此断言免费。",
    "precision": "原始数据由系统引用，避免自行换算数字或比例。",
    "threshold": "没有验收门槛时仅说明观测结果，不能声称性能已达标或耗时可接受。",
    "diagnosis": "现象不能直接确定根因。只描述证据支持的范围，其他解释改为待核实的问题。",
    "identity": "年龄和称谓不能单独确定身份类别或资格。仅列出已知信息和待核实条件。",
}


def counts(text: str) -> dict[str, set[int]]:
    values: dict[str, set[int]] = defaultdict(set)
    for m in COUNT.finditer(text):
        values[m[1] or m[4]].add(int(m[2] or m[3]))
    return dict(values)


def paired_counts(source: str) -> dict[str, str]:
    """Each side must name the same count and unit exactly once."""
    halves = re.split(
        r"[。；\n]\s*(?=加入|引入|改后|随后|新版|新方案|调整后|有历史|学习后)", source
    )
    if len(halves) != 2:
        return {}
    facts: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    for side, half in enumerate(halves):
        for match in re.finditer(rf"(?<![未没不])({OUTCOME})\s*(\d+)\s*([条题个项例份])", half):
            facts[match[1], match[3]].append((side, int(match[2])))
    changes = {}
    for (name, _), values in facts.items():
        if [side for side, _ in values] == [0, 1] and sum(k[0] == name for k in facts) == 1:
            a, b = values[0][1], values[1][1]
            changes[name] = "增加" if b > a else "减少" if b < a else "持平"
    return changes


def risks(source: str) -> set[str]:
    result = set()
    if AGE.search(source):
        result.add("identity")
    if counts(source):
        result.add("count")
    if TIED.search(source) or re.search("对照|相同|对比|排序|基线|前后|均为", source):
        result.add("attribution")
    if LIMIT.search(source):
        result.add("scope")
    if re.search("耗时|调用|用量|tokens?|费用", source, re.I):
        result.add("cost")
    if re.search(r"\d", source):
        result.add("precision")
    if re.search("耗时|延迟|用时|速度|通过率", source):
        result.add("threshold")
    if re.search("失败|缺失|警告|未测|回归|异常|错误|丢失", source):
        result.add("diagnosis")
    return result


def conflicts(source: str, answer: str) -> set[str]:
    """Check assertions, excluding verbatim quotes and explicitly negated conclusions."""
    answer = answer.replace(source.strip(), "") if source.strip() else answer
    expected = counts(source)
    trends = paired_counts(source)
    shared_sample = re.search(
        r"(?:总共|共|样本|试验|测试|样例)\s*\d+\s*(?:条|例|题|项|个)[，。；]\s*(?:原版|旧版|之前|首轮)",
        source,
    ) and not re.search(r"(?:原版|旧版|新版|之后|次轮)\s*(?:测试|共|有)?\s*\d+", source)
    errors = set()
    if (
        AGE.search(source)
        and not re.search(r"未成年|已成年|\bminor\b|\badult\b|未满|法定年龄", source, re.I)
        and re.search(r"未成年人?|已成年|属于成年人|已达法定", answer)
    ):
        errors.add("identity")
    # Keep the subject and the causal assertion together even across a comma.
    # A later caveat in the same sentence need not negate that assertion.
    if not re.search("导致|造成|引起|根因|因为|因而|致使", source):
        for match in re.finditer(
            r"(?:上限|阈值|超时|警告|异常|缺失|跳过|回归|失败|不足)[，, ]*(?:直接|从而)?(?:导致|造成|致使)",
            answer,
        ):
            prefix = re.split(r"[，,。！？；\n]", answer[: match.start()])[-1]
            if not re.search(
                "可能|或许|推测|假设|假如|若|排查|是否|确认|并非|不代表|不能|无法|检查|避免", prefix
            ):
                errors.add("diagnosis")
    if re.search(r"基线.{0,10}\d|(?:调整|教学|变更|修复|上线)前.{0,10}\d", source) and re.search(
        r"(?:未提供|没有提供|未给出|缺少)(?:对照组或)?基线数据", answer
    ):
        errors.add("scope")
    # Bind each named subject to its own count, not merely the union of numbers.
    subjects = re.compile(
        rf"(?:^|[，。；\n：】])\s*([\w ]{{1,20}}?)\s*({OUTCOME})\s*(\d+)\s*([题个例份项条次人件笔单张])"
    )

    def bindings(text: str) -> dict[tuple[str, str, str], set[str]]:
        result: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        for who, what, value, unit in subjects.findall(text):
            result[who.replace(" ", ""), what, unit].add(value)
        return result

    original = bindings(source)
    for key, observed in bindings(answer).items():
        if key in original and observed - original[key]:
            errors.add("count")
    if (
        any(min(expected.get(k, {0})) > 0 for k in ("失败", "跳过", "未测"))
        and any(
            int(n) in expected.get("通过", set())
            for n in re.findall(r"(?:共执行|总共测试|执行总数为|测试总数为)\s*(\d+)", answer)
        )
        and not re.search("共执行|总共测试|执行总数|测试总数", source)
    ):
        errors.add("count")
    for label, values in counts(answer).items():
        if label in expected and not values <= expected[label]:
            errors.add("count")
    for clause in re.split(r"[。；，！？\n]", answer):
        if not clause.strip() or re.search(
            "并非|不代表|不能|不等于|不表示|无法|不足以|难以|未能证明|不可|尚未|不应|未必|是否|假如|假设",
            clause,
        ):
            continue
        if clause.strip() in source:
            continue
        for label, trend in trends.items():
            opposite = {
                "增加": "下降|减少|持平|无差异|相同|没有变化",
                "减少": "上升|增长|增加|持平|无差异|相同|没有变化",
                "持平": "上升|下降|增加|减少",
            }[trend]
            if re.search(
                label
                + (r"(?:率(?:上|方面)?)?" if shared_sample else "")
                + rf"(?:与(?:{OUTCOME})|和(?:{OUTCOME}))?(?:题量|数量|数|项数)?(?:均|都|有所)?(?:{opposite})",
                clause,
            ):
                errors.add("count")
        if not re.search(
            "目标|标准|要求|门槛|预期范围|可接受|达标|阈值|预算|SLA", source, re.I
        ) and re.search(
            "耗时.{0,8}可接受|性能.{0,5}达标|通过率.{0,5}达标|达到预期|符合预期|满足上线条件|满足性能要求",
            clause,
        ):
            errors.add("threshold")
        if (
            not re.search("已查明|根因|证实|定位到|确认为|结构性|系统性|根本性", source)
            and not re.search("可能|推测|假说|待查|排查|待核|需要|建议|检查|或许", clause)
            and re.search(
                "根源(?:在|不在)|根因(?:为|是)|(?:系统性|结构性|根本性)(?:问题|漏洞|盲区|缺陷|偏差|缺口|失效|断层)|已排除.{0,10}因素"
                "|与.{0,14}(?:环境|逻辑|配置|版本|变更|改动).{0,8}无关|未出现.{0,8}环境依赖"
                "|(?:表明|说明).{0,16}权限配置未覆盖|(?:达到|触发).{0,8}上限导致",
                clause,
            )
        ):
            errors.add("diagnosis")
        for label, values in expected.items():
            if min(values) > 0 and re.search(
                rf"(?:全(?:部|都)|所有.{{0,10}}|均|皆|都)(?:未能|未|没有|没能){label}|(?:零|无一|没有任何)(?:项|题|个|条|件|人)?{label}|{label}(?:数|数量)?为零",
                clause,
            ):
                errors.add("count")
        if any(
            min(expected.get(label, {0})) > 0 for label in ("失败", "未测", "跳过", "回归")
        ) and re.search(r"全部通过|全数通过|零失败|无一失败|全部成功|没有任何失败", clause):
            errors.add("count")
        if TIED.search(source) and re.search(
            r"显著贡献|稳定贡献|贡献显著|核心因素|主要原因|起到决定|显著(?:提升|提高|改善)|明显(?:更好|优于)|带来额外收益",
            clause,
        ):
            errors.add("attribution")
        if LIMIT.search(source) and re.search(
            r"已(?:经)?(?:全面|全部|正式)?(?:上线|获批|批准|覆盖全部|通过生产验证)|完整覆盖|覆盖完整|所有场景均|可以直接上线",
            clause,
        ):
            errors.add("scope")
        if re.search(r"零成本|完全免费|不产生成本|没有成本", clause) and not re.search(
            "零成本|免费|没有成本", source
        ):
            errors.add("cost")
    return errors
