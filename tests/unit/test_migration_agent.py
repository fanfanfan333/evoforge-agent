from forgeflow.skills.import_migration import Failure, Move, rewrite


def test_repair_does_not_move_neighbors_or_change_literals():
    failure = Failure.parse("ImportError: cannot import name 'Mapping' from 'collections' (/x)")
    assert failure == Failure("collections", "Mapping")
    original = b"from collections import (Mapping as M, Counter)\nlabel = 'collections.Mapping'\n"
    files = {"pack/mod.py": original}
    updated = rewrite(files, Move("collections", "collections.abc", ("Mapping",)))
    assert updated["pack/mod.py"] == (
        b"from collections import Counter\nfrom collections.abc import Mapping as M\n"
        b"label = 'collections.Mapping'\n"
    )
    assert files["pack/mod.py"] == original


def test_attribute_access_is_rewritten_only_for_module_binding():
    move = Move("collections", "collections.abc", ("Mapping",))
    src = b"import collections as c\ncls = c.Mapping\nother = c.Counter\n"
    untouched = b"class X:\n    def f(self,c): return c.Mapping\n"
    files = {"x.py": src, "y.py": untouched}
    after = rewrite(files, move)
    assert b"import collections.abc" in after["x.py"]
    assert b"cls = c.abc.Mapping" in after["x.py"]
    assert b"other = c.Counter" in after["x.py"]
    assert after["y.py"] == untouched
    assert rewrite(after, move) == after


def test_verified_repair_transfers_without_inference_and_unrelated_failure_abstains():
    from forgeflow.runtime.migration import solve
    from forgeflow.skills.import_migration import Library

    library = Library()

    def check(files):
        valid = b"from collections.abc" in next(iter(files.values()))
        return {
            "query": ""
            if valid
            else "ImportError: cannot import name 'Mapping' from 'collections'",
            "control": "",
        }

    def model(issue, names):
        assert names == ["Mapping"]
        return Move(issue.module, "collections.abc", ("Mapping",)), 35

    first = {"first.py": b"from collections import Mapping\n"}
    result = solve(first, check, model, library, learn=True)
    assert result.report["outcome"] == "verified"
    assert result.report["tokens"] == 35
    restored = Library.from_json(library.to_json())

    def no_call(*args):
        raise AssertionError("unexpected inference")

    other = {"new.py": b"from collections import Mapping as Alias\n"}
    after = solve(other, check, no_call, restored, learn=False)
    assert after.report["calls"] == 0
    assert after.files["new.py"] == b"from collections.abc import Mapping as Alias\n"
    assert after.report["outcome"] == "verified"
    assert restored.to_json() == library.to_json()
    unknown = solve(
        other, lambda _: {"query": "ValueError: bad input"}, no_call, restored, learn=True
    )
    assert unknown.report["outcome"] == "unsupported"
    assert restored.to_json() == library.to_json()


def test_failed_skill_is_retired_and_corrected_by_new_verified_plan():
    from forgeflow.runtime.migration import solve
    from forgeflow.skills.import_migration import Library
    from forgeflow.skills.spec_validator import validate_skill_md

    library = Library()
    files = {"m.py": b"from urllib import parse_qs\n"}
    fault = "ImportError: cannot import name 'parse_qs' from 'urllib'"

    def check(fs):
        body = fs["m.py"]
        ok = b"urllib.parse" in body
        return {
            "parse": "" if ok else fault,
            "original": "AssertionError" if b"urllib.request" in body else "",
        }

    def bad(*args):
        return Move("urllib", "urllib.request", ("parse_qs",)), 12

    failed = solve(files, check, bad, library, learn=True)
    assert not library.events and failed.files == files
    library.record("0" * 64, bad()[0], "verified")
    frozen = library.to_json()

    def correct(*args):
        return Move("urllib", "urllib.parse", ("parse_qs",)), 15

    fixed = solve(files, check, correct, library, learn=True)
    assert fixed.report["outcome"] == "verified"
    assert [r["action"] for r in library.events] == ["verified", "retired", "verified"]
    assert "urllib.request" not in library.markdown()
    assert validate_skill_md(library.markdown()).ok
    assert library.to_json() != frozen
    assert fixed.report["attempts"][0]["outcome"] == "regression"
    assert fixed.files["m.py"] == b"from urllib.parse import parse_qs\n"


def test_a_second_project_extends_skill_without_overwriting_prior_symbols():
    from forgeflow.runtime.migration import solve
    from forgeflow.skills.import_migration import Library

    lib = Library()
    lib.record("1" * 64, Move("collections", "collections.abc", ("Mapping",)), "verified")
    src = {"a.py": b"from collections import Mapping, Iterable\n"}

    def check(files):
        import ast

        moved = {
            a.name
            for n in ast.parse(files["a.py"]).body
            if n.module == "collections.abc"
            for a in n.names
        }
        for name in ["Mapping", "Iterable"]:
            if name not in moved:
                return {"read": f"ImportError: cannot import name '{name}' from 'collections'"}
        return {"read": ""}

    def model(issue, names):
        return Move(issue.module, "collections.abc", (issue.name,)), 12

    result = solve(src, check, model, lib, learn=True)
    assert result.report["outcome"] == "verified"
    assert [r["origin"] for r in result.report["attempts"]] == ["skill", "model"]
    assert set(lib.active("collections")) == {"Mapping", "Iterable"}
    assert result.report["revision_before"] != result.report["revision_after"]
    snapshot = lib.to_json()
    replay = solve(src, check, model, lib, learn=True)
    assert lib.to_json() == snapshot
    assert replay.report["outcome"] == "verified"


