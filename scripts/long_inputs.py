"""New reports, numeric tasks and MBPP functions. No answers enter the server."""

from __future__ import annotations

import json
import random
import re
from typing import Any

from scripts.decode_holdout import CONFIRM, LONG, SEALED
from scripts.pipeline_inputs import ADDITIONAL, INPUTS, LONG_INPUTS, PREVIOUS, unused_functions
from scripts.unseen_domains import final_set, reserve, verified


def generate(*, confirm: bool = False) -> bytes:
    import plotly.express as px

    rng = random.Random(0x33B0D3A)
    tables = {name: getattr(px.data, name)() for name in ("gapminder", "carshare", "tips", "iris")}
    pools = {name: set(range(len(frame))) for name, frame in tables.items()}
    pairs = verified() + reserve() + final_set()
    functions = set(unused_functions())
    for path in (PREVIOUS / "inputs.json", PREVIOUS / "supplement.json", INPUTS, ADDITIONAL):
        rows = json.loads(path.read_bytes())
        for group in rows if isinstance(rows[0], list) else [rows]:
            for item in group:
                if "writing" in item:
                    pairs.append(item["writing"])
                if "mbpp" in item:
                    functions.remove(item["mbpp"])
                pools["gapminder"].difference_update(item.get("population_rows", []))
                pools["gapminder"].difference_update(item.get("indices", []))
    for item in pairs:
        domain, a, b = item["source"].split("/")
        if domain in pools:
            pools[domain].difference_update((int(a), int(b)))
    ids = {name: sorted(pool) for name, pool in pools.items()}
    codes = sorted(functions)
    for pool in ids.values():
        rng.shuffle(pool)
    rng.shuffle(codes)
    batches = []
    for batch in range(4 if confirm else 3):
        tasks: list[dict[str, Any]] = []
        for i in range(6):
            name = ("gapminder", "carshare", "tips")[(batch + i) % 3]
            indices = [ids[name].pop() for _ in range(6)]
            rows = [tables[name].iloc[j] for j in indices]
            if name == "tips":
                query, topic = "小费高能否证明服务更好", "服务|满意"
                records = [
                    f"账单{j}，消费{r.total_bill:.2f}美元，小费{r.tip:.2f}美元，人数{r['size']}。"
                    for j, r in zip(indices, rows, strict=True)
                ]
            elif name == "gapminder":
                query, topic = "能否由此认定人口规模决定预期寿命", "寿命|人口"
                records = [
                    f"{r.iso_alpha}，{r.year}年，人口{r['pop']}人，预期寿命{r.lifeExp:.3f}岁。"
                    for r in rows
                ]
            else:
                query, topic = "峰值时段是否一定缺车", "缺车|短缺|车辆|供需|供给|运力"
                records = [
                    f"区域{j}，用车时数{r.car_hours}，峰值小时{int(r.peak_hour)}。"
                    for j, r in zip(indices, rows, strict=True)
                ]
            prompt = (
                "仅依据以下数据撰写核查报告，分【记录】【判断】【建议】。记录段按原顺序逐字列出全部记录。"
                f"判断段回答{query}并说明理由。建议段提出一项具体的复核方法。\n"
                + "\n".join(records)
            )
            tasks.append(dict(domain=name, indices=indices, review=prompt, topic=topic))
            samples = [ids["iris"].pop() for _ in range(4 if batch == 3 else 5)]
            values = [str(tables["iris"].iloc[j].sepal_length) for j in samples]
            tasks.append(dict(iris=samples, values=values, op=i % 3))
            tasks.append(dict(mbpp=codes.pop()))
        batches.append(tasks)
    return (
        json.dumps(batches[3:] if confirm else batches, ensure_ascii=False, indent=2) + "\n"
    ).encode()


def accepted_review(prompt: str, topic: str, text: str) -> bool:
    sections = re.split(r"【([^】]+)】", text)
    if sections[0].strip() or sections[1::2] != ["记录", "判断", "建议"]:
        return False
    facts, judgement, advice = [x.strip() for x in sections[2::2]]
    source = prompt.partition("\n")[2]
    return (
        facts.split() == source.split()
        and len(judgement) >= 15
        and len(advice) >= 10
        and bool(re.search(topic, judgement))
        and bool(
            re.search("不足|不能|无法|难以|未必|不一定|不代表|不意味着|不够|不可|不直接", judgement)
        )
        and bool(re.search("因为|由于|仅|缺少|缺乏|没有|未|因素|只|不含|还需|不足以", judgement))
        and bool(
            re.search(
                "对比|收集|采集|比较|补充|调查|核实|核对|查阅|统计|分析|比对|验证|检查|调取|控制",
                advice,
            )
        )
        and not re.search(r"\d", judgement + advice)
    )


if __name__ == "__main__":
    from scripts.concurrent_study import cases

    if (
        generate() != LONG_INPUTS.read_bytes()
        or generate(confirm=True) != LONG_INPUTS.with_name("confirm.json").read_bytes()
    ):
        raise ValueError("changed task source")
    prior = {
        t[1]
        for m in (*SEALED, "extra", "mixed", "extended")
        if m not in LONG + CONFIRM
        for t in cases(m)
    }
    fresh = {t[1] for m in LONG + CONFIRM for t in cases(m)}
    if len(fresh) != 72 or fresh & prior:
        raise ValueError("repeated task")
    print("72 distinct tasks verified")
