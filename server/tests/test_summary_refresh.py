"""Exercise the authenticated API, outbox and worker on isolated synthetic chapters."""

import contextlib
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from config import settings
from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyClaim, ConsistencyRun, DocumentSummary
from db.models_core import ChapterBody, ChapterVersion, User
from services import summary_refresh
from services.consistency import PIPELINE_VERSION, SUMMARY_VERSION
from services.project_permissions import ProjectPermission
from tasks import consistency as tasks

URL = "/consistency/projects/proj_a/chapters/ch_a/summary"
OLD = "The ferryman returns the bronze bell."
NEW = "渡船靠岸，船夫将铜铃还给林姨。"
SOURCE = "<p>天快黑了，渡船靠岸，船夫将铜铃还给林姨。</p>"


@pytest.fixture
async def book(
    async_db_session, seed_project, make_run, make_claim, monkeypatch, auth_headers, app_client,
):
    db = async_db_session
    await seed_project()
    body = dict(chapter_id="ch_a", rev=1, content_html=SOURCE, content_json={"type": "doc"})
    run = make_run(
        project_id="proj_a", chapter_id="ch_a", pipeline_version=PIPELINE_VERSION,
        status="completed", extract_state="succeeded", summary_state="succeeded", scan_state="succeeded",
    )
    summary = DocumentSummary(
        owner_type="chapter", owner_id="ch_a", source_rev=1, summary_version=SUMMARY_VERSION,
        content=OLD, model_id="old", token_count=7, status="active",
    )
    claim = make_claim(project_id="proj_a", chapter_id="ch_a", body_rev=1, fingerprint="kept")
    db.add_all([ChapterBody(**body), ChapterVersion(**body, trigger="manual"), run, summary, claim])
    headers = auth_headers("user_a")
    await db.commit()
    control = SimpleNamespace(
        db=db, client=app_client, headers=headers, run_id=run.id, sent=[], sources=[], usage=[],
        result=NEW, during=None,
    )

    @contextlib.asynccontextmanager
    async def session():
        yield db

    class Provider:
        usage_events = [{"event_id": "synthetic-event"}]

        async def generate_summary(self, *, content_html, summary_type):
            control.sources.append((content_html, summary_type))
            if control.during:
                await control.during()
            if isinstance(control.result, Exception):
                raise control.result
            return control.result, 31

    async def record_usage(**kwargs):
        if kwargs["events"]:
            control.usage.append(kwargs)

    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "ConsistencyProvider", Provider)
    monkeypatch.setattr(tasks, "persist_task_usage", record_usage)
    monkeypatch.setattr(tasks.generate_summary, "delay", lambda run_id, **kw: control.sent.append((run_id, kw)))
    monkeypatch.setattr(tasks, "dispatch_run_pipeline", lambda *a, **k: pytest.fail("unexpected full scan"))
    return control


async def preview(book):
    response = await book.client.get(URL, headers=book.headers, params={"body_rev": 1})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


async def submit(book, view, **options):
    return await book.client.post(
        URL + "/refresh", headers=book.headers,
        json={
            "body_rev": 1, "summary_revision": view["summary_revision"],
            "confirm_model_usage": True, **options,
        },
    )


async def dispatch(book):
    result = await tasks._dispatch_outbox_async("test-dispatch", 5)
    assert result["dispatched"] == 1
    run_id, params = book.sent[-1]
    assert run_id == book.run_id
    return run_id, params["refresh_event_id"], params["refresh_token"]


async def assert_unchanged(book, *, summary=OLD):
    db = book.db
    run = await db.get(ConsistencyRun, book.run_id, populate_existing=True)
    assert (run.status, run.extract_state, run.summary_state, run.scan_state) == (
        "completed", "succeeded", "succeeded", "succeeded",
    )
    assert (await db.scalars(select(ConsistencyClaim.fingerprint))).all() == ["kept"]
    assert (await db.scalars(select(ChapterVersion.content_html))).all() == [SOURCE]
    row = (await db.scalars(select(DocumentSummary).execution_options(populate_existing=True))).one()
    assert (row.content, row.status) == (summary, "active")
    if summary == OLD:
        assert (row.model_id, row.token_count) == ("old", 7)


async def test_current_summary_refresh_requires_confirmation_and_compares_version(book, monkeypatch):
    view = await preview(book)
    assert view["summary"] == OLD and view["state"] == "ready"
    assert view["language_warning"]
    for flag in (False, "true", 1, None):
        assert (await submit(book, view, confirm_model_usage=flag)).status_code == 422
    assert (await submit(book, view, body_rev=2)).status_code == 409
    assert (await submit(book, view, summary_revision="a" * 64)).status_code == 409
    monkeypatch.setattr(settings, "consistency_summary_model", "other")
    assert (await submit(book, view)).status_code == 409
    assert await book.db.scalar(select(OutboxEvent.id)) is None
    await assert_unchanged(book)


@pytest.mark.parametrize("permission", [ProjectPermission.GENERATE, ProjectPermission.RUN_GUARD])
async def test_summary_preview_and_refresh_both_require_all_grants(book, monkeypatch, permission):
    from api import consistency

    view = await preview(book)

    async def one_grant(*args):
        return None, frozenset([permission, ProjectPermission.VIEW])

    monkeypatch.setattr(consistency, "get_project_permissions", one_grant)
    assert (await book.client.get(URL + "?body_rev=1", headers=book.headers)).status_code == 403
    assert (await submit(book, view)).status_code == 403
    assert await book.db.scalar(select(OutboxEvent.id)) is None


