"""An explicit refresh of a published chapter summary, isolated from rescans.

The outbox's unique (topic, chapter, revision) row is also the receipt for
this operation. Delivery state is owned by the outbox, execution state by the
summary worker. Each confirmed retry replaces the token, fencing late workers.
No manuscript, provider response or credential is stored in the receipt.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyRun, DocumentSummary
from db.models_core import Chapter, ChapterBody, ChapterVersion
from services.consistency import PIPELINE_VERSION
from services.exporting import html_to_text
from services.outbox import OutboxService
from services.project_permissions import ProjectPermission, job_permitted

TOPIC = "consistency.summary_refresh"
ACTIVE = {"queued", "running"}
# The Celery hard timeout is 30 minutes. A lost delivery can be retried after it.
LEASE = timedelta(minutes=31)


class SummaryUnavailableError(Exception):
    """The author must reload because the saved source or approved target changed."""


@dataclass(frozen=True)
class Target:
    project_id: str
    run_id: int
    summary: DocumentSummary
    content_html: str

    @property
    def revision(self) -> str:
        # Bind confirmation to the exact summary, source and configured model.
        row = self.summary
        updated = row.updated_at.replace(tzinfo=UTC) if row.updated_at.tzinfo is None else row.updated_at
        fields = (
            self.project_id, str(self.run_id), row.owner_id, str(row.source_rev),
            str(row.id), updated.astimezone(UTC).isoformat(), row.content, settings.consistency_summary_model,
        )
        return hashlib.sha256("\0".join(fields).encode()).hexdigest()


async def load_target(
    db: AsyncSession, project_id: str, chapter_id: str, body_rev: int, *, lock: bool = False,
) -> Target:
    """Require the published summary AND immutable snapshot for the current, completed run."""
    query = (
        select(ConsistencyRun.id, DocumentSummary, ChapterVersion.content_html)
        .select_from(Chapter)
        .join(ChapterBody, ChapterBody.chapter_id == Chapter.id)
        .join(ChapterVersion, and_(
            ChapterVersion.chapter_id == Chapter.id, ChapterVersion.rev == ChapterBody.rev,
            ChapterVersion.content_html == ChapterBody.content_html,
        ))
        .join(ConsistencyRun, and_(
            ConsistencyRun.chapter_id == Chapter.id, ConsistencyRun.project_id == Chapter.project_id,
            ConsistencyRun.body_rev == ChapterBody.rev, ConsistencyRun.pipeline_version == PIPELINE_VERSION,
        ))
        .join(DocumentSummary, and_(
            DocumentSummary.owner_type == "chapter", DocumentSummary.owner_id == Chapter.id,
            DocumentSummary.source_rev == ChapterBody.rev, DocumentSummary.status == "active",
        ))
        .where(
            Chapter.project_id == project_id, Chapter.id == chapter_id, Chapter.deleted_at.is_(None),
            ChapterBody.rev == body_rev, ConsistencyRun.status == "completed",
            ConsistencyRun.extract_state == "succeeded", ConsistencyRun.scan_state == "succeeded",
            ConsistencyRun.summary_state == "succeeded",
        )
        .order_by(DocumentSummary.updated_at.desc(), DocumentSummary.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update(of=(ChapterBody, ConsistencyRun, DocumentSummary))
    row = (await db.execute(query)).first()
    if row is None or not html_to_text(row.content_html).strip():
        raise SummaryUnavailableError
    return Target(project_id, row.id, row.DocumentSummary, row.content_html)


async def receipt(db: AsyncSession, chapter_id: str, rev: int, *, lock: bool = False) -> OutboxEvent | None:
    query = select(OutboxEvent).where(
        OutboxEvent.topic == TOPIC, OutboxEvent.aggregate_id == chapter_id, OutboxEvent.aggregate_rev == rev,
    ).execution_options(populate_existing=True)
    return await db.scalar(query.with_for_update() if lock else query)


def state(event: OutboxEvent | None) -> str:
    if not event:
        return "ready"
    value = event.payload.get("state")
    if value in {"succeeded", "failed"}:
        return value
    if event.status in {"failed", "dead_letter"} or value not in ACTIVE:
        return "failed"
    if event.status == "sent" and event.payload.get("since", 0) < (datetime.now(UTC) - LEASE).timestamp():
        return "failed"
    return value


async def enqueue(db: AsyncSession, target: Target, user_id: str) -> tuple[str, bool]:
    """The caller holds the body and summary locks until the event commits."""
    chapter_id, rev = target.summary.owner_id, target.summary.source_rev
    event = await receipt(db, chapter_id, rev, lock=True)
    if event and state(event) in ACTIVE:
        return state(event), False
    payload = {
        "run_id": target.run_id, "project_id": target.project_id, "chapter_id": chapter_id,
        "body_rev": rev, "user_id": user_id, "revision": target.revision,
        "token": uuid4().hex, "state": "queued", "since": datetime.now(UTC).timestamp(),
    }
    if event is None:
        await OutboxService.enqueue(
            db, topic=TOPIC, aggregate_id=chapter_id, aggregate_rev=rev, payload=payload,
        )
    elif await OutboxService.requeue_terminal(db, event):
        event.payload = payload
    else:
        # The dispatcher still has the lease on a just-finished attempt.
        raise SummaryUnavailableError
    return "queued", True


async def _lock_attempt(
    db: AsyncSession, event_id: int, token: str, expected_state: str,
) -> OutboxEvent | None:
    event = await db.scalar(
        select(OutboxEvent).where(OutboxEvent.id == event_id, OutboxEvent.topic == TOPIC)
        .execution_options(populate_existing=True).with_for_update()
    )
    if event and event.payload.get("token") == token and state(event) == expected_state:
        return event
    return None


async def claim(db: AsyncSession, event_id: int, token: str, run_id: int) -> dict | None:
    event = await _lock_attempt(db, event_id, token, "queued")
    if not event or event.payload.get("run_id") != run_id:
        await db.rollback()
        return None
    payload = {**event.payload, "state": "running", "since": datetime.now(UTC).timestamp()}
    event.payload = payload
    await db.commit()
    return payload


async def authorized_target(db: AsyncSession, payload: dict, *, lock: bool = False) -> Target:
    """Recheck both permissions before sending prose and again before publication."""
    for permission in (ProjectPermission.RUN_GUARD, ProjectPermission.GENERATE):
        if not await job_permitted(
            db, user_id=payload["user_id"], project_id=payload["project_id"],
            permission=permission, chapter_id=payload["chapter_id"],
        ):
            raise SummaryUnavailableError
    target = await load_target(
        db, payload["project_id"], payload["chapter_id"], payload["body_rev"], lock=lock,
    )
    if target.run_id != payload["run_id"] or target.revision != payload["revision"]:
        raise SummaryUnavailableError
    return target


def usable_summary(content_html: str, summary: str) -> bool:
    """Do not replace a Chinese manuscript's summary with an empty or English result."""
    if not summary.strip():
        return False
    source = html_to_text(content_html)
    han = re.compile(r"[\u3400-\u9fff]")
    latin = re.compile(r"[a-zA-Z]")
    if len(han.findall(source)) > len(latin.findall(source)):
        return len(han.findall(summary)) * 2 >= max(1, len(latin.findall(summary)))
    return True


async def publish(
    db: AsyncSession, event_id: int, payload: dict, text: str, token_count: int,
) -> bool:
    target = await authorized_target(db, payload, lock=True)
    event = await _lock_attempt(db, event_id, payload["token"], "running")
    if not event:
        await db.rollback()
        return False
    target.summary.content = text.strip()
    target.summary.model_id = settings.consistency_summary_model
    target.summary.token_count = token_count
    target.summary.updated_at = datetime.now(UTC)
    event.payload = {**event.payload, "state": "succeeded"}
    await db.commit()
    return True


async def fail(db: AsyncSession, event_id: int, token: str) -> None:
    await db.rollback()
    event = await _lock_attempt(db, event_id, token, "running")
    if event:
        event.payload = {**event.payload, "state": "failed"}
        await db.commit()
