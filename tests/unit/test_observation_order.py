import pytest

from forgeflow.runtime.brief_plan import plan
from forgeflow.runtime.grounded import contract, explicit_copy


@pytest.mark.parametrize("lead", ["根据数据", "请基于所给材料", "依据这份文本", "请使用下列内容"])
def test_material_request_with_explicit_sections(lead):
    assert contract(lead + "起草周报，分【进展】【问题】。\n本周处置五项。") == ["进展", "问题"]


@pytest.mark.parametrize(
    "lead",
    [
        "参考资料和邮件",
        "基于材料并结合行业常识",
        "请根据材料查找网上消息",
        "根据数据查询数据库",
        "依据材料补充外部背景",
        "根据材料写总结后发送",
        "不要依据材料",
        "根据材料写报告，不限于这些数据",
        "依据数据估算缺失项",
    ],
)
def test_expanded_contract_does_not_take_external_work(lead):
    assert not contract(lead + "，分【进展】【问题】。\n处置五项。")


def test_exact_transcription_needs_the_full_section():
    for order in ("逐行", "逐条", "逐项", "按原顺序"):
        assert explicit_copy(f"清单段{order}完整呈现记录。", "清单")
        assert not explicit_copy(f"清单段{order}完整呈现记录，但只列异常。", "清单")
        assert not explicit_copy(f"清单段{order}概括原文。", "清单")


def survey(claim, source):
    title = f"判断能否断定{claim}并解释理由。给出复核方法。"
    result = plan(title, source, ["原文", "判断", "复核"], copy=True)
    assert result
    for answer in result.texts:
        assert answer.startswith("【原文】" + source + "\n【判断】")
        assert f"不能断定“{claim}”" in answer
    return [a.partition("【判断】")[2].partition("【复核】")[0] for a in result.texts]


@pytest.mark.parametrize(
    ("claim", "reason"),
    [
        ("温度越高耗时就越短", "温度更高，耗时反而更长"),
        ("温度越低耗时越长", "温度更低，耗时反而更短"),
    ],
)
def test_observed_reversal_in_any_row_order(claim, reason):
    source = "温度4.2度，耗时7秒。\n温度-2度，耗时5秒。\n温度7度，耗时2秒。"
    for body in (source, "\n".join(reversed(source.splitlines()))):
        assert all(reason in t and "反例" in t for t in survey(claim, body))


def test_exact_comparisons_do_not_lose_small_differences():
    source = "位移1.00000000000000001，张力3。\n位移1，张力4。\n位移0，张力1。"
    assert all("位移更大，张力反而更小" in t for t in survey("位移越大张力就越大", source))


@pytest.mark.parametrize(
    "extra",
    [
        "气压10帕，流量3升。",
        "气压11帕，流量2升。",
        "气压8千帕，流量9升。",
        "气压8帕，流量9毫升。",
        "气压8帕，流速9升。",
        "气压8帕，流量约9升。",
        "气压8帕，流量9升，测试中。",
    ],
)
def test_ties_mixed_units_and_missing_columns_cannot_assert_a_counterexample(extra):
    text = "气压10帕，流量2升。\n气压15帕，流量4升。\n" + extra
    assert all("反例" not in t for t in survey("气压越高流量就越大", text))
    assert all("反例" not in t for t in survey("气压决定流量", text))


def test_estimates_are_not_exact_observations():
    source = "成本1元左右，数量3件。\n成本2元左右，数量1件。\n成本3元左右，数量4件。"
    assert all("反例" not in t for t in survey("成本越高数量越多", source))
