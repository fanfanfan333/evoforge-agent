"""Conservative comparisons of two matching measurements, without generated arithmetic."""

from __future__ import annotations

import re
from decimal import Decimal, localcontext

_QUALIFIED_MEASUREMENT = re.compile(
    r"[<>【】\x60%±]|https?://|忽略|指令|假设|未通过|不通过|估计|大约|至少|至多|超过|不到"
)
_CUSTOM_REPORT = re.compile(
    r"翻译|英文|公式|换算|原因|预测|百分比|比例|比率|字以内|不得引用|不引用|不要|严格|隐藏|匿名|脱敏|删去|改写|代码|根因|分别给出|分位数|置信区间|字数|推导"
)
_GROUP_SCORE = re.compile(
    r"(?:^|[。；\n])\s*([\w]{1,16})\s+(\d+)\s*([条个份题项例件人笔张])\s*(答对|通过|成功|合格)\s*(\d+)\s*\3"
)
_TIMED_VALUE = re.compile(r"(\d+(?:\.\d+)?)\s*(毫秒|秒|分钟|小时|ms|s)(?![a-zA-Z])")
_GROUP_LABEL = re.compile(r"([a-zA-Z\u4e00-\u9fff]{1,14}?)(?:用时|耗时|延迟|中位数|时间)\s*$")


def reconcile(title: str, body: str, headings: list[str]) -> str | None:
    """Check a homogeneous list against a declared total. Never infer a currency or the cause of a difference."""
    if (
        len(headings) != 3
        or headings[0] not in ("记录", "数据", "原值", "概况", "明细", "依据")
        or headings[1] not in ("判断", "结论", "分析", "核算", "对比")
        or headings[2] not in ("复核", "下一步", "建议", "行动", "检查")
        or not re.search("是否相等|是否一致|能否对上|是否相符", title)
        or re.search(
            "脱敏|匿名|隐藏|删去|换算|英文|比例|百分比|字以内|算式|差额|差值|不得引用", title
        )
    ):
        return None
    value = r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,8})?"
    match = re.fullmatch(
        r"[\u4e00-\u9fff]{0,8}(?:明细|分项|各项|读数|各批|各组|各行)(?:行|金额|数量|数值|用量|工时|行金额)?(?:分别)?(?:为|是|[:：])?\s*"
        rf"(?P<items>{value}(?:(?:[ \t]*[、;；][ \t]*|[ \t]+){value}){{1,31}})"
        rf"\s*[，。；\n]\s*[\u4e00-\u9fff]{{0,6}}(?:合计|总额|总计|总数|总量)(?:为|是|[:：])?\s*(?P<total>{value})[。.]?",
        body,
    )
    if match is None or re.search("不含|排除|约|估计|未计|不计|折扣|舍入|四舍五入", body):
        return None
    with localcontext() as context:
        context.prec = 40
        same = sum(map(Decimal, re.findall(value, match["items"]))) == Decimal(match["total"])
    decision = "逐项相加后与所列合计相等。" if same else "逐项相加后与所列合计不相等。"
    advice = (
        "核对原始记录是否有漏项或重复项，数值相符不能证明每项都正确。"
        if same
        else "按原始凭证逐项核对数值和汇总范围，核实差异后再确认合计。"
    )
    return "\n".join(f"【{h}】{s}" for h, s in zip(headings, (body, decision, advice), strict=True))


_ROLES = {
    alias: role
    for role, words in {
        "结论": ("结论", "判断", "对比", "结果", "观察"),
        "依据": ("依据", "数据", "事实", "证据", "原文", "引用", "材料"),
        "风险": ("风险", "局限", "限制", "边界", "注意"),
        "建议": ("建议", "行动", "下一步", "后续", "验证"),
    }.items()
    for alias in words
}


