"""Export one frozen variant for SWE-bench or count an official harness report separately."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from forgeflow.evaluation.repair import digest


def official_counts(ids: list[str], report: dict[str, Any]) -> dict[str, Any]:
    cases = set(ids)
    if not cases or len(cases) != len(ids):
        raise ValueError("invalid case list")
    solved = set(report.get("resolved_ids", []))
    failed = set(report.get("unresolved_ids", []))
    errors = set().union(
        *(
            report.get(k, [])
            for k in (
                "empty_patch_ids",
                "incomplete_ids",
                "error_ids",
                "infra_failure_ids",
                "ambiguous_failure_ids",
            )
        )
    )
    if (solved & (failed | errors)) or (solved | failed | errors) - cases:
        raise ValueError("contradictory or unrelated results")
    if "submitted_ids" in report and set(report["submitted_ids"]) != cases:
        raise ValueError("different submission")
    return dict(
        total=len(ids),
        solved=len(solved),
        rate=len(solved) / len(ids),
        unknown=sorted(cases - solved - (failed - errors)),
        source="external_harness",
        release_eligible=False,
    )


def export(
    root: Path, out: Path, variant: str, manifest: dict[str, Any], rows: list[dict[str, Any]]
) -> None:
    if variant not in list(manifest["variants"]):
        raise ValueError("unknown variant")
    ids = manifest["ids"]
    selected = {}
    for row in rows:
        if row["variant"] != variant:
            continue
        name = row["instance_id"]
        if name in selected or name not in ids or row["model"] != manifest["model"]:
            raise ValueError("invalid prediction")
        folder = root / f"{ids.index(name):04d}-{variant}"
        patch = (folder / "patch.diff").read_bytes()
        if (
            digest(patch) != row["patch_hash"]
            or {**json.loads((folder / "receipt.json").read_bytes()), "variant": variant} != row
        ):
            raise ValueError("modified patch or receipt")
        selected[name] = patch.decode()
    if len(set(ids)) != len(ids) or not ids:
        raise ValueError("invalid case list")
    with out.open("x", encoding="utf8") as stream:
        for name in ids:
            stream.write(
                json.dumps(
                    dict(
                        instance_id=name,
                        model_name_or_path=manifest["model"],
                        model_patch=selected.get(name, ""),
                    )
                )
                + "\n"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--variant", choices=list("ABCDEF"), default="F")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--export", type=Path)
    mode.add_argument("--official-report", type=Path)
    args = parser.parse_args()
    frozen = json.loads((args.directory / "experiment.json").read_bytes())
    if args.export:
        lines = (args.directory / "results.jsonl").read_bytes().splitlines()
        export(
            args.directory, args.export, args.variant, frozen, [json.loads(line) for line in lines]
        )
    else:
        print(
            json.dumps(
                official_counts(frozen["ids"], json.loads(args.official_report.read_bytes()))
            )
        )