def test_transfer_to_unseen_member_needs_two_distinct_sources_and_runtime_proof():
    from forgeflow.skills.import_migration import Library

    issue = Failure("collections", "Iterable")
    lib = Library()
    for rev, key in enumerate(["Mapping", "MutableMapping"]):
        lib.record(str(rev) * 64, Move("collections", "collections.abc", (key,)), "verified")
        if rev == 0:
            assert lib.infer_target(issue) is None
    assert lib.infer_target(issue) == "collections.abc"
    lib.record("a" * 64, Move("collections", "collections.abc", ("Mapping",)), "retired")
    assert lib.infer_target(Failure("collections", "Mapping")) is None
    assert lib.infer_target(Failure("other", "Iterable")) is None


def test_runtime_verification_skips_unmoved_names_for_both_cold_and_learned():
    from forgeflow.runtime.migration import solve
    from forgeflow.skills.import_migration import Library

    lib = Library()

    def test(files):
        ok = (
            b"from collections import Counter" in files["a.py"]
            and b"from collections.abc import Iterable" in files["a.py"]
        )
        return {
            "check": "" if ok else "ImportError: cannot import name 'Iterable' from 'collections'"
        }

    files = {"a.py": b"from collections import Iterable, Counter\n"}

    def probe(module, target, names):
        assert target == "collections.abc" and names == ["Counter", "Iterable"]
        return ("Iterable",)

    def model(issue, names):
        return Move("collections", "collections.abc", tuple(names)), 14

    cold = solve(files, test, model, lib, learn=False, probe=probe)
    assert cold.report["outcome"] == "verified" and cold.report["calls"] == 1
    for rev, name in enumerate(["Mapping", "Sequence"]):
        lib.record(str(rev) * 64, Move("collections", "collections.abc", (name,)), "verified")
    warm = solve(files, test, model, lib, learn=False, probe=probe)
    assert warm.files == cold.files
    assert warm.report["calls"] == 0 and warm.report["attempts"][0]["origin"] == "transfer"
    assert warm.report["probes"] == 1


def test_real_receipts_include_failures_and_reject_a_changed_test_verdict(tmp_path):
    import json
    import shutil
    from pathlib import Path

    import pytest

    from scripts.migration_report import report

    base = Path("docs/quality/evolution/migrations")
    for p in [*base.glob("*.json"), base / "learned", base / "first"]:
        if p.is_dir():
            shutil.copytree(p, tmp_path / p.name)
        else:
            shutil.copy(p, tmp_path)
    recorded = report(tmp_path)
    assert recorded["all"]["cold"]["verified"] == 14
    assert recorded["all"]["learned"]["verified"] == 17
    assert recorded["all"]["learned"]["lost"] == ["funcy@1.10"]
    assert recorded["all"]["learned"]["accepted"] is False
    receipt = tmp_path / "case-00.json"
    data = json.loads(receipt.read_bytes())
    data[0]["attempts"][-1]["result"]["use"] = "failed"
    receipt.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="verdict"):
        report(tmp_path)
    data = json.loads((base / receipt.name).read_bytes())
    manual = next(r for r in data if r["arm"] == "manual")
    manual["attempts"][0]["origin"] = "transfer"
    receipt.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="origin"):
        report(tmp_path)


def test_checked_study_pins_the_plan_and_separates_unseen_tasks():
    import json
    from pathlib import Path

    from forgeflow.evaluation.repair import digest
    from scripts.migration_report import report

    root = Path("docs/quality/evolution/migrations")
    for folder, expected in [
        (root, "473e68aa2d65c850aa343b7fa3d5948d5b488678644e2f716b9f2b507b23f053"),
        (root / "checked", "0e6578e6743e78c48f4b621bf6c92f98a4893a2a86ed92a678e05897b9fbb07f"),
    ]:
        recorded = report(folder)
        assert recorded == json.loads((folder / "report.json").read_bytes())
        assert recorded["plan_sha256"] == expected
        assert recorded["controls"] == ["toolz@0.9.0"]
    first = json.loads((root / "plan.json").read_bytes())
    second = json.loads((root / "checked/plan.json").read_bytes())
    assert first["train"] == second["train"]
    old = {c["id"] for c in first["test"]}
    assert {c["id"] for c in second["test"]} - old == set(second["fresh"])
    assert not old.intersection(second["fresh"])
    for path, sha in second["code"].items():
        assert digest(Path(path).read_bytes()) == sha
    assert recorded["fresh"]["learned"]["total"] == 9
    assert recorded["fresh"]["learned"]["unresolved"] == [
        "configparser@3.5.0",
        "requests-toolbelt@0.8.0",
    ]
    assert recorded["fresh"]["learned"]["lost"] == []
    assert recorded["all"]["cold"]["calls"] == 28
    assert recorded["all"]["learned"]["calls"] == 0
    assert recorded["release_eligible"] is False
