import pytest


def test_external_case_separates_examples_from_model():
    from scripts.quix_evolution import prepare

    case, tests = prepare("count", b"def count(x): return x\n", b"[[2], 46731]\n")
    assert "46731" not in str(case)
    assert b"46731" in tests
    with pytest.raises(ValueError):
        prepare("../count", b"", b"")


def test_external_resume_rejects_swapped_inputs(tmp_path):
    from scripts.quix_evolution import freeze

    p = tmp_path / "experiment.json"
    freeze(p, {"seed": 11})
    freeze(p, {"seed": 11})
    with pytest.raises(ValueError):
        freeze(p, {"seed": 12})


def test_unmeasured_is_diagnostic_only_and_never_votes_for_repair():
    from forgeflow.experience.outcome_labels import observation, propose

    assert propose([(k, {"label": "no_tests"}) for k in "abc"]) is None
    assert not observation(
        {"tests": {"failed": True, "verdict": "failed"}}, "failed", False, "repair"
    )
    assert not observation(
        {"tests": {"failed": 1, "verdict": "failed"}, "timed_out": True}, "failed", False, "repair"
    )


def test_repair_partition_overlap_and_tampered_evidence():
    from forgeflow.evaluation.release import disjoint, seal, validate

    case = dict(
        instance_id="item",
        repository="x",
        issue_id="4",
        cluster="c",
        sha="a" * 40,
        patch_fingerprint="f" * 64,
    )
    with pytest.raises(ValueError):
        disjoint([case], [{**case, "instance_id": "other", "repository": "new"}])
    with pytest.raises(ValueError):
        disjoint([{}], [])
    data = {"candidate": "one", "scores": {"n": 2}}
    sig = seal(data, "k" * 32)
    validate(data, sig, "k" * 32)
    data["scores"]["n"] = 3
    with pytest.raises(ValueError):
        validate(data, sig, "k" * 32)


def test_router_respects_rollback_and_version_pinning():
    from forgeflow.outcomes.signals import ACCEPTED_EXPLICIT, FAILED_SYSTEM
    from forgeflow.rollout.repair import choose, decision

    assert choose("task", "trial", "stable", 100) == "trial"
    assert choose("task", "trial", "stable", 0) == "stable"
    assert choose("task", "trial", "stable", 5) == choose("task", "trial", "stable", 5)
    wins = [(ACCEPTED_EXPLICIT, 4)] * 90
    assert decision(5, wins, wins, 23)[0] == "hold"
    assert decision(5, wins, wins, 24)[0] == "advance"
    assert decision(25, [(FAILED_SYSTEM, 2)] * 30, wins, 24)[0] == "rollback"
    assert decision(25, [], [], 0, danger=True)[0] == "rollback"


def test_approval_cannot_run_an_untrusted_version():
    from forgeflow.evaluation.release import check_draft
    from forgeflow.experience.outcome_labels import propose

    v = propose([(k, {"label": "test_failure"}) for k in "abc"])
    v["base"] = "initial"
    v["version"] = __import__("hashlib").sha256((v["version"] + "initial").encode()).hexdigest()
    check_draft(v)
    v["steps"].append("unexpected instruction")
    with pytest.raises(ValueError):
        check_draft(v)


def test_local_draft_idempotent_and_keeps_checkout(tmp_path):
    import subprocess
    from pathlib import Path

    from forgeflow.evaluation.delivery import local_bundle

    repo = Path.cwd()
    before = subprocess.check_output(["git", "rev-parse", "HEAD"])
    base = before.decode().strip()
    branch = "codex/repair-" + "a" * 24
    path = tmp_path / "change.bundle"
    inputs = (repo, base, {"README.md": b"draft change\n"}, branch, path)
    result = local_bundle(*inputs)
    assert not result["reused"]
    assert local_bundle(*inputs)["reused"]
    assert subprocess.check_output(["git", "rev-parse", "HEAD"]) == before
    assert (
        subprocess.check_output(["git", "bundle", "list-heads", str(path)])
        .decode()
        .startswith(result["commit"])
    )
    with pytest.raises(ValueError):
        local_bundle(repo, base, {"README.md": b"different"}, branch, path)


def test_untrusted_patch_download_is_rejected(tmp_path):
    from forgeflow.evaluation.experiments import load_patch
    from forgeflow.evaluation.repair import digest

    path = tmp_path / "job" / "1" / "0000-F"
    path.mkdir(parents=True)
    f = path / "patch.diff"
    f.write_bytes(b"verified")
    job = dict(
        id="job",
        fence=1,
        state="done",
        report={
            "purpose": "development",
            "patches": {"case": {"index": 0, "hash": digest(b"verified")}},
        },
    )
    assert load_patch(tmp_path, job, "case") == "verified"
    f.write_bytes(b"changed")
    with pytest.raises(ValueError):
        load_patch(tmp_path, job, "case")
    f.write_bytes(b"verified")
    job["report"]["purpose"] = "holdout"
    with pytest.raises(ValueError):
        load_patch(tmp_path, job, "case")


