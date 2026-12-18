"""Explicit, operator-approved draft PR delivery for a locally verified patch."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from forgeflow.evaluation.repair import digest


def approval_key(
    *,
    tenant: str,
    actor: str,
    repository: str,
    branch: str,
    base: str,
    issue: int,
    patch: bytes,
    contract: bytes,
) -> str:
    if (
        not tenant
        or not actor
        or not re.fullmatch(r"[\w-]+/[\w.-]+", repository)
        or not re.fullmatch(r"[\w./-]+", branch)
        or ".." in branch
        or not re.fullmatch("[a-f0-9]{40}", base)
        or issue < 1
        or not patch
        or not contract
    ):
        raise ValueError("invalid approval scope")
    return digest(
        json.dumps(
            [tenant, actor, repository, branch, base, issue, digest(patch), digest(contract)]
        ).encode()
    )


def approved_tree(repo: Path, base: str, patch: bytes) -> str:
    """Compute the expected full tree from the already validated patch, without checkout."""
    import tempfile

    from forgeflow.evaluation.repair import _git

    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        _git(repo, "read-tree", base, index=index)
        _git(repo, "apply", "--cached", "--whitespace=nowarn", "-", index=index, data=patch)
        return _git(repo, "write-tree", index=index).decode().strip()


def verify_draft(
    client: httpx.Client, scope: dict[str, Any], approval: str, tree: str
) -> dict[str, Any]:
    """Reconcile a GitHub draft created via any transport, using GET only."""
    if approval_key(**scope) != approval:
        raise ValueError("approval changed")
    path = "/repos/" + scope["repository"]
    head = "codex/repair-" + approval[:24]
    owner = scope["repository"].split("/")[0]
    response = client.get(
        path + "/pulls",
        params={"state": "all", "head": owner + ":" + head, "base": scope["branch"]},
    )
    response.raise_for_status()
    (pr,) = response.json()
    sha = pr["head"]["sha"]
    if (
        pr["draft"] is not True
        or pr["state"] != "open"
        or pr["user"]["login"] != scope["actor"]
        or not re.search(rf"(?m)^Refs #{scope['issue']}\s*$", pr.get("body") or "")
        or pr["head"]["ref"] != head
        or pr["head"]["repo"]["full_name"] != scope["repository"]
        or pr["base"]["ref"] != scope["branch"]
        or pr["base"]["sha"] != scope["base"]
        or not re.fullmatch("[0-9a-f]{40}", sha)
    ):
        raise ValueError("draft scope changed")
    response = client.get(path + "/git/commits/" + sha)
    response.raise_for_status()
    commit = response.json()
    if commit["tree"]["sha"] != tree or [p["sha"] for p in commit["parents"]] != [scope["base"]]:
        raise ValueError("unexpected tree or parent")
    return dict(
        url=pr["html_url"],
        commit=sha,
        tree=tree,
        base=scope["base"],
        reused=True,
        patch_hash=digest(scope["patch"]),
        issue=scope["issue"],
    )


def deliver(
    client: httpx.Client, *, scope: dict[str, Any], files: dict[str, bytes], approval: str
) -> dict[str, Any]:
    """Only called by the local operator CLI after re-verification. No automatic POST retry."""
    key = approval_key(**scope)
    if approval != key:
        raise ValueError("approval changed")
    repo, base, branch = scope["repository"], scope["base"], scope["branch"]
    owner = repo.split("/")[0]
    path = "/repos/" + repo
    head = "codex/repair-" + key[:24]

    def request(method: str, endpoint: str, **kwargs: Any) -> Any:
        response = client.request(method, endpoint, **kwargs)
        response.raise_for_status()
        return response.json()

    def assert_current() -> None:
        if request("GET", path + "/git/ref/heads/" + branch)["object"]["sha"] != base:
            raise ValueError("target branch changed; rerun verification")

    if request("GET", "/user")["login"] != scope["actor"]:
        raise ValueError("authenticated actor changed")
    assert_current()
    issue = request("GET", path + "/issues/" + str(scope["issue"]))
    if issue["state"] != "open" or "pull_request" in issue:
        raise ValueError("expected open issue")
    base_tree = request("GET", path + "/git/commits/" + base)["tree"]["sha"]
    entries = [
        {"path": name, "mode": "100644", "type": "blob", "content": content.decode()}
        for name, content in sorted(files.items())
    ]
    tree = request("POST", path + "/git/trees", json={"base_tree": base_tree, "tree": entries})[
        "sha"
    ]
    ref = client.get(path + "/git/ref/heads/" + head)
    if ref.status_code == 404:
        commit = request(
            "POST",
            path + "/git/commits",
            json={"message": "Repair #" + str(scope["issue"]), "tree": tree, "parents": [base]},
        )["sha"]
        request("POST", path + "/git/refs", json={"ref": "refs/heads/" + head, "sha": commit})
    else:
        ref.raise_for_status()
        commit = ref.json()["object"]["sha"]
    actual = request("GET", path + "/git/commits/" + commit)
    if actual["tree"]["sha"] != tree or [p["sha"] for p in actual["parents"]] != [base]:
        raise ValueError("ref does not match approved tree")
    existing = request(
        "GET", path + "/pulls", params={"state": "all", "head": owner + ":" + head, "base": branch}
    )
    if existing:
        if existing[0]["head"]["sha"] != commit:
            raise ValueError("existing PR changed")
        return {"reused": True, "url": existing[0]["html_url"]}
    assert_current()
    if request("GET", path + "/git/ref/heads/" + head)["object"]["sha"] != commit:
        raise ValueError("repair branch changed")
    pr = request(
        "POST",
        path + "/pulls",
        json={
            "head": head,
            "base": branch,
            "draft": True,
            "title": "Repair #" + str(scope["issue"]),
            "body": f"Refs #{scope['issue']}\n\nVerified patch SHA-256 `{digest(scope['patch'])}`.",
        },
    )
    return {"reused": False, "url": pr["html_url"]}


def local_bundle(
    repo: Path, base: str, files: dict[str, bytes], branch: str, path: Path
) -> dict[str, Any]:
    """Create a portable incremental Git bundle. No checkout, remote or host ref changes."""
    import os
    import subprocess
    import tempfile

    if not re.fullmatch(r"codex/repair-[a-f0-9]{24}", branch) or not re.fullmatch(
        "[a-f0-9]{40}", base
    ):
        raise ValueError("invalid draft scope")
    objects = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-path", "objects"],
        text=True,
    ).strip()
    path = path.absolute()
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        env = {
            **os.environ,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects,
            "GIT_AUTHOR_NAME": "ForgeFlow",
            "GIT_AUTHOR_EMAIL": "review@localhost",
            "GIT_COMMITTER_NAME": "ForgeFlow",
            "GIT_COMMITTER_EMAIL": "review@localhost",
        }

        def git(*args: str, data: bytes | None = None) -> str:
            return (
                subprocess.check_output(["git", "-C", temp, *args], env=env, input=data, timeout=60)
                .decode()
                .strip()
            )

        git("init", "--bare", "--quiet")
        git("read-tree", base)
        for name, content in sorted(files.items()):
            if (
                not re.fullmatch("[a-zA-Z0-9_./-]+", name)
                or ".." in name
                or name.startswith(("/", "-"))
            ):
                raise ValueError("invalid draft file")
            blob = git("hash-object", "-w", "--stdin", data=content)
            git("update-index", "--cacheinfo", "100644", blob, name)
        tree = git("write-tree")
        if tree == git("rev-parse", base + "^{tree}"):
            raise ValueError("empty draft")
        commit = git("commit-tree", tree, "-p", base, "-m", "Draft " + branch)
        ref = "refs/heads/" + branch
        git("update-ref", ref, commit)
        out = Path(temp) / "draft.bundle"
        git("bundle", "create", str(out), ref, "^" + base)
        try:
            os.link(out, path)
        except FileExistsError:
            git("bundle", "unbundle", str(path))
            heads = git("bundle", "list-heads", str(path)).split()
            if (
                len(heads) != 2
                or heads[1] != ref
                or git("show", "-s", "--format=%T %P", heads[0]) != tree + " " + base
            ):
                raise ValueError("existing bundle differs") from None
            return {"reused": True, "commit": heads[0], "branch": branch}
        return {"reused": False, "commit": commit, "branch": branch}
