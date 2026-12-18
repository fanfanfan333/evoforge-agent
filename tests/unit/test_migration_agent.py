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
