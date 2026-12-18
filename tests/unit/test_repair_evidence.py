import pytest

from forgeflow.experience.repair_policy import learn
from scripts.repair_lite import apply_body


def test_archived_learning_snapshots_replay():
    import json
    from pathlib import Path

    from scripts.repair_continual import replay

    root = Path(__file__).resolve().parents[2] / "docs/quality/evolution/continual"
    assert replay(root / "receipts.zip") == json.loads((root / "report.json").read_bytes())


def test_existing_draft_is_read_only_and_tree_bound():
    import httpx

    from forgeflow.evaluation.delivery import approval_key, verify_draft

    scope = dict(
        tenant="demo",
        actor="owner",
        repository="owner/project",
        branch="trial",
        base="a" * 40,
        issue=42,
        patch=b"change",
        contract=b"check",
    )
    key = approval_key(**scope)
    branch = "codex/repair-" + key[:24]
    pr = dict(
        head=dict(sha="b" * 40, ref=branch, repo=dict(full_name=scope["repository"])),
        base=dict(sha=scope["base"], ref="trial"),
        draft=True,
        state="open",
        user=dict(login="owner"),
        body="Refs #42",
        html_url="draft",
    )

    def read(req):
        assert req.method == "GET"
        if req.url.path.endswith("/pulls"):
            return httpx.Response(200, json=[pr])
        return httpx.Response(
            200, json=dict(tree=dict(sha="c" * 40), parents=[dict(sha=scope["base"])])
        )

    with httpx.Client(
        base_url="https://example.invalid", transport=httpx.MockTransport(read)
    ) as client:
        assert verify_draft(client, scope, key, "c" * 40)["reused"]
        with pytest.raises(ValueError):
            verify_draft(client, scope, key, "d" * 40)
        pr["body"] = "Refs #420"
        with pytest.raises(ValueError):
            verify_draft(client, scope, key, "c" * 40)


def test_policy_requires_disjoint_training_and_preserves_baseline_on_tie():
    def row(i):
        return dict(
            id=str(i),
            purpose="training",
            outcomes={
                "baseline": "failed",
                "reproduce_first": "verified",
                "regression_first": "regression",
            },
        )

    rows = [row(i) for i in range(3)]
    assert learn(rows[:2], set())["route"] == "baseline"
    assert learn(rows, set())["route"] == "reproduce_first"
    with pytest.raises(ValueError):
        learn(rows, {"1"})
    with pytest.raises(ValueError):
        learn(rows + [rows[0]], set())
    for r in rows:
        r["outcomes"]["baseline"] = "verified"
    assert learn(rows, set())["route"] == "baseline"
    rows[0]["purpose"] = "evaluation_only"
    with pytest.raises(ValueError):
        learn(rows, set())


def test_constructor_precondition_preserves_initialization():
    src = "class Example:\n    def __init__(self, count):\n        self.count = count\n"

    def patch(body):
        return apply_body(src, "sample.py", "Example.__init__", body, {})[0]

    diff = patch("if count < 0:\n    raise ValueError()")
    assert "+        if count" in diff and "-        self.count" not in diff
    assert not patch("return None")
    assert not patch("def bad(): pass")
