"""A retained ORM instance must not supersede a later committed checkpoint."""

from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_long_generation import GenerationSegment
from services.long_generation_executor import (
    SegmentCheckpointConflictError,
    SegmentLeaseLostError,
    checkpoint_hash,
    checkpoint_segment,
    claim_segment,
    fail_segment,
    heartbeat_segment,
    reset_failed_segment,
    validate_claimed_segment,
)
from tests.integration.conftest import requires_postgres

pytestmark = [pytest.mark.postgres, requires_postgres]


@pytest.fixture
async def session(pg_engine, make_user, make_project, make_chapter):
    engine, schema = pg_engine

    @asynccontextmanager
    async def connect():
        async with engine.connect() as conn:
            await conn.execute(text(f'SET search_path TO "{schema}", public'))
            await conn.execute(text("SET lock_timeout = '5s'"))
            await conn.commit()
            async with AsyncSession(conn, expire_on_commit=False) as db:
                yield db

    async with connect() as db:
        db.add(make_user("writer"))
        await db.flush()
        db.add(make_project("book", owner_id="writer"))
        await db.flush()
        db.add(make_chapter("chapter", project_id="book"))
        await db.flush()
        db.add(GenerationSegment(
            id="seg", project_id="book", chapter_id="chapter", segment_index=0,
            target_words=800, status="pending",
        ))
        await db.flush()
        await claim_segment(db, "seg", lease_owner="first")
        await db.commit()
    return connect


@pytest.mark.parametrize("action", ["save", "heartbeat", "fail", "validate", "reset", "same_lease"])
async def test_stale_session_cannot_write_after_checkpoint_advances(session, action):
    async with session() as stale, session() as current:
        cached = await stale.get(GenerationSegment, "seg")
        old = {"lease_revision": cached.revision, "lease_owner": "first"}
        if action == "reset":
            await fail_segment(stale, "seg", **old, error_code="interrupted")
        await stale.commit()
        if action != "same_lease":
            if action != "reset":
                await fail_segment(current, "seg", **old, error_code="interrupted")
            claim = await claim_segment(current, "seg", lease_owner="second")
            new = {"lease_revision": claim.lease_revision, "lease_owner": "second"}
        else:
            new = old
        await checkpoint_segment(
            current, "seg", **new, expected_checkpoint_hash=checkpoint_hash(""), content_text="新进度",
        )
        if action == "reset":
            await fail_segment(current, "seg", **new, error_code="connection_lost")
        await current.commit()

        assert not cached.content_text
        expected = SegmentCheckpointConflictError if action in {"same_lease", "reset"} else SegmentLeaseLostError
        with pytest.raises(expected):
            if action == "reset":
                await reset_failed_segment(
                    stale, "seg", expected_revision=cached.revision, expected_checkpoint_hash=checkpoint_hash(""),
                )
            elif action == "fail":
                await fail_segment(stale, "seg", **old, error_code="late_failure")
            elif action == "heartbeat":
                await heartbeat_segment(stale, "seg", **old)
            elif action == "validate":
                await validate_claimed_segment(stale, "seg", **old)
            else:
                await checkpoint_segment(
                    stale, "seg", **old, expected_checkpoint_hash=checkpoint_hash(""), content_text="旧进度",
                )
        await stale.rollback()
        row = await current.get(GenerationSegment, "seg", populate_existing=True)
        assert row.content_text == "新进度" and row.revision == new["lease_revision"]
        assert row.status == ("failed" if action == "reset" else "running")
