import io
import json
from types import SimpleNamespace

import pytest

from forgeflow.evaluation import workspace_checks as checks


@pytest.mark.parametrize(
    ("size", "enabled", "workers"), [(1, True, 1), (4, True, 2), (4, False, 1)]
)
def test_bounded_refill_for_parallel_repairs(monkeypatch, size, enabled, workers):
    for flag in ("CHECK_FRAMES", "FAST_START"):
        monkeypatch.setenv("FF_WORKSPACE_" + flag, "1")
    monkeypatch.setenv("FF_WORKSPACE_PARALLEL_REWRITE", str(int(enabled)))
    monkeypatch.setattr(checks.SingleUseChecks, "_fill", lambda self: None)
    pool = checks.SingleUseChecks("sha256:" + "c" * 64, size)
    try:
        assert pool.loaders._max_workers == workers
    finally:
        pool.close()


def test_empty_fast_pool_waits_for_a_fresh_worker_only_for_the_pinned_image(monkeypatch):
    monkeypatch.setenv("FF_WORKSPACE_FAST_START", "1")
    monkeypatch.setenv("FF_WORKSPACE_CHECK_FRAMES", "1")
    monkeypatch.setattr(checks.SingleUseChecks, "_fill", lambda self: None)
    image = "sha256:" + "a" * 64
    pool = checks.SingleUseChecks(image, 1)
    worker = ("fresh", SimpleNamespace(poll=lambda: None))
    delays = []

    def get(timeout):
        delays.append(timeout)
        if len(delays) == 1:
            return worker
        raise checks.queue.Empty

    try:
        monkeypatch.setattr(
            pool, "ready", SimpleNamespace(get=get, get_nowait=pool.ready.get_nowait)
        )
        assert pool.take("other") is None and not delays
        assert pool.take(image) is worker
        assert pool.take(image) is None
        assert len(delays) == 2 and all(0 < t <= 1 for t in delays)
    finally:
        pool.close()
    assert pool.take(image) is None and len(delays) == 2


@pytest.mark.parametrize(
    "response",
    [
        ["wrong", {"ex": "", "test": ""}],
        ["key", {"ex": ""}],
        ["key", {"ex": "", "test": 1}],
        ["key", {"ex": "", "test": "", "more": ""}],
    ],
)
def test_frame_must_match_each_check(monkeypatch, response):
    monkeypatch.setattr(checks.uuid, "uuid4", lambda: SimpleNamespace(hex="key"))
    proc = SimpleNamespace(
        stdin=io.BytesIO(),
        stdout=io.BytesIO((json.dumps(response[1]) + "\n" + response[0] + "\n").encode()),
        poll=lambda: None,
        kill=lambda: None,
    )
    with pytest.raises(ValueError, match="incomplete"):
        checks._results(("job", proc), "{}", {"ex": "pass", "test": "pass"})


@pytest.mark.parametrize("ended,returncode", [(False, None), (True, 1), (True, None)])
def test_worker_reaped_even_if_frame_incomplete(monkeypatch, ended, returncode):
    monkeypatch.setattr(checks.uuid, "uuid4", lambda: SimpleNamespace(hex="key"))
    output = b'{"one":"AssertionError","two":""}\nkey' + (b"\n" if ended else b"")
    process = SimpleNamespace(
        stdin=io.BytesIO(), stdout=io.BytesIO(output), poll=lambda: returncode, kill=lambda: None
    )
    image = "sha256:" + "b" * 64
    retired = []
    pool = SimpleNamespace(
        image=image, take=lambda _: ("job", process), retire=retired.append, framed=True
    )
    monkeypatch.setattr(checks, "_pool", pool)
    args = ({"m.py": b"pass"}, {"one": "assert False", "two": "pass"}, image)
    if ended and returncode is None:
        assert checks.check_sources(*args) == {"one": "AssertionError", "two": ""}
    else:
        with pytest.raises(ValueError):
            checks.check_sources(*args)
    assert retired == [("job", process)]


def test_fast_workers_start_without_input_and_run_each_check_once(tmp_path, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("FF_WORKSPACE_FAST_START", "1")
    _, args = checks._command("sha256:" + "a" * 64, framed=True)
    script = args[-1]
    assert "subprocess.run(" not in script and "Popen(" in script
    assert "Popen(" not in checks._command("image")[1][-1]
    # Only this local unit fixture executes here. Untrusted workloads use Docker.
    payload = [
        {},
        {
            # Match the Linux image's LF marker on a Windows test host.
            "first": "sys.stdout.reconfigure(newline=chr(10)); import builtins; builtins._state = 42",
            "second": "sys.stdout.reconfigure(newline=chr(10)); import builtins; assert not hasattr(builtins, '_state')",
            "overflow": "raise ValueError('example')",
        },
    ]
    response = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script],
        cwd=tmp_path,
        text=True,
        input="abc\n" + json.dumps(payload) + "\n",
        capture_output=True,
        check=True,
        timeout=15,
    )
    start, line, end = response.stdout.splitlines()
    assert (start, end) == ("ready", "abc")
    assert json.loads(line) == {"first": "", "second": "", "overflow": "ValueError: example"}
