"""Execute operator-authored functional checks against a fresh Python source tree."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import uuid
from pathlib import PurePosixPath

from forgeflow.skills.import_migration import Move


def probe_symbols(module: str, target: str, names: list[str], *, image: str) -> tuple[str, ...]:
    """Check the candidate destination in the target image without the project on sys.path."""
    Move(module, target, tuple(names))
    checks = {
        name: (
            "from importlib import import_module\n"
            f"src=import_module({module!r})\n"
            f"assert not hasattr(src,{name!r})\n"
            f"dst=import_module({target!r})\n"
            f"assert hasattr(dst,{name!r})"
        )
        for name in names
    }
    result = check_sources({"_empty.py": b""}, checks, image)
    return tuple(k for k in names if not result[k])


_DRIVER = r"""
import base64,json,sys,subprocess,pathlib
files, checks=json.load(sys.stdin)
for name,data in files.items():
    path=pathlib.Path(name)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(base64.b64decode(data))
results={}
for key,code in checks.items():
    # Keep imports in the child interpreter. Never run a package installer or setup.py.
    program="import sys\nsys.path.insert(0,'/tmp')\n"+code+"\nprint('__evo_complete__')"
    p=subprocess.run([sys.executable,'-I','-B','-c',program],timeout=8,
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode not in (0,1) or (p.returncode==0 and not p.stdout.endswith(b'__evo_complete__\n')):
        raise RuntimeError("unmeasured")
    lines=p.stderr.decode(errors='replace').strip().splitlines()
    results[key]=((lines[-1][:512] if lines else 'failed') if p.returncode else '')
print(json.dumps(results))
"""


def check_sources(files: dict[str, bytes], checks: dict[str, str], image: str) -> dict[str, str]:
    if not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("pin the image by local ID")
    if not files or not checks or sum(map(len, files.values())) > 12_000_000:
        raise ValueError("missing or oversized source or checks")
    if not isinstance(checks, dict) or any(
        not isinstance(v, str) or not v.strip() for v in checks.values()
    ):
        raise ValueError("empty or invalid checks")
    for key in files:
        path = PurePosixPath(key)
        if (
            path.is_absolute()
            or ".." in path.parts
            or str(path) != key
            or not re.fullmatch(r"[\w./-]+\.py", key, re.ASCII)
        ):
            raise ValueError("unsafe module path")
    job = "evo-check-" + uuid.uuid4().hex
    cmd = [
        "docker",
        "run",
        "--rm",
        "--name",
        job,
        "-i",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=512m",
        "--cpus=1",
        "--pids-limit=48",
        "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=64m,mode=1777",
        "-w",
        "/tmp",
        "--entrypoint=python",
        image,
        "-I",
        "-B",
        "-c",
        _DRIVER,
    ]
    payload = json.dumps([{k: base64.b64encode(v).decode() for k, v in files.items()}, checks])
    try:
        raw = subprocess.run(
            cmd, input=payload.encode(), timeout=45, capture_output=True, check=True
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", job], capture_output=True, timeout=12)
        raise
    errors = json.loads(raw.stdout)
    if errors.keys() != checks.keys() or not all(isinstance(x, str) for x in errors.values()):
        raise ValueError("incomplete checks")
    return errors
