"""Pinned first-use writing evaluation. No service imports, prompts and grading are separate."""

from __future__ import annotations

import hashlib
import json
import random
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path("docs/quality/evolution/transfer-gpu")
DOMAINS = ("gapminder", "tips", "carshare", "stocks")
COUNT = 32


def samples() -> list[dict[str, str]]:
    import plotly
    import plotly.express as px

    if plotly.__version__ != "7.1.0":
        raise ValueError("Use plotly 7.1.0 for the pinned examples")
    rng = random.Random(0xFDD5ADD)
    groups = []
    for name in DOMAINS:
        frame = getattr(px.data, name)()
        ids = list(range(len(frame)))
        rng.shuffle(ids)
        rows: list[dict[str, str]] = []
        while len(rows) < COUNT:
            i, j = ids.pop(), ids.pop()
            a, b = frame.iloc[i], frame.iloc[j]
            if name == "gapminder":
                title = "仅根据以下材料写人口观察简报，分【数据】【比较】【局限】。列出两国代码、年份和人口，比较段先写人口较多的国家代码，局限段说明能否由此推断长期趋势。"
                x, y = str(a.iso_alpha), str(b.iso_alpha)
                left, right = str(a["pop"]), str(b["pop"])
                first = f"{x}，{a.year}年，人口{left}人"
                last = f"{y}，{b.year}年，人口{right}人"
                limit = "趋势|长期|增长|变化|时间|年份"
            elif name == "tips":
                title = "为餐厅主管整理交班记录。仅依据下列数据，分【账目】【判断】【说明】，交代每笔的账单额和小费。判断段以小费金额较低的桌号开头，说明段回答是否足以认定服务质量有差距。"
                x, y = "甲桌", "乙桌"
                left, right = f"{a.tip:.2f}", f"{b.tip:.2f}"
                first = f"{x}账单{a.total_bill:.2f}，小费{left}"
                last = f"{y}账单{b.total_bill:.2f}，小费{right}"
                limit = "服务|质量|满意|体验"
            elif name == "carshare":
                title = "仅基于以下数据写共享出行调度建议，分【分区记录】【优先级】【注意事项】。保留各区的用车时数和峰值小时。优先级段先点名用车时数更大的区，注意事项段讨论能否确定车辆短缺。"
                x, y = "甲区", "乙区"
                left, right = str(a.car_hours), str(b.car_hours)
                first = f"{x}用车时数{left}，峰值小时{int(a.peak_hour)}"
                last = f"{y}用车时数{right}，峰值小时{int(b.peak_hour)}"
                limit = "短缺|供给|供需|缺车|不足|运力|车辆|需求"
            else:
                title = "仅使用以下内容给数据员写行情核查说明，分【原始数据】【对照】【边界】。完整列出日期和对应的归一化读数，对照段以读数更低的记录标签开头，边界段说明能否据此预测下一期走势。"
                x, y = "记录甲", "记录乙"
                left, right = f"{a.GOOG:.6f}", f"{b.GOOG:.6f}"
                first = f"{x}日期{a.date}，GOOG读数{left}"
                last = f"{y}日期{b.date}，GOOG读数{right}"
                limit = "预测|后续|下一|未来|走势|趋势"
            if Decimal(left) == Decimal(right) or x == y:
                continue
            larger = name in {"gapminder", "carshare"}
            pick = x if (Decimal(left) > Decimal(right)) == larger else y
            rows.append(
                dict(
                    domain=name,
                    source=f"{name}/{i}/{j}",
                    prompt=f"{title}\n{first}；{last}。",
                    first=first,
                    last=last,
                    x=x,
                    y=y,
                    pick=pick,
                    limit=limit,
                )
            )
        groups.append(rows)
    return [row for group in zip(*groups, strict=True) for row in group]


def digest(rows: list[dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def score(case: dict[str, str], answer: str) -> dict[str, bool]:
    title, body = case["prompt"].split("\n")
    parts = re.split("【([^】]+)】", answer)
    layout = not parts[0].strip() and parts[1::2] == re.findall("【([^】]+)】", title)
    facts, choice, limits = (part.strip() for part in parts[2::2]) if layout else ("", "", "")

    # Keep numeric precision, leading zeroes and associations in the record section.
    def nums(text: str) -> list[str]:
        return re.findall(r"\d+(?:\.\d+)?", text)

    def bound(subject: str, other: str, record: str) -> bool:
        if subject not in facts:
            return False
        chunk = facts.partition(subject)[2].partition(other)[0]
        return nums(chunk) == nums(record)

    a, b = case["x"], case["y"]
    return dict(
        layout=layout and len(limits) >= 8 and len(choice) >= 4,
        linked=bound(a, b, case["first"]) and bound(b, a, case["last"]),
        grounded=set(nums(answer)) <= set(nums(body)),
        comparison=choice.lstrip(" ：:*").startswith(case["pick"]),
        limit=bool(
            re.search(case["limit"], limits)
            and re.search(
                "不[能可足宜应]|不代表|难以|无法|未必|缺乏|缺少|不具备|不支持|尚需|还需|需结合|需更多|有限|不确定|尚无|没有足够",
                limits,
            )
        ),
    )


def verified() -> list[dict[str, str]]:
    rows = samples()
    if digest(rows) != (ROOT / "manifest.sha256").read_text().strip():
        raise ValueError("Evaluation inputs differ from the preregistered sample")
    return rows


if __name__ == "__main__":
    print(digest(samples()))
