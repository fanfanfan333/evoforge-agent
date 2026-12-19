"""Recheck every previously pinned release, retaining the original image, tests and history."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

from forgeflow.evaluation.migration_checks import check_sources, probe_symbols
from forgeflow.runtime.verified_repairs import recover
from scripts.migration_agent import propose
from scripts.migration_study import sources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--cache", type=Path, default=Path(".pytest_cache/legacy-release"))
    parser.add_argument("--image", help="Override the historical image with another local image ID")
    args = parser.parse_args()
    root = Path("docs/quality/evolution/migrations/checked")
    plan = json.loads((root / "plan.json").read_bytes())
    history = (root / "learned/history.json").read_text(encoding="utf8")
    image = args.image or plan["image"]

    def run(index: int) -> dict[str, Any]:
        case = plan["test"][index]
        before = next(
            row
            for row in json.loads((root / f"case-{index:02d}.json").read_bytes())
            if row["arm"] == "learned"
        )
        files, deps = sources(case, args.cache)
        result, _ = recover(
            files,
            lambda src: check_sources({**deps, **src}, case["checks"], image),
            propose,
            history,
            partial(probe_symbols, image=image),
        )
        if before["case"] != case["id"] or result.report["source"] != before["source"]:
            raise ValueError("release changed")
        print(case["id"], before["outcome"], result.report["outcome"], flush=True)
        return dict(case=case["id"], previous=before["outcome"], **result.report)

    with ThreadPoolExecutor(3) as pool:
        records = list(pool.map(run, reversed(range(len(plan["test"])))))
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_bytes((json.dumps(dict(image=image, records=records), indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
