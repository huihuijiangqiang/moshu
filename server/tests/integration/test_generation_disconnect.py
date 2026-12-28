"""Exercise actual ASGI cancellation with separate transactions for recovery."""

import asyncio
import json

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import ClientDisconnect

import api.generate as generate
from db.models_core import User
from db.models_usage import GenerationDraft, GenerationRun, UsageLog
from services.generation import StreamEvent
from tests.integration.conftest import postgres_url

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def async_db_engine(pg_engine):
    _, schema = pg_engine
    engine = create_async_engine(postgres_url(), connect_args={"server_settings": {"search_path": f"{schema},public"}})
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.parametrize("phase", [
    "headers", "meta", "chunk", "receiving", "checkpoint", "during_checkpoint", "during_settlement", "settled",
])
async def test_disconnect_ends_stream_and_balances_once(
    phase, async_db_engine, async_db_session, seed_project, monkeypatch
):
    await seed_project()
    user = await async_db_session.get(User, "user_a")
    original_balance = user.quota_remaining
    sessions = async_sessionmaker(async_db_engine, expire_on_commit=False)
    monkeypatch.setattr(generate, "AsyncSessionLocal", sessions)
    disconnect = asyncio.Event()
    prefix = "山下传来了换班铃声。" * (120 if "checkpoint" in phase else 1)

    class Gateway:
        async def stream(self, _package):
            yield StreamEvent("chunk", text=prefix)
            if phase in {"receiving", "checkpoint"}:
                disconnect.set()
                await asyncio.Event().wait()
            yield StreamEvent("usage", usage={"prompt_tokens": 40, "completion_tokens": 20})

    response = await generate.generate_chapter(
        generate.ChapterGenerationRequest(chapterId="ch_a", targetWords=1200),
        user=user, db=async_db_session, gateway=Gateway(),
    )
    if phase.startswith("during_"):
        original_commit = async_db_session.commit

        async def pause_before_commit():
            changing = list(async_db_session.dirty)
            if any(
                isinstance(obj, GenerationDraft)
                and obj.content_text
                and obj.status == ("ready" if phase == "during_settlement" else "streaming")
                for obj in changing
            ) or (phase == "during_settlement" and any(isinstance(obj, UsageLog) for obj in changing)):
                await async_db_session.flush()
                disconnect.set()
                await asyncio.Event().wait()
            await original_commit()

        monkeypatch.setattr(async_db_session, "commit", pause_before_commit)

    async def receive():
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            if phase == "headers":
                raise OSError("client left")
            return
        body = message["body"].decode()
        if body.startswith("data: {"):
            event = json.loads(body[6:])["type"]
            if event == phase or (phase == "settled" and event == "done"):
                raise OSError("client left")

    async def run(version):
        await asyncio.wait_for(response({"type": "http", "asgi": {"spec_version": version}}, receive, send), 10)

    if phase in {"receiving", "checkpoint", "during_checkpoint", "during_settlement"}:
        await run("2.3")
    else:
        with pytest.raises(ClientDisconnect):
            await run("2.4")

    await async_db_session.rollback()
    async with sessions() as other:
        log = (await other.scalars(select(UsageLog))).one()
        draft = (await other.scalars(select(GenerationDraft))).one_or_none()
        runs = list(await other.scalars(select(GenerationRun)))
        balance = (await other.get(User, "user_a")).quota_remaining
        if phase == "settled":
            assert draft.status == "ready" and draft.content_text == prefix
            assert log.status == "completed" and balance == original_balance - log.credits
            assert len(runs) == 1 and runs[0].id == log.run_id
            return
        assert log.status == "released" and balance == original_balance
        if phase == "headers":
            assert draft is None
            return
        assert draft.status == "failed" and draft.error_code == "stream_interrupted"
        assert draft.content_text == ("" if phase == "meta" else prefix)
        assert len(runs) == int(phase != "meta")
