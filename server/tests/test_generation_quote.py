from types import SimpleNamespace

import pytest
from sqlalchemy import select

from api.generate import get_generation_gateway
from db.models_admin import SystemSetting
from db.models_usage import GenerationDraft, UsageLog
from main import app
from services.generation import StreamEvent


@pytest.mark.parametrize("kind", ["chapter", "inline", "continue_chapter", "continue_inline"])
async def test_lightweight_quote_and_charge_match_the_actual_task(
    kind, async_db_session, app_client, auth_headers, seed_project,
):
    db = async_db_session
    await seed_project()
    headers = auth_headers("user_a")
    content = "玻璃窗上有一行字。"
    data = {"targetWords": 800, "instruction": "保留首句", "chapterId": "ch_a"}
    destination = f"/generate/{kind}"
    estimate = "/generate/estimate"
    if kind.startswith("continue"):
        db.add(GenerationDraft(
            id="draft", user_id="user_a", project_id="proj_a", chapter_id="ch_a",
            kind=kind.removeprefix("continue_"), status="failed", content_text=content,
            generated_words=8, request_summary={"sourceBodyRev": 0, "chapterMode": "aftermath"},
        ))
        destination = "/generate/drafts/draft/continue"
        estimate = destination + "/estimate"
        data.pop("chapterId")
    elif kind == "inline":
        data.update(action="润色", selectedText=content, nearbyText="雨下得很大。")
    await db.commit()

    class Gateway:
        packages = []

        async def stream(self, package):
            self.packages.append(package)
            yield StreamEvent("chunk", text="她按住窗帘。")
            yield StreamEvent("usage", usage={"prompt_tokens": 2_000_000, "completion_tokens": 4000})

    gateway = Gateway()
    app.dependency_overrides[get_generation_gateway] = lambda: gateway
    try:
        raw = await app_client.post(estimate, json=data, headers=headers)
        assert raw.status_code == 200 and content not in raw.text and "保留首句" not in raw.text
        assert raw.headers["cache-control"] == "private, no-store"
        quote = raw.json()
        assert quote["chapterId"] == "ch_a" and quote["reservedOutput"] == 1440
        assert quote["billing"]["mode"] == "platform"
        assert not gateway.packages and await db.scalar(select(UsageLog)) is None
        db.add(SystemSetting(key="credit_rates", value={"cached_percent": 90}))
        await db.commit()
        confirmed = dict(data, expectedProvider=quote["provider"], expectedBilling=quote["billing"])
        refused = await app_client.post(destination, headers=headers, json=confirmed)
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "GENERATION_QUOTE_CHANGED"
        assert not gateway.packages and await db.scalar(select(UsageLog)) is None
        new = (await app_client.post(estimate, json=data, headers=headers)).json()
        result = await app_client.post(destination, headers=headers, json={**confirmed, "expectedBilling": new["billing"]})
        assert result.status_code == 200 and "[DONE]" in result.text
        assert result.headers["cache-control"] == "private, no-store"
        package, = gateway.packages
        assert package.prompt_tokens == new["promptTokens"]
        if kind.startswith("continue"):
            assert content in package.messages[1]["content"]
        log, = (await db.scalars(select(UsageLog))).all()
        assert log.credits == new["billing"]["estimatedReservedCredits"] and log.detail["quoted"]
    finally:
        app.dependency_overrides.pop(get_generation_gateway, None)


@pytest.mark.parametrize("kind", ["normal", "growth", "config", "revised", "validation"])
async def test_segment_quote_is_fenced_in_queue_and_worker(
    kind, async_db_session, app_client, auth_headers, seed_project, monkeypatch,
):
    from db.models_long_generation import GenerationSegment
    from services.long_generation_runner import LongSegmentOptions, execute_long_segment

    await seed_project()
    db = async_db_session
    headers = auth_headers("user_a")
    plan = await app_client.post("/generate/long-plan", headers=headers, json={
        "chapterId": "ch_a", "targetWords": 800, "segmentWords": 800,
    })
    identifier = plan.json()["segments"][0]["id"]
    path = f"/generate/long-segments/{identifier}"
    row = await db.get(GenerationSegment, identifier)
    if kind == "validation":
        row.status = "failed"
        row.content_text = "门开了。" * 210
    await db.commit()
    calls, starts = [], []

    def enqueue(_name, *, args, retry):
        calls.append(args)
        return SimpleNamespace(id="one")

    async def stream(_gateway, package):
        starts.append(package.prompt_tokens)
        yield StreamEvent("chunk", text="远处传来汽笛声。" * 100)
        yield StreamEvent("usage", usage={"prompt_tokens": 500000, "completion_tokens": 5000})

    monkeypatch.setattr("api.generate.celery_app.send_task", enqueue)
    monkeypatch.setattr("services.long_generation_runner.retryable_stream", stream)
    params = {"instruction": "为出海作准备。"}
    result = await app_client.post(path + "/estimate", headers=headers, json=params)
    assert result.status_code == 200
    quote = result.json()
    assert not starts and not calls and await db.scalar(select(UsageLog)) is None
    assert "为出海" not in result.text
    assert quote["validateOnly"] == (kind == "validation")
    params.update(expectedBilling=quote["billing"], expectedProvider=quote["provider"], expectedRevision=quote["revision"])
    if kind == "config":
        db.add(SystemSetting(key="credit_rates", value={"cached_percent": 91}))
        await db.commit()
    elif kind == "revised":
        row.revision += 1
        await db.commit()
    queued = await app_client.post(path + "/generate", json=params, headers=headers)
    if kind in {"config", "revised"}:
        assert queued.status_code == 409 and not calls
        assert not starts and await db.scalar(select(UsageLog)) is None
        return
    assert queued.status_code == 200
    (_, user_id, revision, owner), = calls
    if kind == "growth":
        from db.models_core import Chapter
        chapter = await db.get(Chapter, "ch_a")
        chapter.outline = ["新补充的场景。" * 1300]
        await db.commit()
    completed = await execute_long_segment(
        db, segment_id=identifier, user_id=user_id, lease_revision=revision, lease_owner=owner,
        options=LongSegmentOptions(instruction=params["instruction"]),
    )
    if kind == "growth":
        assert completed["errorCode"] == "generation_quote_changed"
    if kind == "validation":
        assert quote["billing"]["estimatedReservedCredits"] == 0 and completed["resumedWithoutGeneration"]
    if kind in {"growth", "validation"}:
        assert not starts and await db.scalar(select(UsageLog)) is None
        return
    assert starts == [quote["promptTokens"]]
    log, = (await db.scalars(select(UsageLog))).all()
    assert log.detail["quoted"] and log.credits == quote["billing"]["estimatedReservedCredits"]
