"""Optional, single-use Docker workers for the live workspace. Use the pinned migration driver."""

from __future__ import annotations

import base64
import importlib
import json
import logging
import os
import queue
import re
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from forgeflow.evaluation.migration_checks import _DRIVER
from forgeflow.evaluation.migration_checks import check_sources as cold_check


def workspace_image() -> str:
    from scripts.migration_agent import pin_image

    image = os.environ.get("FF_WORKSPACE_IMAGE", "python:3.11-slim")
    return image if re.fullmatch("sha256:[0-9a-f]{64}", image) else pin_image(image)


def check_sources(files: dict[str, bytes], checks: dict[str, str], image: str) -> dict[str, str]:
    pool = _pool
    if pool is None or pool.image != image:
        return cold_check(files, checks, image)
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
    payload = json.dumps([{k: base64.b64encode(v).decode() for k, v in files.items()}, checks])
    worker = pool.take(image)
    if worker is None:
        return cold_check(files, checks, image)
    job, process = worker
    if getattr(pool, "framed", False):
        try:
            return _results(worker, payload, checks)
        finally:
            pool.retire(worker)
    try:
        stdout, stderr = process.communicate(payload.encode() + b"\n", timeout=45)
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, process.args, stdout, stderr)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        subprocess.run(["docker", "rm", "-f", job], capture_output=True, timeout=12)
        raise
    finally:
        pool.refill()
    errors = json.loads(stdout)
    if errors.keys() != checks.keys() or not all(isinstance(x, str) for x in errors.values()):
        raise ValueError("incomplete checks")
    return errors


def _results(worker: Worker, payload: str, checks: dict[str, str]) -> dict[str, str]:
    """Await the parent driver's complete verdict, independently of docker --rm."""
    name, process = worker
    assert process.stdin is not None and process.stdout is not None
    tag = uuid.uuid4().hex
    expired = threading.Event()

    def stop() -> None:
        expired.set()
        process.kill()

    timer = threading.Timer(45, stop)
    timer.start()
    try:
        process.stdin.write((tag + "\n" + payload + "\n").encode())
        process.stdin.flush()
        line = process.stdout.readline(1024 + len(payload) + 8192 * len(checks))
        end = process.stdout.readline(len(tag) + 2)
    finally:
        timer.cancel()
        timer.join()
        if expired.is_set():
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=12)
            raise subprocess.TimeoutExpired(process.args, 45)
    if process.poll() not in (None, 0) or not line.endswith(b"\n") or end != tag.encode() + b"\n":
        raise ValueError("incomplete worker frame")
    errors = json.loads(line)
    if (
        not isinstance(errors, dict)
        or errors.keys() != checks.keys()
        or not all(isinstance(x, str) for x in errors.values())
    ):
        raise ValueError("incomplete checks")
    return errors


_EMPTY_CHILDREN = """
def new_child():
    return subprocess.Popen([sys.executable,'-I','-B','-'], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
children=[new_child(),new_child()]
def run_check(program):
    child=children.pop() if children else new_child()
    try:
        stdout,stderr=child.communicate(program.encode(), timeout=8)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate()
        raise
    return subprocess.CompletedProcess(child.args,child.returncode,stdout,stderr)
"""


def _command(image: str, *, framed: bool = False) -> tuple[str, list[str]]:
    job = "evo-check-" + uuid.uuid4().hex
    driver = _DRIVER
    startup = ""
    if framed:
        # The nonce goes only to the parent. The children never inherit the
        # parent's stdin. Nothing is acknowledged on timeout or driver failure.
        if os.getenv("FF_WORKSPACE_FAST_START") == "1":
            # Keep the pinned driver's setup, verdict and completion marker.
            # Each isolated child reads exactly one program and then sees EOF.
            startup = _EMPTY_CHILDREN
            before, call, rest = driver.partition("    p=subprocess.run(")
            _, verdict, after = rest.partition("    if p.returncode")
            if not call or not verdict:
                raise RuntimeError("unsupported check driver")
            driver = before + "    p=run_check(program)\n" + verdict + after
        driver += "\nprint(tag, flush=True)\n"
    return job, [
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
        "import io, sys, base64, json, subprocess, pathlib\n"
        + startup
        + "print('ready',flush=True)\n"
        + ("tag=sys.stdin.buffer.readline().decode().strip()\n" if framed else "")
        + "sys.stdin=io.StringIO(sys.stdin.buffer.readline().decode())\n"
        + driver,
    ]


def _launch(cmd: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )


