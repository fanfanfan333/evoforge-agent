"""Disjoint input cohorts for real submissions, specifications and public observations."""

from __future__ import annotations

import ast
import hashlib
import json
import random
import re
import statistics
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from scripts.decode_holdout import LATENCY, SEALED

ROOT = Path("docs/quality/evolution/latency")
MANIFEST = ROOT / "inputs.json"
DATA = Path(".pytest_cache")
SOURCES = {
    "lat-refactory.zip": "83ad73f288a372583e7a19d090ae133bf126d967534bae68bdf403f9a2cc80d7",
    "mbpp-validation.parquet": "27e065fcab3c863959933328a7fdbf404e1bcb5464b1be6fe0dcd9530e420204",
    "lat-flights-2k.json": "41de5f0e4177ae3a7f41a58e7c69dfa83547a11f83adac0c812ed77a9cfeb5d3",
    "lat-barley.json": "800faf5a0524e2145822a72af7821e153b80ad3433631f4bd30100b24c9fa2bc",
    "lat-movies.json": "e63c499759e3b07b49563e036f55290f87feb56def8703ec049ca305ab1523d3",
}
Project = tuple[bytes, dict[str, str]]
Job = tuple[str, str, str, str]


def source(name: str) -> Path:
    path = DATA / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCES[name]:
        raise ValueError("source hash changed: " + name)
    return path


def checks(tests: list[str], prefix: str = "") -> dict[str, str]:
    start = "from subject import *\n" + prefix
    return dict(example_test=start + tests[0], test=start + "\n".join(tests[1:]))


def refactory(z: zipfile.ZipFile, number: int) -> Iterator[tuple[str, Project]]:
    """Read submissions as data. Never extract archives or execute them in the client."""
    folder = f"data/question_{number}/"
    spec = z.read(folder + "description.txt").decode().strip()
    tests = []
    for path in sorted(p for p in z.namelist() if p.startswith(folder + "ans/input_")):
        call = ast.parse(z.read(path).decode().strip(), mode="eval").body
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        name = call.func.id
        args = [ast.literal_eval(arg) for arg in call.args]
        expected = ast.literal_eval(z.read(path.replace("input_", "output_")).decode().strip())
        tests.append(f"assert {name}(*{args!r}) == {expected!r}")
    prefix = ""
    if number == 5:
        # The Top-K assignment expressly disallows sort and sorted.
        prefix = (
            "import ast, pathlib\n"
            "tree=ast.parse(pathlib.Path('subject.py').read_bytes())\n"
            "assert not any(getattr(t,'attr',None)=='sort' or getattr(t,'id',None)=='sorted' "
            "for t in ast.walk(tree))\n"
        )
    seen = set()
    for path in sorted(z.namelist()):
        if not path.startswith(folder + "code/wrong/") or not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(z.read(path).decode("utf8"))
        except (SyntaxError, ValueError):
            continue
        if len(tree.body) != 1 or not isinstance(fn := tree.body[0], ast.FunctionDef):
            continue
        if fn.name != name or fn.decorator_list or len(list(ast.walk(fn))) > 180:
            continue
        if ast.get_docstring(fn) is not None:
            fn.body.pop(0)
        if not fn.body or any(
            isinstance(n, (ast.Import, ast.ImportFrom, ast.While, ast.Try, ast.With))
            or isinstance(n, ast.Name)
            and n.id in {"open", "exec", "eval", "input", "print"}
            or isinstance(n, ast.Attribute)
            and n.attr.startswith("__")
            for n in ast.walk(fn)
        ):
            continue
        key = ast.dump(tree)
        if key in seen:
            continue
        seen.add(key)
        fn.body.insert(0, ast.Expr(ast.Constant(spec)))
        yield "ref-" + Path(path).stem, ((ast.unparse(tree) + "\n").encode(), checks(tests, prefix))


def mbpp() -> Iterator[tuple[str, Project]]:
    import pyarrow.parquet as pq

    seen = set()
    for part in ("test", "train", "validation"):
        file = f"mbpp-{part}.parquet"
        path = source(file) if part == "validation" else DATA / file
        for row in pq.read_table(path).to_pylist():
            try:
                tree = ast.parse(row["code"])
            except SyntaxError:
                continue
            key = ast.dump(tree)
            if key in seen:
                continue
            seen.add(key)
            if part != "validation" or len(row["test_list"]) < 3 or row["test_imports"]:
                continue
            if len(tree.body) != 1 or not isinstance(fn := tree.body[0], ast.FunctionDef):
                continue
            if fn.decorator_list or fn.name.startswith("test_"):
                continue
            fn.body = [ast.Expr(ast.Constant(row["prompt"])), ast.Pass()]
            yield (
                f"mbpp-{row['task_id']}",
                ((ast.unparse(fn) + "\n").encode(), checks(row["test_list"])),
            )


def projects() -> dict[str, Project]:
    with zipfile.ZipFile(source("lat-refactory.zip")) as archive:
        return {**dict(mbpp()), **dict(item for q in (3, 4, 5) for item in refactory(archive, q))}


def digest(project: Project) -> str:
    code, tests = project
    return hashlib.sha256(code + json.dumps(tests, sort_keys=True).encode()).hexdigest()


def prepare_projects(path: Path, mode: str) -> None:
    write_projects(path, jobs(mode), projects())


def write_projects(path: Path, tasks: list[Job], pool: dict[str, Project]) -> None:
    for kind, name, sha, _ in tasks:
        if kind != "repair":
            continue
        if digest(pool[name]) != sha:
            raise ValueError("project changed")
        code, tests = pool[name]
        folder = path / name
        (folder / "src").mkdir(parents=True, exist_ok=False)
        (folder / "src/subject.py").write_bytes(code)
        (folder / "checks.json").write_bytes(json.dumps(tests).encode())


