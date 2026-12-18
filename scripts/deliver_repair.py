"""Local operator CLI. Without --approve this never makes a GitHub request."""

import argparse
import json
import os
from pathlib import Path

import httpx

from forgeflow.evaluation.delivery import approval_key, deliver
from forgeflow.evaluation.repair import materialize, verify


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("manifest", type=Path)
    p.add_argument("patch", type=Path)
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--image", required=True)
    p.add_argument("--tenant", required=True)
    p.add_argument("--actor", required=True)
    p.add_argument("--repository", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--approve")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--verify-draft", action="store_true", help="Verify an existing PR using GET only"
    )
    mode.add_argument(
        "--bundle", type=Path, help="Write a local Git draft instead of contacting GitHub"
    )
    args = p.parse_args()
    manifest = args.manifest.read_bytes()
    case = json.loads(manifest)
    contract = args.manifest.with_name(case["contract"]).read_bytes()
    patch = args.patch.read_bytes()
    inputs = (args.repo, case["sha"], case["files"], case["editable"])
    receipt = verify(*inputs, patch, contract, case["targets"], args.image)
    if receipt["outcome"] != "verified":
        raise ValueError("independent validation failed")
    scope = dict(
        tenant=args.tenant,
        actor=args.actor,
        repository=args.repository,
        branch=args.branch,
        base=case["sha"],
        issue=args.issue,
        patch=patch,
        contract=manifest + contract + args.image.encode(),
    )
    key = approval_key(**scope)
    print(json.dumps({"approval": key, "verification": receipt}))
    if not args.approve:
        return
    old = materialize(*inputs)
    new = materialize(*inputs, patch)
    changed = {k: v for k, v in new.items() if old[k] != v}
    if not changed:
        raise ValueError("no source changes")
    if args.verify_draft:
        from forgeflow.evaluation.delivery import approved_tree, verify_draft

        tree = approved_tree(args.repo, case["sha"], patch)
        token = os.environ.get("GITHUB_TOKEN")
        headers = {"Authorization": "Bearer " + token} if token else {}
        with httpx.Client(base_url="https://api.github.com", timeout=25, headers=headers) as client:
            print(json.dumps(verify_draft(client, scope, args.approve, tree)))
        return
    if args.bundle:
        from forgeflow.evaluation.delivery import local_bundle

        if args.approve != key:
            raise ValueError("approval changed")
        print(
            json.dumps(
                local_bundle(
                    args.repo, case["sha"], changed, "codex/repair-" + key[:24], args.bundle
                )
            )
        )
        return
    with httpx.Client(
        base_url="https://api.github.com",
        timeout=25,
        headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]},
    ) as client:
        print(json.dumps(deliver(client, scope=scope, files=changed, approval=args.approve)))


if __name__ == "__main__":
    main()
