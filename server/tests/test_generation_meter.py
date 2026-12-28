"""No external model or active account settings are used here."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from api.generate import get_generation_gateway
from db.models_usage import GenerationDraft, UsageLog
from main import app
from services.generation import GenerationProviderError, StreamEvent
from services.generation_meter import measure_generation


def test_output_limit_compares_receipts_only_and_honours_explicit_zero():
    package = SimpleNamespace(prompt_tokens=900, context=SimpleNamespace(
        policy=SimpleNamespace(reserved_output_tokens=5),
    ))
    report = measure_generation(package, {"prompt_tokens": 0, "completion_tokens": 6}, "风从窗户进来。")
    assert report.prompt_tokens == 0 and report.detail["over_output_limit"]
    estimate = measure_generation(package, {}, "风从窗户进来。" * 5)
    assert estimate.source == "estimated" and not estimate.detail["over_output_limit"]
    assert measure_generation(package, {}, "").source == "unknown"


@pytest.mark.parametrize("personal", [True, False])
@pytest.mark.parametrize("mode", ["empty", "partial", "estimated", "reported"])
async def test_visible_usage_keeps_interrupted_attempts_out_of_settled_totals(
    app_client, async_db_session, seed_project, auth_headers, personal, mode,
):
    await seed_project()
    headers = auth_headers("user_a")
    if personal:
        result = await app_client.put("/account/model-config", headers=headers, json={
            "providerName": "个人", "baseUrl": "https://gateway.example.org/v1", "model": "novel-test",
            "apiKey": "private-fixture-never-echo", "enabled": True, "revision": 0,
        })
        assert result.status_code == 200

    class Gateway:
        requests = 0

        async def stream(self, package):
            self.requests += 1
            if self.requests == 1:
                raise GenerationProviderError("transient", retryable=True, retry_after=0)
            if mode != "empty":
                yield StreamEvent("chunk", text="桥板响了一声。")
            if mode in {"empty", "partial"}:
                raise GenerationProviderError("interrupted", code="STREAM_INTERRUPTED")
            if mode == "reported":
                yield StreamEvent("usage", usage={"prompt_tokens": 64, "completion_tokens": 4321})

    gateway = Gateway()
    app.dependency_overrides[get_generation_gateway] = lambda: gateway
    try:
        response = await app_client.post(
            "/generate/chapter", headers=headers, json={"chapterId": "ch_a", "targetWords": 1100},
        )
    finally:
        app.dependency_overrides.pop(get_generation_gateway, None)
    assert response.status_code == 200 and gateway.requests == 2
    log = (await async_db_session.scalars(select(UsageLog))).one()
    draft = (await async_db_session.scalars(select(GenerationDraft))).one()
    assert log.run_id == draft.run_id
    assert log.usage_estimated == (mode != "reported")
    report = await app_client.get("/usage/summary", headers=headers)
    assert "private-fixture" not in report.text and "桥板" not in report.text
    data = report.json()
    event, = data["recent"]
    assert event["attempts"] == 2
    assert event["usage_source"] == {"partial": "estimated", "empty": "unknown"}.get(mode, mode)
    assert event["over_output_limit"] == (mode == "reported")
    if mode in {"partial", "empty"}:
        assert log.status == ("interrupted" if personal else "released")
        assert data["spent"] == 0 and data["items"] == [] and log.credits == 0
        assert data["interrupted"]["count"] == 1 and event["interrupted"]
        assert data["interrupted"]["unknown"] == int(mode == "empty")
        assert bool(data["interrupted"]["completion_tokens"]) == (mode == "partial")
    else:
        assert data["interrupted"]["count"] == 0 and not event["interrupted"]
        assert log.status == "completed" and data["spent"] == log.credits