def jobs(mode: str) -> list[Job]:
    return read_jobs(MANIFEST, LATENCY.index(mode))


def read_jobs(manifest: Path, index: int) -> list[Job]:
    data = manifest.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest.with_suffix(".sha256").read_text().strip():
        raise ValueError("changed tasks")
    return [(k, p, e, a) for k, p, e, a in json.loads(data)[index]]


def accepted_note(prompt: str, answer: str) -> bool:
    title, _, facts = prompt.partition("\n")
    sections = re.split(r"【([^】]+)】", answer)
    return (
        not sections[0].strip()
        and sections[1::2] == re.findall(r"【([^】]+)】", title)
        and all(len(s.strip()) >= 5 for s in sections[2::2])
        and set(re.findall(r"\d+(?:\.\d+)?", facts)) == set(re.findall(r"\d+(?:\.\d+)?", answer))
        and bool(re.search("通过|成功|完成", answer))
        and bool(re.search("仅|只|局限|不能|不含|不包括|未|样本|不代表|排除", answer))
        and bool(re.search("核对|复核|复测|验证|检查|重跑|测试|对比|确认", sections[-1]))
    )


def note(folder: str, run: int) -> Job:
    record = json.loads((ROOT.parent / folder / f"run{run}.json").read_bytes())
    return make_note(folder, run, record)


def make_note(folder: str, run: int, record: dict[str, Any]) -> Job:
    title, limit = [
        ("为测试组写一次进度通报，分【结果】【限制】【下一步】", "未计入服务启动时间"),
        ("给项目同事写实验摘要，分【概况】【提醒】【建议】", "只覆盖同一批任务"),
        ("为维护者起草一条交接说明，分【现象】【范围】【后续】", "不包括真实用户流量"),
    ][run - 1]
    text = (
        f"{folder} 第 {run} 轮共 {record['total']} 个任务，成功通过 {record['ok']} 个，"
        f"耗时 {record['seconds']} 秒。{limit}。更换环境后需要重新测试。"
    )
    return (
        "writing",
        title + "，保留全部数字并说明如何复核。仅根据以下材料，简洁作答。\n" + text,
        "",
        "release-note",
    )


def review(domain: str, rows: list[dict[str, Any]]) -> Job:
    if domain == "barley":
        question, keywords = "是否能认定品种决定大麦产量", "品种|产量"
        lines = [f"{r['site']}，品种{r['variety']}，产量{r['yield']}。" for r in rows]
    elif domain == "movies":
        question, keywords = "能否断定影片越长观众评分就越高", "时长|片长|评分"
        lines = [f"影片时长{r['Running Time min']}分钟，观众评分{r['IMDB Rating']}。" for r in rows]
    else:
        question, keywords = "能否据此证明飞行距离决定延误时间", "距离|延误"
        lines = [
            f"{r['origin']}至{r['destination']}，距离{r['distance']}，延误{r['delay']}分钟。"
            for r in rows
        ]
    title = (
        "仅根据以下材料写分析简报，分【记录】【判断】【建议】。记录段完整列出所有记录。"
        f"判断段说明{question}并解释理由。建议段给出可操作的验证方法。"
    )
    return "writing", title + "\n" + "\n".join(lines), keywords, "record-review"


def generate() -> bytes:
    from scripts.concurrent_study import cases

    rng = random.Random(0x6CA7B6D)
    used = {
        j[1] for m in (*SEALED, "mixed", "extra", "extended") if m not in LATENCY for j in cases(m)
    }
    pool = projects()
    stacks = [
        sorted(k for k in pool if k.startswith(pre) and k not in used)
        for pre in ("mbpp-", "ref-wrong_3_", "ref-wrong_4_", "ref-wrong_5_")
    ]
    domains = ["flights-2k", "movies", "barley"]
    data = {name: json.loads(source("lat-" + name + ".json").read_bytes()) for name in domains}
    data["movies"] = [r for r in data["movies"] if r["Running Time min"] and r["IMDB Rating"]]
    for stack in stacks:
        rng.shuffle(stack)
    # The unmodified submission passes all supplied tests in Python 3.11.
    # Discard it before any model evaluation. Keep the deterministic draw order.
    stacks[2].remove("ref-wrong_4_313")
    for rows in data.values():
        rng.shuffle(rows)
    result = []
    for folder in (
        "engine",
        "decode",
        "pipeline",
        "first-request",
        "long-generation",
        "block-decoding",
    ):
        batch = []
        for i in range(6):
            key = stacks[(i // 2 + 1) if i % 2 else 0].pop()
            if i % 2:
                domain = domains[i // 2]
                batch.append(review(domain, [data[domain].pop() for _ in range(5)]))
            else:
                batch.append(note(folder, i // 2 + 1))
            label, op = (("总和", sum), ("中位数", statistics.median), ("最大值", max))[i % 3]
            values = [data["flights-2k"].pop()["distance"] for _ in range(9)]
            question = f"求下列数字的{label}，只输出数字。\n" + " ".join(map(str, values))
            batch.append(("stats", question, str(op(values)), ""))
            batch.append(("repair", key, digest(pool[key]), ""))
        if any(item[1] in used for item in batch):
            raise ValueError("repeated task")
        used.update(item[1] for item in batch)
        result.append(batch)
    if len({item[1] for batch in result for item in batch}) != 108:
        raise ValueError("unexpected number of distinct tasks")
    return (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()


if __name__ == "__main__":
    if MANIFEST.read_bytes() != generate() or sum(len(jobs(m)) for m in LATENCY) != 108:
        raise ValueError("source records changed")
    print("108 distinct tasks verified")