def test_unsigned_or_empty_scores_never_issue_release(monkeypatch):
    from forgeflow.evaluation.release import signed_result

    monkeypatch.setenv("FF_REPAIR_SIGNING_KEY", "x" * 32)
    job = dict(id="job", tenant_id="a", owner_id="b", spec_hash="h", version="c", draft={})
    with pytest.raises(ValueError):
        signed_result(job, {"allowed": True}, {"ids": []}, [])


def test_reserved_holdout_cannot_be_consumed_as_development(monkeypatch):
    from forgeflow.evaluation.release import configuration

    monkeypatch.delenv("FF_REPAIR_RELEASE_FILE", raising=False)
    with pytest.raises(ValueError):
        configuration("tenant", "holdout-secret")


def test_failure_family_is_derived_without_retaining_raw_case_names():
    from forgeflow.experience.outcome_labels import observation, propose

    code = {
        "tests": {
            "failed": 2,
            "verdict": "failed",
            "failed_cases": ["alice_private::test_empty_input", "test_zero_size"],
        }
    }
    signal = observation(code, "failed", False, "repair algorithm")
    assert signal["label"] == "boundary_failure"
    candidate = propose([(k, signal) for k in "abc"])
    assert "alice" not in str(candidate)
    assert "empty" in candidate["steps"][0]
    assert not propose([("a", signal), ("b", signal), ("c", {"label": "test_failure"})])


def test_verified_signal_requires_evidence_and_approval():
    from types import SimpleNamespace

    from forgeflow.experience.outcome_labels import accepted_observation

    rec = SimpleNamespace(
        intent="fix",
        status="completed",
        outcome="success",
        codeplane={
            "tests": {"passed": 2, "errors": 0, "failed": 0, "verdict": "passed", "measured": True}
        },
        llm={
            "acceptance": {
                "complete": True,
                "requirements": [
                    {"status": "satisfied", "evidence": [{"step_id": "s", "tool": "code.execute"}]}
                ],
            }
        },
        tool_invocations=[
            {"tool": "code.execute", "step_id": "s", "executed": True, "status": "ok"}
        ],
    )
    assert not accepted_observation(rec)
    rec.codeplane["committed"] = True
    assert accepted_observation(rec)["label"] == "verified"
    rec.llm["evaluation_only"] = True
    assert not accepted_observation(rec)


def test_official_export_and_score_keep_missing_and_invalid_cases(tmp_path):
    import json

    from scripts.repair_predictions import export, official_counts

    result = official_counts(
        ["a", "b", "c"], {"resolved_ids": ["a"], "unresolved_ids": ["b"], "error_ids": ["c"]}
    )
    assert result["solved"] == 1 and result["total"] == 3 and result["unknown"] == ["c"]
    with pytest.raises(ValueError):
        official_counts(["a"], {"resolved_ids": ["a", "b"]})
    with pytest.raises(ValueError):
        official_counts(["a"], {"resolved_ids": ["a"], "unresolved_ids": ["a"]})
    out = tmp_path / "predictions.jsonl"
    export(tmp_path, out, "F", {"ids": ["a"], "model": "test", "variants": "CF"}, [])
    assert json.loads(out.read_bytes())["model_patch"] == ""


def test_scoped_auto_release_needs_prior_restoration_and_no_cost_or_latency_regression():
    from forgeflow.rollout.repair import automation_ready

    report = {
        "release_eligible": True,
        "groups": {
            "C": {"p95_seconds": 10, "tokens_per_success": 600},
            "F": {"p95_seconds": 9, "tokens_per_success": 400},
        },
    }
    assert not automation_ready(report, False)
    assert automation_ready(report, True)
    report["groups"]["F"]["p95_seconds"] = 19
    assert not automation_ready(report, True)


def test_reference_bridge_is_model_only_and_bounded():
    from scripts.repair_reference import request_body

    incoming = {
        "model": "other",
        "messages": [{"role": "user", "content": "fix"}],
        "stream": False,
        "other": 1,
    }
    clean = request_body(incoming, "local")
    assert clean["model"] == "local" and "other" not in clean
    assert clean["options"]["num_predict"] == 1024
    with pytest.raises(ValueError):
        request_body({"messages": [{"content": "X" * 200000}]}, "local")
