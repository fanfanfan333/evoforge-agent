"""Select disjoint function completions and real submissions without exposing tests."""

from __future__ import annotations

import ast
import hashlib
import json
import random
import statistics
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts import latency_inputs as previous
from scripts import stream_inputs as stream
from scripts.decode_holdout import CHECKPOINT, DISPATCH, FLEX, GENERATION, SEALED, STREAM
from scripts.latency_inputs import Job, Project

ROOT = stream.ROOT.parent / "dispatch"
MANIFEST = ROOT / "inputs.json"
NEXT_MANIFEST = ROOT.parent / "generation" / "inputs.json"
CHECKPOINT_MANIFEST = ROOT.parent / "checkpoint" / "inputs.json"
FLEX_MANIFEST = ROOT.parent / "flex" / "inputs.json"
RAW_SHA = "ccf64ceae9c5403bf50a044cb6d505bfd2a2963ee58338ba268fd65beab92a9f"
SEED = 0x6756D70


def raw_functions() -> tuple[dict[str, Project], dict[str, bytes]]:
    import pyarrow.parquet as pq

    corpus = (previous.DATA / "mbpp-full.jsonl").read_bytes()
    if hashlib.sha256(corpus).hexdigest() != RAW_SHA:
        raise ValueError("MBPP input digest changed")
    seen: set[int] = set()
    sources: set[str] = set()
    statements: set[str] = set()
    for split in ("test", "train", "validation"):
        for row in pq.read_table(previous.DATA / f"mbpp-{split}.parquet").to_pylist():
            seen.add(int(row["task_id"]))
            statements.add(" ".join(row["prompt"].lower().split()))
            try:
                sources.add(ast.dump(ast.parse(row["code"])))
            except SyntaxError:
                continue
    jobs, references = {}, {}
    for line in corpus.splitlines():
        row = json.loads(line)
        number = row["task_id"]
        prompt = " ".join(row["text"].lower().split())
        if number <= 10 or number in seen or prompt in statements or row["test_setup_code"].strip():
            continue
        tests = row["test_list"]
        if len(tests) < 3:
            continue
        try:
            tree = ast.parse(row["code"])
            assertions = ast.parse("\n".join(tests))
        except SyntaxError:
            continue
        if len(tree.body) != 1 or not isinstance(fn := tree.body[0], ast.FunctionDef):
            continue
        if fn.decorator_list or fn.name.startswith("test_") or ast.dump(tree) in sources:
            continue
        if not all(isinstance(node, ast.Assert) for node in assertions.body):
            continue
        if any(
            isinstance(node, (ast.Import, ast.ImportFrom, ast.With, ast.ClassDef))
            or isinstance(node, ast.Name)
            and node.id in {"open", "exec", "eval", "input", "print", "__import__"}
            or isinstance(node, ast.Attribute)
            and node.attr.startswith("__")
            for program in (tree, assertions)
            for node in ast.walk(program)
        ):
            continue
        name = f"mbpp-{number}"
        statements.add(prompt)
        sources.add(ast.dump(tree))
        seen.add(number)
        references[name] = row["code"].encode()
        fn.body = [ast.Expr(ast.Constant(row["text"])), ast.Pass()]
        jobs[name] = ((ast.unparse(fn) + "\n").encode(), previous.checks(tests))
    return jobs, references


def shuffled(train: bool = False) -> tuple[list[str], dict[int, list[str]]]:
    from scripts.concurrent_study import cases

    used = {r[1] for m in (*SEALED, *STREAM, "mixed", "extra", "extended") for r in cases(m)}
    used.add("ref-wrong_4_313")
    rng = random.Random(SEED)
    functions = sorted(
        k
        for k in raw_functions()[0]
        if k not in used and (int(k[5:]) > 600 if train else 11 <= int(k[5:]) <= 510)
    )
    rng.shuffle(functions)
    available = sorted(stream.projects().keys() - used)
    submissions = {}
    for q in (1, 3, 4, 5):
        rows = [k for k in available if k.startswith(f"ref-wrong_{q}_")]
        rng.shuffle(rows)
        half = len(rows) // 2
        submissions[q] = rows[:half] if train else rows[half:]
    return functions, submissions


def projects() -> dict[str, Project]:
    return {**stream.projects(), **raw_functions()[0]}


def review(domain: str, rows: list[dict[str, Any]]) -> Job:
    if domain == "iris":
        topic, pattern = "花萼宽度越大花瓣长度就越大", "花萼|花瓣"
        lines = [f"花萼宽度{r['sepal_width']:.1f}，花瓣长度{r['petal_length']:.1f}。" for r in rows]
    elif domain == "gapminder":
        topic, pattern = "人均产出越高平均寿命就越长", "产出|寿命"
        lines = [f"人均产出{r['gdpPercap']:.2f}，平均寿命{r['lifeExp']:.3f}。" for r in rows]
    else:
        topic, pattern = "用车时长决定高峰时刻", "用车|高峰"
        lines = [f"用车时长{r['car_hours']:.2f}，高峰时刻{r['peak_hour']}。" for r in rows]
    title = (
        "根据材料写调查简报，分【记录】【判断】【建议】。记录段逐条完整保留数据。"
        f"判断段解释能否据此推断{topic}。建议段提供具体的验证方法。"
    )
    return "writing", "\n".join([title, *lines]), pattern, "record-review"


