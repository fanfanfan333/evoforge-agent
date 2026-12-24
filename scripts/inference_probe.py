"""Measure fixed-length model decoding separately from end-to-end workspace tasks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests

from scripts.open_cases import cases


def looping(answer: str) -> bool:
    # Markdown table separators and long version digits are normal in this workload.
    return any(
        any(c.isalpha() for c in span[1]) for span in re.finditer(r"(.{1,24}?)\1{7,}", answer)
    )


def decode(prompt: str, port: int, tokens: int = 80) -> dict[str, Any]:
    start = time.perf_counter()
    with requests.Session() as client:
        client.trust_env = False
        response = client.post(
            f"http://127.0.0.1:{port}/v1/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["OPENAI_COMPATIBLE_API_KEY"]},
            json={
                "model": os.environ["OPENAI_COMPATIBLE_MODEL"],
                "cache_prompt": False,
                "temperature": 0,
                "max_tokens": tokens,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=100,
            allow_redirects=False,
        )
        response.raise_for_status()
        data = response.json()
    usage, timings = data["usage"], data["timings"]
    if not (
        timings["cache_n"] == usage["prompt_tokens_details"]["cached_tokens"] == 0
        and timings["predicted_n"] == usage["completion_tokens"] == tokens
    ):
        raise ValueError(f"expected zero cached tokens and exactly {tokens} generated tokens")
    answer = data["choices"][0]["message"]["content"]
    if not answer.strip() or looping(answer):
        raise ValueError("empty or looping output")
    return dict(
        seconds=round(time.perf_counter() - start, 3),
        prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
        answer_sha256=hashlib.sha256(answer.encode()).hexdigest(),
        usage=usage,
        timings=timings,
    )


def workload(large: bool = False, wide: bool = False) -> list[str]:
    prompts = [row["prompt"] for row in cases()]
    if wide or large:
        names = ("first-c1", "first-c2", "second-c1") if large else ("first-c1",)
        for name in names:
            archive = Path(f"docs/quality/evolution/inference/{name}.json")
            prompts.extend(r["prompt"] for r in json.loads(archive.read_bytes())["rows"][:16])
    target = 64 if large else 32 if wide else 16
    if len(prompts) != target or len(set(prompts)) != target:
        raise ValueError("expected distinct requests")
    return prompts


def long_prompts() -> list[str]:
    """An equal-length decode probe, never a task or quality score."""
    from scripts.concurrent_study import EXTRA_WRITING, WRITING

    return [
        f"为项目组撰写详细的评审备忘录。主题：{title}。材料：{body}\n"
        "先逐句解释材料，再提出可验证的建议，分别讨论事实、推断、风险、复核步骤、"
        "反例和验收方法。每一节至少一百五十字，明确标注假设，不得虚构实测结果。"
        for title, body, *_ in WRITING[:4] + EXTRA_WRITING[:4]
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11517)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--wide", action="store_true", help="32 distinct inputs including 16 archived briefs"
    )
    parser.add_argument("--large", action="store_true", help="64 distinct inputs")
    parser.add_argument("--long", action="store_true", help="8 reports, 256 generated tokens each")
    args = parser.parse_args()
    if args.long and (args.wide or args.large):
        parser.error("--long uses a fixed width")
    prompts = long_prompts() if args.long else workload(args.large, args.wide)
    tokens = 256 if args.long else 80
    start = time.perf_counter()
    with ThreadPoolExecutor(len(prompts)) as pool:
        rows = list(pool.map(lambda p: decode(p, args.port, tokens), prompts))
    elapsed = round(time.perf_counter() - start, 4)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(seconds=elapsed, rows=rows), indent=2), encoding="utf-8")
    print(elapsed)


if __name__ == "__main__":
    main()
