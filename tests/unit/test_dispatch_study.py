from collections import Counter

import pytest

from scripts import concurrent_study, decode_holdout


def test_frozen_dispatch_batches_do_not_reuse_old_tasks():
    seen = {
        item[1]
        for mode in ("mixed", "extended", "extra", *decode_holdout.SEALED, *decode_holdout.STREAM)
        for item in concurrent_study.cases(mode)
    }
    assert len(decode_holdout.DISPATCH) == 4
    digests = set()
    for mode in decode_holdout.DISPATCH:
        rows = concurrent_study.cases(mode)
        assert Counter(r[0] for r in rows) == {"writing": 6, "stats": 6, "repair": 6}
        assert sum(r[1].startswith("ref-") for r in rows) == 3
        assert sum(r[1].startswith("mbpp-") for r in rows) == 3
        for kind, request, expected, _ in rows:
            assert request not in seen
            seen.add(request)
            if kind == "repair":
                assert len(bytes.fromhex(expected)) == 32 and expected not in digests
                digests.add(expected)
    assert len(digests) == 24


def test_dispatch_manifest_rejects_byte_changes(tmp_path, monkeypatch):
    from scripts import dispatch_inputs as inputs

    file = tmp_path / "changed.json"
    file.write_bytes(inputs.MANIFEST.read_bytes() + b" ")
    file.with_suffix(".sha256").write_bytes(inputs.MANIFEST.with_suffix(".sha256").read_bytes())
    monkeypatch.setattr(inputs, "MANIFEST", file)
    with pytest.raises(ValueError, match="changed tasks"):
        concurrent_study.cases(decode_holdout.DISPATCH[0])


@pytest.mark.parametrize("group", ["GENERATION", "CHECKPOINT"])
def test_generation_panel_excludes_every_previously_used_request_and_task(group):
    modes = getattr(decode_holdout, group)
    old = {
        r[1]
        for mode in decode_holdout.ALL_BATCHES + ("mixed", "extra", "extended")
        if mode not in modes
        for r in concurrent_study.cases(mode)
    }
    new = [r for m in modes for r in concurrent_study.cases(m)]
    assert set(modes) <= set(decode_holdout.ALL_BATCHES)
    assert {r[1] for r in new}.isdisjoint(old)
    assert len({r[1] for r in new}) == 72
    assert Counter(r[0] for r in new) == {"writing": 24, "stats": 24, "repair": 24}
    function_ids = [int(r[1][5:]) for r in new if r[1].startswith("mbpp-")]
    assert len(function_ids) == 12 and all(11 <= i <= 510 for i in function_ids)
    assert sum(r[1].startswith("ref-wrong_") for r in new) == 12
    assert len({r[2] for r in new if r[0] == "repair"}) == 24
    previous = {
        r[2]
        for mode in decode_holdout.DISPATCH + decode_holdout.GENERATION
        if mode not in modes
        for r in concurrent_study.cases(mode)
        if r[0] == "repair"
    }
    assert previous.isdisjoint({r[2] for r in new if r[0] == "repair"})