def field_review(domain: str, rows: list[dict[str, Any]]) -> Job:
    if domain == "iris":
        claim, keywords = "花萼越长花瓣就越宽", "花萼|花瓣"
        lines = [f"花萼长度{r['sepal_length']:.1f}，花瓣宽度{r['petal_width']:.1f}。" for r in rows]
    elif domain == "tips":
        claim, keywords = "用餐人数决定账单金额", "用餐|账单"
        lines = [f"用餐人数{r['size']}，账单金额{r['total_bill']:.2f}。" for r in rows]
    else:
        claim, keywords = "平均寿命越长人均产出就越高", "寿命|产出"
        lines = [f"平均寿命{r['lifeExp']:.3f}，人均产出{r['gdpPercap']:.2f}。" for r in rows]
    title = (
        "仅根据以下材料写分析简报，分【记录】【判断】【建议】。记录段完整列出所有记录。"
        f"判断段说明能否断定{claim}并解释理由。建议段给出可操作的验证方法。"
    )
    return "writing", "\n".join([title, *lines]), keywords, "record-review"


def generate(*, generation: bool = False, checkpoint: bool = False, flex: bool = False) -> bytes:
    import plotly.express as px

    from scripts.concurrent_study import cases

    if sum((generation, checkpoint, flex)) > 1:
        raise ValueError("select one panel")
    index = 3 if flex else 2 if checkpoint else 1 if generation else 0
    modes = SEALED + STREAM + (DISPATCH + GENERATION + CHECKPOINT)[: 4 * index]
    used = {r[1] for m in (*modes, "mixed", "extra", "extended") for r in cases(m)}
    pool = projects()
    functions, programs = shuffled()
    # The order is fixed before either evaluation. Do not reshuffle or retry a hard example.
    start = (0, 3, 6, 10)[index]
    functions = functions[12 * index : 12 * (index + 1)]
    width = 4 if index >= 2 else 3
    programs = {q: values[start : start + width] for q, values in programs.items()}
    rng = random.Random((SEED, 0x10CB9D4, 0x7A779AE, 0x6A54022)[index])
    domains = (
        ("stocks", "experiment", "tips")
        if generation or checkpoint
        else ("iris", "gapminder", "carshare")
    )
    if flex:
        domains = ("iris", "tips", "gapminder")
    frames = {name: getattr(px.data, name)().to_dict("records") for name in domains}
    for table in frames.values():
        rng.shuffle(table)
    if flex:
        values = [Decimal(f"{x:.2f}") for x in px.data.tips()["tip"]]
        records, prefix = CHECKPOINT_MANIFEST.parent, "checkpoint"
        stems = ("previous", "candidate", "common", "regression")
        analyze = field_review
    elif checkpoint:
        values = [Decimal(f"{x:.3f}") for x in px.data.gapminder()["lifeExp"]]
        records, prefix = NEXT_MANIFEST.parent, "generation"
        stems = ("previous", "candidate", "common", "retained")
        analyze = stream.review
    elif generation:
        values = [Decimal(f"{x:.2f}") for x in px.data.carshare()["car_hours"]]
        records, prefix = ROOT, "dispatch"
        stems = ("previous", "candidate", "matched", "routed")
        analyze = stream.review
    else:
        values = [Decimal(str(x)) for x in px.data.tips()["total_bill"]]
        records, prefix = stream.ROOT / "aligned", "stream"
        stems = ("previous", "candidate", "common", "tuned")
        analyze = review
    rng.shuffle(values)
    batches = []
    # The fourth assignment has only six held-out submissions, all already used.
    skips = [5] * 4 if index >= 2 else list(programs)
    for skip, stem in zip(skips, stems, strict=True):
        batch: list[Job] = []
        for i, (domain, idx) in enumerate(
            zip(frames, [q for q in programs if q != skip], strict=True), 1
        ):
            record = json.loads((records / f"{stem}{i}.json").read_bytes())
            note = previous.make_note(f"{prefix}-{stem}", i, record)
            survey = analyze(domain, [frames[domain].pop() for _ in range(5)])
            for writing, name in ((note, functions.pop(0)), (survey, programs[idx].pop(0))):
                op, fn = (("中位数", statistics.median), ("总和", sum), ("最小值", min))[
                    len(batch) // 3 % 3
                ]
                sample = [values.pop() for _ in range(9)]
                text = f"请计算以下数据的{op}，只输出一个数字。\n" + " ".join(map(str, sample))
                answer = format(Decimal(fn(sample)).normalize(), "f")
                batch.extend(
                    [
                        writing,
                        ("stats", text, answer, ""),
                        ("repair", name, previous.digest(pool[name]), ""),
                    ]
                )
        keys = {row[1] for row in batch}
        if len(keys) != 18 or keys & used:
            raise ValueError("duplicate or previously used task")
        used.update(keys)
        batches.append(batch)
    return (json.dumps(batches, ensure_ascii=False, indent=2) + "\n").encode()


def jobs(mode: str) -> list[Job]:
    if mode in FLEX:
        return previous.read_jobs(FLEX_MANIFEST, FLEX.index(mode))
    if mode in CHECKPOINT:
        return previous.read_jobs(CHECKPOINT_MANIFEST, CHECKPOINT.index(mode))
    if mode in GENERATION:
        return previous.read_jobs(NEXT_MANIFEST, GENERATION.index(mode))
    return previous.read_jobs(MANIFEST, DISPATCH.index(mode))


def prepare_projects(path: Path, mode: str) -> None:
    previous.write_projects(path, jobs(mode), projects())


if __name__ == "__main__":
    for modes, path in (
        (DISPATCH, MANIFEST),
        (GENERATION, NEXT_MANIFEST),
        (CHECKPOINT, CHECKPOINT_MANIFEST),
        (FLEX, FLEX_MANIFEST),
    ):
        if (
            generate(
                generation=modes == GENERATION, checkpoint=modes == CHECKPOINT, flex=modes == FLEX
            )
            != path.read_bytes()
            or sum(len(jobs(m)) for m in modes) != 72
        ):
            raise ValueError("changed data")
    print("Four panels of 72 requests verified")