Worker = tuple[str, subprocess.Popen[bytes]]


def _discard(worker: Worker) -> None:
    name, process = worker
    try:
        # EOF before any payload ends an unused driver. Docker --rm removes it.
        process.communicate(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=12)


class SingleUseChecks:
    """Each isolated interpreter receives exactly one payload over stdin, then exits."""

    def __init__(self, image: str, size: int) -> None:
        if not re.fullmatch("sha256:[0-9a-f]{64}", image) or not 1 <= size <= 16:
            raise ValueError("invalid worker configuration")
        self.image = image
        self.framed = os.getenv("FF_WORKSPACE_CHECK_FRAMES") == "1"
        # A just-retired worker is already being replaced. Give the replacement
        # one short startup window before paying for a competing Docker launch.
        self.refill_wait = 0.8 if self.framed and os.getenv("FF_WORKSPACE_FAST_START") == "1" else 0
        self.ready: queue.SimpleQueue[Worker] = queue.SimpleQueue()
        self.closed = threading.Event()
        self.loaders = ThreadPoolExecutor(
            max_workers=min(4, size), thread_name_prefix="check-start"
        )
        started = [self.loaders.submit(self._fill) for _ in range(size)]
        for future in started:
            future.result()
        self.loaders.shutdown()
        # Limit background docker startup pressure on checks already running.
        paired = self.refill_wait and os.getenv("FF_WORKSPACE_PARALLEL_REWRITE") == "1"
        self.loaders = ThreadPoolExecutor(
            max_workers=min(size, 2) if paired else 1, thread_name_prefix="check-refill"
        )

    def _fill(self) -> None:
        if self.closed.is_set():
            return
        job, cmd = _command(self.image, framed=self.framed)
        try:
            process = _launch(cmd)
            timer = threading.Timer(30, process.kill)
            timer.start()
            try:
                assert process.stdout is not None
                if process.stdout.readline().strip() != b"ready":
                    _discard((job, process))
                    raise RuntimeError("check worker not ready")
            finally:
                timer.cancel()
            self.ready.put((job, process))
        except (OSError, RuntimeError, subprocess.SubprocessError):
            logging.getLogger(__name__).exception(
                "check startup failed, falling back to docker run"
            )

    def take(self, image: str) -> Worker | None:
        if image != self.image or self.closed.is_set():
            return None
        try:
            item = self.ready.get(timeout=self.refill_wait)
        except queue.Empty:
            return None
        if item[1].poll() is not None:
            _discard(item)
            self.refill()
            return None
        return item

    def retire(self, worker: Worker) -> None:
        def finish() -> None:
            if self.refill_wait:
                # The frame already consumed this worker's only input. Docker
                # can start its replacement while the old CLI drains and exits.
                try:
                    self._fill()
                finally:
                    _discard(worker)
                return
            _discard(worker)
            self._fill()

        try:
            self.loaders.submit(finish)
        except RuntimeError:
            _discard(worker)

    def refill(self) -> None:
        # Wait for the consumed interpreter to exit before starting its replacement.
        if not self.closed.is_set():
            try:
                self.loaders.submit(self._fill)
            except RuntimeError:
                if not self.closed.is_set():
                    raise

    def close(self) -> None:
        self.closed.set()
        # Queued retirements still own one-shot processes. Let them reap each one.
        self.loaders.shutdown(wait=True, cancel_futures=not self.framed)
        with ThreadPoolExecutor(max_workers=4) as closer:
            while True:
                try:
                    item = self.ready.get_nowait()
                except queue.Empty:
                    break
                closer.submit(_discard, item)


_pool: SingleUseChecks | None = None


def can_overlap(image: str) -> bool:
    pool = _pool
    return bool(pool and pool.image == image and pool.ready.qsize() >= 2)


def start_checks() -> None:
    global _pool
    count = int(os.environ.get("FF_WORKSPACE_CHECK_SLOTS", "0"))
    if count and _pool is None:
        # Load handlers once at service startup. No task or project data is read.
        for module in (
            "forgeflow.runtime.repair_context",
            "forgeflow.runtime.verified_repairs",
            "forgeflow.runtime.workspace_learning",
            "forgeflow.runtime.grounded",
            "forgeflow.runtime.measurements",
            "forgeflow.experience.transformations",
            "scripts.migration_agent",
        ):
            importlib.import_module(module)
        _pool = SingleUseChecks(workspace_image(), count)


def stop_checks() -> None:
    global _pool
    pool, _pool = _pool, None
    if pool:
        pool.close()