async def test_summary_duplicate_submissions_and_duplicate_delivery_only_pay_once(book):
    before = await preview(book)
    request = await submit(book, before)
    assert request.status_code == 202 and request.json()["queued"] is True
    assert request.headers["cache-control"] == "private, no-store"
    assert (await submit(book, before)).json()["queued"] is False
    assert (await preview(book))["state"] == "queued"
    job = await dispatch(book)
    assert len(book.sent) == 1 and (await submit(book, before)).json()["queued"] is False

    async def inspect_running():
        assert (await preview(book))["state"] == "running"
        assert (await submit(book, before)).json()["queued"] is False
        assert (await tasks._refresh_summary_async("duplicate", *job))["status"] == "skipped"

    book.during = inspect_running
    assert (await tasks._refresh_summary_async("single", *job))["status"] == "succeeded"
    assert (await tasks._refresh_summary_async("replay", *job))["status"] == "skipped"
    assert book.sources == [(SOURCE, "chapter")]
    assert [r["feature"] for r in book.usage] == ["consistency_summary"]
    after = await preview(book)
    assert after["summary"] == NEW and after["state"] == "succeeded"
    assert not after["language_warning"]
    assert after["summary_revision"] != before["summary_revision"]
    assert (await submit(book, before)).status_code == 409
    assert (await book.db.get(ChapterBody, "ch_a")).content_html == SOURCE
    await assert_unchanged(book, summary=NEW)


@pytest.mark.parametrize("bad", [RuntimeError("synthetic-private-vendor-text"), "", "Again in English."])
async def test_failure_keeps_active_summary_and_only_retries_summary_by_confirmation(book, bad):
    view = await preview(book)
    assert (await submit(book, view)).status_code == 202
    first = await dispatch(book)
    book.result = bad
    assert (await tasks._refresh_summary_async("bad", *first))["status"] == "failed"
    await assert_unchanged(book)
    event = await summary_refresh.receipt(book.db, "ch_a", 1)
    payload = json.dumps(event.payload, ensure_ascii=False)
    assert SOURCE not in payload and OLD not in payload and "private-vendor" not in payload
    assert (await preview(book))["state"] == "failed"
    assert (await submit(book, view)).json()["queued"] is True
    second = await dispatch(book)
    assert first[:2] == second[:2] and first[2] != second[2]
    assert (await tasks._refresh_summary_async("late", *first))["status"] == "skipped"
    book.result = NEW
    assert (await tasks._refresh_summary_async("retry", *second))["status"] == "succeeded"
    assert len(book.sources) == len(book.usage) == 2
    await assert_unchanged(book, summary=NEW)


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("change", ["save", "revoke", "model"])
async def test_worker_rechecks_head_version_permissions_and_model_twice(book, when, change, monkeypatch):
    view = await preview(book)
    await submit(book, view)
    job = await dispatch(book)

    async def mutate():
        if change == "save":
            (await book.db.get(ChapterBody, "ch_a")).rev = 2
        elif change == "revoke":
            (await book.db.get(User, "user_a")).is_active = False
        else:
            monkeypatch.setattr(settings, "consistency_summary_model", "changed")
        await book.db.commit()

    if when == "before":
        await mutate()
    else:
        book.during = mutate
    assert (await tasks._refresh_summary_async("job", *job))["status"] == "failed"
    assert len(book.sources) == len(book.usage) == int(when == "during")
    await assert_unchanged(book)


@pytest.mark.parametrize("lost", ["dead_letter", "timeout"])
async def test_expired_delivery_can_be_retried_but_cannot_publish_late(book, lost):
    view = await preview(book)
    await submit(book, view)
    old = await dispatch(book)
    event = await summary_refresh.receipt(book.db, "ch_a", 1)
    if lost == "timeout":
        assert await summary_refresh.claim(book.db, old[1], old[2], old[0])
        event.payload = {**event.payload, "since": 1}
    else:
        event.status = "dead_letter"
    payload = event.payload
    await book.db.commit()
    assert (await preview(book))["state"] == "failed"
    assert (await submit(book, view)).json()["queued"] is True
    new = await dispatch(book)
    assert not await summary_refresh.publish(book.db, old[1], payload, "迟到旧结果", 7)
    assert (await tasks._refresh_summary_async("new", *new))["status"] == "succeeded"
    await assert_unchanged(book, summary=NEW)


async def test_summary_cannot_rerun_during_scan_or_without_matching_saved_snapshot(book):
    view = await preview(book)
    run = await book.db.get(ConsistencyRun, book.run_id)
    run.status = "scanning"
    await book.db.commit()
    assert (await submit(book, view)).status_code == 409
    run.status = "completed"
    (await book.db.get(ChapterBody, "ch_a")).content_html = "<p>内容已变</p>"
    await book.db.commit()
    assert (await submit(book, view)).status_code == 409
    assert await book.db.scalar(select(OutboxEvent.id)) is None
