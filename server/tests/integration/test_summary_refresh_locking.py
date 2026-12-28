"""Use independent PostgreSQL sessions and a local, controllable summary provider."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from api.consistency import SummaryRefreshRequest, get_chapter_summary, refresh_chapter_summary
from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyClaim, ConsistencyRun, DocumentSummary
from db.models_core import ChapterBody, ChapterVersion, User
from db.models_usage import UsageLog
from services.consistency import PIPELINE_VERSION, SUMMARY_VERSION
from services.summary_refresh import TOPIC
from tasks import consistency as tasks
from tests.integration.conftest import requires_postgres

pytestmark = [pytest.mark.postgres, requires_postgres]
SOURCE = "<p>阿映把油纸包交给船工，自己留在渡口。</p>"
OLD = "A parcel changes hands."
NEW = "阿映在渡口把油纸包交给船工。"


@pytest.fixture
async def book(pg_engine, monkeypatch, make_user, make_project, make_chapter, make_run, make_claim):
    engine, schema = pg_engine

    @asynccontextmanager
    async def session():
        # Pin the connection even across commits inside the worker. No session
        # should pick up another connection's search path from the pool.
        async with engine.connect() as conn:
            await conn.execute(text(f'SET search_path TO "{schema}", public'))
            await conn.execute(text("SET lock_timeout = '5s'"))
            await conn.commit()
            async with AsyncSession(conn, expire_on_commit=False) as db:
                yield db

    async with session() as db:
        db.add(make_user("author"))
        await db.flush()
        db.add(make_project("project", owner_id="author"))
        await db.flush()
        db.add(make_chapter("chapter", project_id="project"))
        await db.flush()
        body = dict(chapter_id="chapter", rev=1, content_html=SOURCE, content_json={"type": "doc"})
        db.add_all([
            ChapterBody(**body), ChapterVersion(**body, trigger="manual"),
            make_run(
                project_id="project", chapter_id="chapter", pipeline_version=PIPELINE_VERSION,
                status="completed", extract_state="succeeded", summary_state="succeeded", scan_state="succeeded",
            ),
            make_claim(project_id="project", chapter_id="chapter", fingerprint="original"),
            DocumentSummary(
                owner_type="chapter", owner_id="chapter", source_rev=1, summary_version=SUMMARY_VERSION,
                status="active", content=OLD, model_id="previous", token_count=8,
            ),
        ])
        await db.commit()
        author = await db.get(User, "author")
        preview = await get_chapter_summary("project", "chapter", 1, author, db)

    control = SimpleNamespace(
        session=session, request=SummaryRefreshRequest(
            body_rev=1, summary_revision=preview.summary_revision, confirm_model_usage=True,
        ),
        sent=[], calls=[], started=asyncio.Event(), resume=asyncio.Event(), fail=False,
    )

    class LocalProvider:
        async def generate_summary(self, *, content_html, summary_type):
            control.calls.append((content_html, summary_type))
            self.usage_events = [{
                "event_id": f"local-{len(control.calls)}", "model": "local", "prompt_tokens": 11,
                "completion_tokens": 6,
            }]
            control.started.set()
            await asyncio.wait_for(control.resume.wait(), timeout=15)
            if control.fail:
                raise RuntimeError("simulated provider failure")
            return NEW, 17

    def deliver(run_id, *, refresh_event_id, refresh_token):
        control.sent.append((run_id, refresh_event_id, refresh_token))

    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "ConsistencyProvider", LocalProvider)
    monkeypatch.setattr(tasks.generate_summary, "delay", deliver)
    monkeypatch.setattr(tasks, "dispatch_run_pipeline", lambda *args, **kwargs: pytest.fail("unexpected scan"))
    return control


async def submit(book, barrier=None):
    async with book.session() as db:
        author = await db.get(User, "author")
        if barrier:
            await barrier.wait()
        return await refresh_chapter_summary("project", "chapter", book.request, author, db)


async def race_submissions(book):
    barrier = asyncio.Barrier(3)
    replies = await asyncio.wait_for(asyncio.gather(*(submit(book, barrier) for _ in range(3))), timeout=10)
    assert sum(result.queued for result in replies) == 1
    assert all(result.state == "queued" and result.summary == OLD for result in replies)


async def dispatch(book):
    result = await tasks._dispatch_outbox_async("dispatch", 10)
    assert result["dispatched"] == 1
    assert (await tasks._dispatch_outbox_async("duplicate-dispatch", 10))["dispatched"] == 0
    return book.sent[-1]


@asynccontextmanager
async def hold_provider(book, job, *, deliveries=1):
    workers = asyncio.gather(*(
        tasks._refresh_summary_async(f"delivery-{i}", *job) for i in range(deliveries)
    ))
    try:
        await asyncio.wait_for(book.started.wait(), timeout=8)
        yield workers
    finally:
        book.resume.set()
        await asyncio.wait_for(workers, timeout=10)


async def verify(book, *, summary, state, calls):
    async with book.session() as db:
        event = (await db.scalars(select(OutboxEvent))).one()
        assert (event.topic, event.payload["state"]) == (TOPIC, state)
        run = (await db.scalars(select(ConsistencyRun))).one()
        assert (run.status, run.extract_state, run.summary_state, run.scan_state) == (
            "completed", "succeeded", "succeeded", "succeeded",
        )
        assert (await db.scalars(select(ConsistencyClaim.fingerprint))).all() == ["original"]
        row = (await db.scalars(select(DocumentSummary))).one()
        assert (row.content, row.source_rev, row.status) == (summary, 1, "active")
        if summary == OLD:
            assert (row.token_count, row.model_id) == (8, "previous")
        usage = (await db.scalars(select(UsageLog))).all()
        assert len(usage) == calls
        assert all(log.feature == "consistency_summary" and log.credits == 0 for log in usage)
        assert book.calls == [(SOURCE, "chapter")] * calls


async def test_concurrent_confirmations_and_replayed_workers_pay_only_once(book):
    await race_submissions(book)
    assert not (await submit(book)).queued
    job = await dispatch(book)
    async with hold_provider(book, job, deliveries=3) as workers:
        current = await submit(book)
        assert not current.queued and current.state == "running" and current.summary == OLD
    assert sorted(row["status"] for row in workers.result()) == ["skipped", "skipped", "succeeded"]
    with pytest.raises(HTTPException) as stale:
        await submit(book)
    assert stale.value.status_code == 409
    assert len(book.sent) == 1
    await verify(book, summary=NEW, state="succeeded", calls=1)


async def test_failure_keeps_prior_summary_and_concurrent_retry_fences_the_old_delivery(book):
    assert (await submit(book)).queued
    old_job = await dispatch(book)
    book.fail = True
    book.resume.set()
    assert (await tasks._refresh_summary_async("failure", *old_job))["status"] == "failed"
    await verify(book, summary=OLD, state="failed", calls=1)
    book.fail = False
    await race_submissions(book)
    new_job = await dispatch(book)
    assert old_job[:2] == new_job[:2] and old_job[2] != new_job[2]
    results = await asyncio.gather(
        tasks._refresh_summary_async("late", *old_job), tasks._refresh_summary_async("retry", *new_job),
    )
    assert [result["status"] for result in results] == ["skipped", "succeeded"]
    await verify(book, summary=NEW, state="succeeded", calls=2)


async def test_save_while_provider_is_waiting_does_not_block_or_publish_stale_summary(book):
    assert (await submit(book)).queued
    job = await dispatch(book)
    revised = "<p>船工拒收油纸包，阿映带着它上了船。</p>"
    async with hold_provider(book, job) as workers:
        async with book.session() as db:
            head = await db.get(ChapterBody, "chapter", with_for_update=True)
            head.content_html, head.rev = revised, 2
            db.add(ChapterVersion(
                chapter_id="chapter", content_html=revised, rev=2, trigger="manual", content_json={"type": "doc"},
            ))
            await db.commit()
        with pytest.raises(HTTPException) as stale:
            await submit(book)
        assert stale.value.status_code == 409
    assert workers.result()[0]["status"] == "failed"
    async with book.session() as db:
        head = await db.get(ChapterBody, "chapter")
        assert (head.rev, head.content_html) == (2, revised)
    await verify(book, summary=OLD, state="failed", calls=1)


async def test_confirmation_waiting_on_summary_row_rechecks_the_winning_revision(book):
    async with book.session() as editor, book.session() as reader:
        # Simulate an already-open confirmation dialog, including the cached
        # ORM object, before another transaction publishes a new summary.
        author = await reader.get(User, "author")
        cached = await reader.scalar(select(DocumentSummary))
        assert cached.content == OLD
        pid = await reader.scalar(text("SELECT pg_backend_pid()"))
        winner = await editor.scalar(select(DocumentSummary).with_for_update())
        winner.content = NEW
        await editor.flush()

        async def confirm():
            with pytest.raises(HTTPException) as refused:
                await refresh_chapter_summary("project", "chapter", book.request, author, reader)
            assert refused.value.status_code == 409

        async with asyncio.TaskGroup() as workers:
            workers.create_task(confirm())
            # Verify actual overlapping transactions, not just a sequence of
            # inputs that happened to run on separate sessions.
            async with asyncio.timeout(4):
                while not await editor.scalar(
                    text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"), {"pid": pid}
                ):
                    await asyncio.sleep(0.01)
            await editor.commit()
        assert cached.content == NEW
        assert await reader.scalar(select(OutboxEvent.id)) is None
        assert await reader.scalar(select(UsageLog.id)) is None