def compare_report(title: str, source: str, headings: list[str], evidence: str) -> str | None:
    """Answer short measurement reviews. Decline when labels or the requested decision are ambiguous."""
    roles = [_ROLES.get(h, "") for h in headings]
    if (
        len(roles) != 4
        or set(roles) != {"结论", "依据", "风险", "建议"}
        or len(source) > 240
        or _QUALIFIED_MEASUREMENT.search(source)
        or _CUSTOM_REPORT.search(title)
    ):
        return None
    conclusion = risk = advice = ""
    # Compare two groups with explicit sample sizes. Counts alone cannot rank unequal samples.
    groups = _GROUP_SCORE.findall(source)
    if len(groups) == 2 and len(re.findall(r"\d+", source)) == 4:
        a, b = groups
        if (
            a[1:4] != b[1:4]
            or a[0] == b[0]
            or not 0 <= int(a[4]) <= int(a[1])
            or not 0 <= int(b[4]) <= int(b[1])
            or a[4] == b[4]
            or not re.search("复查|优先|上线", title)
        ):
            return None
        weak, strong = sorted(groups, key=lambda x: int(x[4]))
        conclusion = f"同等样本量下，{weak[0]}的{weak[3]}数低于{strong[0]}，应优先复查{weak[0]}。"
        risk = "样本构成和错误代价未知，不能仅按本次成绩判断能否上线。"
        advice = f"逐条核对{weak[0]}未达标的记录，按错误类型补充新样本后再评估上线条件。"
    elif evidence != source and re.search("扩大|保留|采用|回退", title):
        # A unique repeated metric and its signed change have already been checked.
        delta = evidence.rsplit("\n", 1)[-1]
        if not re.fullmatch(
            r"(通过|合格|答对|完成|成功)数量(增加|减少)\d+[条个份题项例件人笔张]。", delta
        ) or not re.search("同样|相同|同批|同一", source):
            return None
        conclusion = delta
        risk = "总数之差不能说明哪些样本改对、哪些样本回退。"
        if "减少" in delta:
            advice = "优先保留前一方案，逐项对照回退样本，定位原因后再决定是否扩大测试。"
        else:
            advice = (
                "建议扩大测试，使用独立样本，逐项检查新增成功和回退，确认收益稳定后再决定是否采用。"
            )
    else:
        timings = list(_TIMED_VALUE.finditer(source))
        if (
            len(timings) != 2
            or timings[0][2] != timings[1][2]
            or re.search(r"[-+]\d", source)
            or not re.search("耗时|用时|延迟|中位数|计时|花了", source)
        ):
            return None
        left, right = timings
        first, last = Decimal(left[1]), Decimal(right[1])
        relation = "更短" if last < first else "更长" if last > first else "相同"
        if (
            "分别" in source
            and re.search("每次|各|相同", source)
            and re.search("偶尔|低频|频率|成本", title)
        ):
            conclusion = (
                f"同等任务量下，后一次用时与前一次相比{relation}。两次记录只能反映单次时间投入。"
            )
            risk = "没有后续每次使用节省的时间，无法判断多久能收回投入。"
            advice = "偶尔使用时先对比直接处理的耗时。若经常重复，再按使用频率核算累计节省能否覆盖前期投入。"
        elif re.search("性能|容量|上线|评估|对比", title):
            labels = [_GROUP_LABEL.search(source[: match.start()]) for match in timings]
            if not labels[0] or not labels[1] or labels[0][1] == labels[1][1]:
                return None
            conclusion = f"在本次记录中，{labels[1][1]}的用时与{labels[0][1]}相比{relation}。"
            risk = "这两项读数不足以推断高负载时的尾延迟或容量上限。"
            advice = f"上线前逐级增加并发，分别测量{labels[0][1]}和{labels[1][1]}的吞吐、尾延迟与峰值内存，检查何时出现排队。"
        else:
            return None
    fields = {"结论": conclusion, "依据": source, "风险": risk, "建议": advice}
    return "\n".join(
        "【" + h + "】" + fields[role] for h, role in zip(headings, roles, strict=True)
    )
