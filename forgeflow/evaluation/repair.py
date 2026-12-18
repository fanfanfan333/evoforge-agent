"""Rebuild a Python issue from immutable git blobs and evaluate a locked patch."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path, PurePosixPath
from typing import Any


def adjudicate(before: dict[str, str], after: dict[str, str], targets: list[str]) -> str:
    if not targets or not before or before.keys() != after.keys():
        return "unmeasured"
    if any(s not in {"passed", "failed"} for s in (*before.values(), *after.values())):
        return "unmeasured"
    if not set(targets) <= before.keys():
        return "unmeasured"
    if any(before[t] != "failed" for t in targets):
        return "not_reproduced"
    if any(before[t] == "passed" and after[t] != "passed" for t in before):
        return "regression"
    return "verified" if all(s == "passed" for s in after.values()) else "failed"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(repo: Path, *args: str, index: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        input=data,
        capture_output=True,
        check=True,
        env={**os.environ, "GIT_INDEX_FILE": index},
        timeout=60,
    ).stdout


def materialize(
    repo: Path, sha: str, files: list[str], editable: list[str], patch: bytes = b""
) -> dict[str, bytes]:
    """Operate on a throwaway index. Never check out repository hooks or symlinks."""
    if not re.fullmatch("[0-9a-f]{40}", sha) or not editable or not set(editable) <= set(files):
        raise ValueError("need exact commit and explicit edit scope")
    for path in files:
        if (
            not re.fullmatch(r"[a-zA-Z0-9_./-]+\.py", path)
            or path.startswith(("/", "-"))
            or ".." in path
            or ".git" in PurePosixPath(path).parts
            or str(PurePosixPath(path)) != path
            or path == "test_contract.py"
        ):
            raise ValueError("invalid source path")
        if path in editable and any(
            p in ("tests", "test", "conftest.py") or p.startswith("test_")
            for p in PurePosixPath(path).parts
        ):
            raise ValueError("tests are immutable")
    if len(patch) > 512_000 or len(files) > 1000:
        raise ValueError("snapshot budget exceeded")
    with tempfile.TemporaryDirectory() as tmp:

        def git(*args: str, data: bytes | None = None) -> bytes:
            return _git(repo, *args, index=str(Path(tmp) / "idx"), data=data)

        git("read-tree", sha)
        if patch:
            git("apply", "--cached", "--whitespace=nowarn", "-", data=patch)
            changed = git("diff", "--cached", "--no-renames", "--name-only", "-z", sha)
            paths = set(changed.decode().rstrip("\0").split("\0"))
            if not paths <= set(editable):
                raise ValueError("patch changed files outside edit scope")
        result: dict[str, bytes] = {}
        size = 0
        for line in git("ls-files", "--stage", "-z", "--", *files).decode().split("\0"):
            if not line:
                continue
            meta, name = line.split("\t", 1)
            mode, blob, _ = meta.split()
            if mode != "100644" or name not in files:
                raise ValueError("need ordinary files")
            size += int(git("cat-file", "-s", blob))
            if size > 16_000_000:
                raise ValueError("snapshot too large")
            result[name] = git("cat-file", "blob", blob)
        if set(result) != set(files):
            raise ValueError("missing input files")
        return result


# Only a trusted operator supplies the contract and the pinned image, never the agent.
_DRIVER = """
import json,sys,tarfile,subprocess,xml.etree.ElementTree as ET
with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as bundle:
    bundle.extractall(filter="data")
r=subprocess.run([sys.executable,"-m","pytest","-q","-p","no:cacheprovider",
                  "--junitxml=/tmp/report.xml","test_contract.py"],
                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
if r.returncode not in (0,1):
    sys.exit(12)
cases={}
for case in ET.parse("/tmp/report.xml").iter("testcase"):
    name=case.attrib["name"]
    if name in cases:
        sys.exit(13)
    cases[name]=next((status for child,status in [("error","error"),("skipped","skipped"),
        ("failure","failed")] if case.find(child) is not None),"passed")
if bool(r.returncode) != any(x!="passed" for x in cases.values()):
    sys.exit(14)
print(json.dumps(cases))
"""


def isolated_tests(
    files: dict[str, bytes], contract: bytes, image: str, timeout: int = 90
) -> dict[str, str]:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("image must be pinned by local ID")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as bundle:
        for path, content in {**files, "test_contract.py": contract}.items():
            entry = tarfile.TarInfo(path)
            entry.size = len(content)
            bundle.addfile(entry, io.BytesIO(content))
    name = "ff-verify-" + uuid.uuid4().hex
    cmd = [
        "docker",
        "run",
        "--name",
        name,
        "--rm",
        "-i",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=768m",
        "--cpus=1",
        "--pids-limit=96",
        "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=128m,mode=1777",
        "-w",
        "/tmp",
        "-e",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
        "--entrypoint=python",
        image,
        "-I",
        "-B",
        "-c",
        _DRIVER,
    ]
    try:
        raw = subprocess.run(
            cmd, input=buf.getvalue(), timeout=timeout, check=True, capture_output=True
        ).stdout
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], timeout=15, capture_output=True)
        raise
    return dict(json.loads(raw))


def verify(
    repo: Path,
    sha: str,
    files: list[str],
    editable: list[str],
    patch: bytes,
    contract: bytes,
    targets: list[str],
    image: str,
) -> dict[str, Any]:
    baseline = materialize(repo, sha, files, editable)
    change = materialize(repo, sha, files, editable, patch)
    before = isolated_tests(baseline, contract, image)
    after = isolated_tests(change, contract, image)
    return dict(
        sha=sha,
        image=image,
        contract_hash=digest(contract),
        patch_hash=digest(patch),
        before=before,
        after=after,
        targets=targets,
        outcome=adjudicate(before, after, targets) if patch else "unmeasured",
    )
