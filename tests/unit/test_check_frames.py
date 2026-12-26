import io
import json
from types import SimpleNamespace

import pytest

from forgeflow.evaluation import workspace_checks as checks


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
