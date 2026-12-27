from collections import Counter

import pytest

from scripts import concurrent_study, decode_holdout


def test_stream_cohorts_are_fresh_and_balanced():
    seen = {
        job[1]
        for mode in (*decode_holdout.SEALED, "extended", "extra", "mixed")
        for job in concurrent_study.cases(mode)
    }
    assert len(decode_holdout.STREAM) == 4
    for mode in decode_holdout.STREAM:
        rows = concurrent_study.cases(mode)
        assert rows == decode_holdout.cases(mode)
        assert Counter(j[0] for j in rows) == {"writing": 6, "repair": 6, "stats": 6}
        assert sum(j[1].startswith("ref-") for j in rows) == 3
        assert sum(j[1].startswith("mbpp-") for j in rows) == 3
        for _, prompt, _, _ in rows:
            assert prompt not in seen
            seen.add(prompt)


def test_stream_cohort_rejects_modified_manifest(monkeypatch, tmp_path):
    from scripts import stream_inputs as study

    altered = tmp_path / "inputs.json"
    altered.write_bytes(study.MANIFEST.read_bytes() + b" ")
    altered.with_suffix(".sha256").write_bytes(study.MANIFEST.with_suffix(".sha256").read_bytes())
    monkeypatch.setattr(study, "MANIFEST", altered)
    with pytest.raises(ValueError, match="changed"):
        concurrent_study.cases(decode_holdout.STREAM[0])
