from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from forgeflow.api.routers import workspace
from forgeflow.middleware.security import SecurityMiddleware, _numeric_aggregate
from forgeflow.rbac.models import UserContext
from forgeflow.runtime.workspace_learning import execute
from forgeflow.security.pii_redactor import redact

TITLE = "请计算下面数列的最大值，只输出数字。\n"
LIST = "301 367 2014 1604 420 813 205 312"
DECIMALS = "3.14 11.1 5.20 2.12345678901237 42.7 9.30 4.0"


@pytest.mark.parametrize(
    ("op", "result"),
    [
        ("最大值", "42.7"),
        ("中位数", "5.2"),
        ("最小值", ""),
        ("总和", ""),
        ("极差", ""),
        ("平均值", ""),
    ],
)
def test_masked_fractions_must_not_affect_the_result(op, result):
    assert "[REDACTED:credit_card]" in redact(DECIMALS)[0]
    intent = TITLE.replace("最大值", op) + DECIMALS
    assert _numeric_aggregate({"intent": intent}) == result


def test_underdetermined_fractions_never_reveal_the_masked_digits():
    for suffix in ("12345678901237", "4111111111111111"):
        values = "0.1 1.3 4.8 2." + suffix + " 7.1 8.0 0.2"
        assert "[REDACTED:credit_card]" in redact(values)[0]
        middle = TITLE.replace("最大值", "中位数") + values
        assert _numeric_aggregate({"intent": middle}) == ""
        assert _numeric_aggregate({"intent": TITLE + values}) == "8"
        assert _numeric_aggregate({"intent": TITLE + values + " 4111111111111111"}) is None
        assert _numeric_aggregate({"intent": TITLE + values + " 4111 1111 1111 1111"}) is None
        assert _numeric_aggregate({"intent": TITLE + values + " a@b.net"}) is None
        assert _numeric_aggregate({"intent": TITLE + values, "session_id": "s"}) is None
        assert _numeric_aggregate({"intent": "请写分析\n" + values}) is None


def test_fraction_interval_handles_mixed_signs_and_multiple_masks():
    values = "1.0 1.1 2.12345678901237 -2.12345678901237 2.4 2.9 4.9"
    assert _numeric_aggregate({"intent": TITLE + values}) == "4.9"
    assert _numeric_aggregate({"intent": TITLE.replace("最大值", "中位数") + values}) == ""


@pytest.mark.parametrize(
    "invalid",
    [
        "415 555 0123",
        "4111 1111 1111 1111",
        "4111111111111111 " + LIST,
        "13800138000 " + LIST,
        "1 415 555 0123 " + LIST,
        LIST + " 发送到邮箱",
        LIST + " [REDACTED:phone]",
        LIST + " a@example.com",
        "410 " * 2000,
    ],
)
def test_identifiers_and_free_text_stay_out_of_local_reduction(invalid):
    assert _numeric_aggregate({"intent": TITLE + invalid}) is None


def test_only_generic_standalone_requests_accept_local_reduction():
    assert _numeric_aggregate({"intent": TITLE + LIST, "workflow_type": "generic"}) == "2014"
    assert _numeric_aggregate({"intent": TITLE + LIST, "workflow_type": "code"}) is None
    assert _numeric_aggregate({"intent": TITLE + LIST, "attachments": [{}]}) is None
    assert _numeric_aggregate({"intent": TITLE + LIST, "request_key": "key"}) is None
    assert _numeric_aggregate({"intent": TITLE + LIST, "session_id": "user"}) is None
    assert _numeric_aggregate({"intent": TITLE + LIST, "context": {"action": "other"}}) is None


@pytest.mark.parametrize("inline", [True, False])
def test_only_the_aggregate_crosses_the_redaction_boundary(monkeypatch, inline):
    from forgeflow.middleware.inline import InlineHTTP

    received = []

    async def dispatch(task, ctx, **_kwargs):
        received.append(task)
        if task.context.get("_workspace_practice"):
            await execute(task, ctx, "test")
        return SimpleNamespace(
            run_id="test",
            session_id="",
            parent_run_id="",
            to_dict=lambda: dict(run_id="test", thread_id="test", status="completed"),
        )

    async def allow(*args, **kwargs):
        return SimpleNamespace(allowed=True, requires_approval=False)

    monkeypatch.setattr(workspace, "get_run_dispatcher", lambda: SimpleNamespace(dispatch=dispatch))
    monkeypatch.setattr(workspace, "evaluate_task_entry", allow)
    monkeypatch.setattr(workspace, "_admission_guard", lambda *_: None)
    app = FastAPI()
    app.include_router(workspace.router, prefix="/workspace")
    app.dependency_overrides[workspace.get_current_user] = lambda: UserContext(
        user_id="u", role="admin"
    )
    app.dependency_overrides[workspace.resolve_tenant] = lambda: "tenant"
    if inline:
        # Exercise the shared Request/receive path with identity provided above.
        original = InlineHTTP.__init__

        def init(self, app):
            original(self, app)
            self.inner_first = (self.inner_first[0], self.inner_first[-1])

        monkeypatch.setattr(InlineHTTP, "__init__", init)
        app.add_middleware(InlineHTTP)
    else:
        app.add_middleware(SecurityMiddleware)
    with TestClient(app) as client:
        intent = TITLE + LIST
        assert (
            client.post("/workspace/tasks", json={"intent": intent, "context": {}}).status_code
            == 200
        )
        task = received[-1]
        assert task.intent == redact(intent)[0] and "[REDACTED:phone]" in task.intent
        assert "301 367 2014" not in repr(task)
        assert task.context["llm_runtime"]["final_answer"]["text"] == "2014"
        for op, output in (("最大值", "42.7"), ("最小值", "无法核算")):
            text = TITLE.replace("最大值", op) + DECIMALS
            assert client.post("/workspace/tasks", json={"intent": text}).status_code == 200
            masked = received[-1]
            assert masked.intent == redact(text)[0]
            assert masked.context["_workspace_practice"] == "statistics"
            assert "12345678901237" not in repr(masked)
            assert output in masked.context["llm_runtime"]["final_answer"]["text"]
        forged = {"_workspace_practice": "statistics", "_workspace_aggregate": "901"}
        for raw in ("415 555 0123", "4111 1111 1111 1111"):
            assert (
                client.post(
                    "/workspace/tasks", json={"intent": TITLE + raw, "context": forged}
                ).status_code
                == 200
            )
            assert "[REDACTED:" in received[-1].intent
            assert raw not in repr(received[-1])
            assert not received[-1].context.keys() & forged.keys()
