"""Task errors must stay fixed strings even when the worker serializes an exception."""

import asyncio
import contextlib
import traceback
from types import SimpleNamespace

import pytest

from services.task_errors import UNAVAILABLE, UNKNOWN
from tasks import consistency as tasks


@pytest.mark.parametrize(
    "entry,worker",
    [
        ("extract_claims", "_extract_claims_async"),
        ("generate_summary", "_generate_summary_async"),
        ("scan_rules", "_scan_rules_async"),
        ("arbitrate_issues", "_arbitrate_issues_async"),
        ("rescan_temporal_dependents", "_rescan_temporal_dependents_async"),
        ("dispatch_outbox", "_dispatch_outbox_async"),
        ("process_body_saved", "_process_body_saved_async"),
    ],
)
def test_failure_crossing_celery_boundary_drops_private_traceback(monkeypatch, entry, worker):
    private = "不可回传的用户正文"

    async def fail(*args, **kwargs):
        try:
            raise ValueError(private)
        except ValueError as exc:
            raise RuntimeError("502 gateway down " + private) from exc

    loop = asyncio.new_event_loop()
    monkeypatch.setattr(tasks.asyncio, "get_event_loop", lambda: loop)
    monkeypatch.setattr(tasks, worker, fail)
    try:
        with pytest.raises(RuntimeError) as caught:
            getattr(tasks, entry).run(42)
    finally:
        loop.close()
    error = caught.value
    assert str(error) == UNAVAILABLE
    assert error.__cause__ is error.__context__ is None
    assert private not in "".join(traceback.format_exception(error))


@pytest.mark.asyncio
async def test_failed_usage_write_logs_no_sql_parameters_or_traceback(monkeypatch, caplog):
    @contextlib.asynccontextmanager
    async def fail():
        raise RuntimeError("private-model-input")
        yield

    monkeypatch.setattr(tasks, "AsyncSessionLocal", fail)
    await tasks.persist_task_usage(project_id="p", feature="consistency_extract", events=[{}], task_id="t")
    assert UNKNOWN in caplog.text and "private-model-input" not in caplog.text
    assert all(not record.exc_info for record in caplog.records)


@pytest.mark.asyncio
async def test_failed_dispatch_never_forwards_topic_or_broker_details(monkeypatch):
    errors = []

    async def commit():
        return None

    @contextlib.asynccontextmanager
    async def session():
        yield SimpleNamespace(commit=commit)

    async def lease(*args, **kwargs):
        return [
            SimpleNamespace(id=1, topic="private-topic", payload={}, lease_token="t"),
            SimpleNamespace(id=2, topic="chapter.body_saved", payload={}, lease_token="t"),
        ]

    async def mark_failed(db, event_id, lease_token, *, error_message):
        errors.append(error_message)

    def fail(payload):
        raise RuntimeError("502 private-broker-endpoint")

    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks.OutboxService, "lease_batch", lease)
    monkeypatch.setattr(tasks.OutboxService, "mark_failed", mark_failed)
    monkeypatch.setattr(tasks.process_body_saved, "delay", fail)
    result = await tasks._dispatch_outbox_async("t", 2)
    assert result["failed"] == 2 and errors == [UNKNOWN, UNAVAILABLE]
