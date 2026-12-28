"""Reconcile existing chapter evidence against the author's confirmed codex."""

from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from db.models_consistency_extended import ConsistencyClaim as Claim
from db.models_core import Chapter, ChapterBody
from services.entity_linking import ENTITY_OBJECT_TYPES, EntityLinker
from services.retrieval import ConsistencyRetrieval
from services.temporal_reflow import enqueue_temporal_rescans, lock_project_timeline


@dataclass(frozen=True)
class LinkRepair:
    claims_examined: int
    claims_changed: int
    subjects_linked: int
    objects_linked: int
    chapters_changed: int
    rescans_queued: int


async def repair_missing_links(db: AsyncSession, project_id: str) -> LinkRepair:
    """Fill unique exact matches in the current text only. Never rewrite an existing link."""
    await lock_project_timeline(db, project_id=project_id)
    linker = EntityLinker(ConsistencyRetrieval(embedding_provider=None), use_vector_fallback=False)
    last_id = examined = changed = subjects = objects = 0
    chapters: set[str] = set()
    while True:
        page = list((await db.scalars(
            select(Claim)
            .options(load_only(
                Claim.id, Claim.chapter_id, Claim.subject_text, Claim.subject_entry_id,
                Claim.object_type, Claim.object_value, Claim.object_entry_id,
            ))
            .join(Chapter, Chapter.id == Claim.chapter_id)
            .join(ChapterBody, ChapterBody.chapter_id == Claim.chapter_id)
            .where(
                Claim.project_id == project_id,
                Chapter.project_id == project_id,
                Chapter.deleted_at.is_(None),
                Claim.source_kind == "body",
                Claim.body_rev == ChapterBody.rev,
                Claim.status == "accepted",
                Claim.id > last_id,
                or_(
                    Claim.subject_entry_id.is_(None),
                    and_(Claim.object_type.in_(ENTITY_OBJECT_TYPES), Claim.object_entry_id.is_(None)),
                ),
            )
            .order_by(Claim.id)
            .limit(500)
            .with_for_update(of=Claim)
        )).all())
        if not page:
            break
        last_id = page[-1].id
        examined += len(page)
        pairs = await linker.link_claims(db, project_id, [
            {
                "subject_text": row.subject_text if not row.subject_entry_id else None,
                "object_type": row.object_type,
                "object_value": row.object_value if not row.object_entry_id else None,
            }
            for row in page
        ])
        for row, (subject_id, object_id) in zip(page, pairs, strict=True):
            if subject_id:
                row.subject_entry_id = subject_id
                subjects += 1
            if object_id:
                row.object_entry_id = object_id
                objects += 1
            if subject_id or object_id:
                changed += 1
                chapters.add(row.chapter_id)
        await db.flush()
    run_ids = await enqueue_temporal_rescans(
        db, project_id=project_id, chapter_ids=sorted(chapters),
        cause_id=f"codex-links-{uuid4().hex}", rules_only=True,
    )
    return LinkRepair(examined, changed, subjects, objects, len(chapters), len(run_ids))
