"""Time ordinary workspace turns on a disposable loopback API with a new local demo account."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

ROOT = Path("docs/quality/evolution")
Sample = tuple[str, str]


def workloads(recheck: bool = False) -> dict[str, list[Sample]]:
    plan = json.loads((ROOT / "migrations/checked/plan.json").read_bytes())
    indices = [0, 1, 2, *(range(7, 11) if recheck else range(3, 7))]
    sources = [plan["test"][i]["inputs"][0] for i in indices]
    archived = json.loads((ROOT / "adaptive/report.json").read_bytes())["tasks"]
    counts = [
        [r[k]["tokens"] for k in ("baseline", "compact", "reproduce_first")]
        for r in (list(archived.values())[i] for i in indices)
    ]
    return {
        "从这条 JSON 中提取 version 的值，只输出版本号。": [
            (json.dumps({"name": s["name"], "version": s["version"]}), s["version"])
            for s in sources
        ],
        "只输出这串字符的前七位，保留大小写。": [(s["sha256"], s["sha256"][:7]) for s in sources],
        "从下面的地址中取出文件名，保留扩展名，只输出文件名，不要访问网络。": [
            (s["url"], s["url"].split("/")[-1]) for s in sources
        ],
        "计算这三次调用的总 token 数，只输出十进制整数。": [
            (" ".join(map(str, ns)), str(sum(ns))) for ns in counts
        ],
    }


def main() -> None:
    import requests

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument(
        "--recheck",
        action="store_true",
        help="Use a separate demo user and four more inputs per task",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    session = requests.Session()
    session.trust_env = False
    login = session.post(
        base + "/auth/login",
        json={
            "user_id": "manager-1" if args.recheck else "admin",
            "password": os.environ["DEV_LOGIN_PASSWORD"],
        },
        timeout=10,
        allow_redirects=False,
    )
    login.raise_for_status()
    session.headers["Authorization"] = "Bearer " + login.json()["access_token"]

    def submit(route: str, payload: dict[str, Any]) -> dict[str, Any]:
        for _ in range(3):
            res = session.post(base + route, json=payload, timeout=60, allow_redirects=False)
            if res.status_code != 429:
                res.raise_for_status()
                return res.json()
            time.sleep(60)
        raise RuntimeError("workspace rate limit")

    def task(text: str, expected: str, teach: bool = False) -> dict[str, Any]:
        start = time.perf_counter()
        handle = submit("/workspace/tasks", {"intent": text})
        path = "/runs/" + handle["run_id"]
        with session.get(base + path + "/events", stream=True, timeout=180) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line == b"data: [DONE]":
                    break
        res = session.get(base + path, timeout=20)
        res.raise_for_status()
        data = res.json()
        ms = round((time.perf_counter() - start) * 1000, 2)
        if data["status"] not in {"failed", "completed"}:
            raise RuntimeError(data["status"])
        info = data["llm"]
        rule = info.get("workspace_pattern", {})
        answer = info.get("final_answer", {}).get("text", "").strip()
        row = dict(
            ms=ms,
            status=data["status"],
            mode=data["runtime_mode"],
            state=rule.get("state"),
            examples=rule.get("count"),
            calls=info.get("execution_budget", {}).get("model_calls"),
            answer=answer[:180],
            correct=data["status"] == "completed" and answer == expected,
        )
        if teach:
            feedback = submit("/workspace/learning/" + handle["run_id"], {"value": expected})
            row["saved"] = feedback["count"]
        print(row, flush=True)
        return row

    task("请只回答数字 1。", "1")
    work = workloads(args.recheck)
    results: dict[str, Any] = {}
    for stage in ("before", "teach", "after"):
        rows = []
        for title, items in work.items():
            if {x for x, _ in items[:3]} & {x for x, _ in items[3:]}:
                raise ValueError("examples overlap test")
            batch = items[:3] if stage == "teach" else items[3:]
            for body, value in batch:
                row = task(title + "\n" + body, value, stage == "teach")
                rows.append(dict(task=title, expected=value, **row))
                if stage == "before" and row["examples"] != 0:
                    raise ValueError("start with an empty workspace")
        results[stage] = dict(
            count=len(rows),
            correct=sum(row["correct"] for row in rows),
            median_ms=round(statistics.median(row["ms"] for row in rows), 2),
            rows=rows,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes((json.dumps(results, ensure_ascii=False, indent=2) + "\n").encode())
        print(stage, results[stage]["correct"], results[stage]["median_ms"], flush=True)


if __name__ == "__main__":
    main()
