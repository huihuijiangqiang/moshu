"""Bounded, project-scoped context for author-approved planning proposals."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_codex import CodexEntry
from db.models_consistency import ChapterOutlineState
from db.models_core import Chapter, ChapterBody, Project, Volume
from services.exporting import html_to_text


async def load_agent_project_context(db: AsyncSession, project_id: str) -> dict:
    """Call only after checking the session's current project permission.

    Include actual written facts separately from future outlines. Never load
    another project, private notes, credentials, or the whole manuscript.
    """
    project = await db.get(Project, project_id)
    if project is None:
        return {}
    volumes = (await db.scalars(
        select(Volume).where(Volume.project_id == project_id, Volume.deleted_at.is_(None))
        .order_by(Volume.idx, Volume.id).limit(40)
    )).all()
    active_chapters = (Chapter.project_id == project_id, Chapter.deleted_at.is_(None))
    chapters = (await db.scalars(
        select(Chapter).where(*active_chapters)
        .order_by(Chapter.idx.desc(), Chapter.id.desc()).limit(6)
    )).all()
    count, words = (await db.execute(
        select(func.count(Chapter.id), func.coalesce(func.sum(Chapter.words), 0))
        .where(*active_chapters)
    )).one()
    states = (await db.scalars(
        select(ChapterOutlineState).where(ChapterOutlineState.chapter_id.in_([c.id for c in chapters]))
    )).all() if chapters else []
    revisions = {state.chapter_id: state.revision for state in states}
    latest = (await db.execute(
        select(Chapter, ChapterBody).join(ChapterBody, ChapterBody.chapter_id == Chapter.id)
        .where(*active_chapters, Chapter.words > 0)
        .order_by(Chapter.idx.desc(), Chapter.id.desc()).limit(1)
    )).first()
    entries = (await db.scalars(
        select(CodexEntry).where(CodexEntry.project_id == project_id, CodexEntry.status == "confirmed")
        .order_by(CodexEntry.resident.desc(), CodexEntry.name, CodexEntry.id).limit(40)
    )).all()
    return {
        "scope": "当前作品；最多40卷、最近6章、最新已写章结尾6000字、40条已确认设定；不是全书审查结果",
        "project": {
            "id": project.id, "title": project.title, "genre": project.genre,
            "synopsis": (project.synopsis or "")[:6000],
            "inspiration": (project.inspiration or "")[:3000],
            "chapter_count": count, "written_words": words,
        },
        "volumes": [
            {"id": v.id, "title": v.title, "summary": (v.summary or "")[:2000]}
            for v in volumes
        ],
        "recent_chapter_plans": [
            {"id": c.id, "volume_id": c.volume_id, "title": c.title, "words": c.words,
             "outline": [str(n)[:500] for n in (c.outline or [])[:8]],
             "summary": (c.summary or "")[:2000], "outline_revision": revisions.get(c.id, 0)}
            for c in reversed(chapters)
        ],
        "latest_written_chapter": {
            "id": latest[0].id, "title": latest[0].title, "body_rev": latest[1].rev,
            "ending": html_to_text(latest[1].content_html)[-6000:],
        } if latest else None,
        "confirmed_codex": [
            {"id": e.id, "kind": e.kind, "name": e.name, "description": e.description[:1000]}
            for e in entries
        ],
    }
