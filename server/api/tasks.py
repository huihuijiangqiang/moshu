"""作者任务中心：聚合现有异步记录，不引入第二套任务状态表。

Celery 本身的结果后端并不是作者可见的业务数据源。这里读取已经持久化的
草稿、一致性运行、向量任务和 outbox 事件，并把每条记录的重试入口描述给
客户端。这样页面展示的是数据库事实，而不是根据轮询时间猜测的状态。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import String, and_, case, cast, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import ProjectPermission, current_assignee_id, get_current_user, permissions_for_org_role
from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyRun
from db.models_core import ChapterBody, Project, User
from db.models_embedding import CodexEmbeddingJob
from db.models_org import OrgMember
from db.models_usage import GenerationDraft
from db.session import get_db
from services.chapter_order import ordered_chapter_index
from services.consistency import PIPELINE_VERSION
from services.task_errors import public_task_error

router = APIRouter(tags=["任务中心"])

TaskKind = Literal["generation", "consistency", "embedding", "outbox"]
TaskState = Literal["queued", "running", "review", "succeeded", "failed", "cancelled"]


class TaskRetry(BaseModel):
    """已有安全重试入口；客户端可以直接调用 method/path/body。"""

    method: Literal["POST"] = "POST"
    path: str
    body: dict[str, Any] | None = None
    label: str


class TaskItem(BaseModel):
    id: str
    kind: TaskKind
    title: str
    project_id: str
    project_title: str
    chapter_id: str | None = None
    chapter_index: int | None = None
    chapter_title: str | None = None
    state: TaskState
    source_status: str
    progress: int | None = Field(default=None, ge=0, le=100)
    progress_label: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None
    error_detail: str | None = None
    open_path: str | None = None
    retry: TaskRetry | None = None


class TaskCounts(BaseModel):
    total: int
    queued: int
    running: int
    review: int
    succeeded: int
    failed: int
    cancelled: int


class TaskOverviewResponse(BaseModel):
    generated_at: str
    counts: TaskCounts
    items: list[TaskItem]
    limit: int
    offset: int
    total_matching: int
    has_more: bool


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _path_segment(value: str) -> str:
    return quote(value, safe="")


def _consistency_retry(run: ConsistencyRun) -> TaskRetry:
    return TaskRetry(
        path="/consistency/scan",
        body={"chapter_id": run.chapter_id, "body_rev": run.body_rev, "retry_failed_only": True},
        label="重新扫描",
    )


def _embedding_retry(project_id: str) -> TaskRetry:
    return TaskRetry(
        path=f"/codex/{_path_segment(project_id)}/embedding-backfill",
        label="补齐设定索引",
    )


def _outbox_retry(event: OutboxEvent, grants: frozenset[ProjectPermission]) -> TaskRetry | None:
    payload = event.payload if isinstance(event.payload, dict) else {}
    chapter_id = payload.get("chapter_id")
    body_rev = payload.get("body_rev")
    if (event.topic == "consistency.manual_scan" and ProjectPermission.RUN_GUARD in grants
            and isinstance(chapter_id, str) and isinstance(body_rev, int)):
        return TaskRetry(
            path="/consistency/scan",
            body={"chapter_id": chapter_id, "body_rev": body_rev, "trigger": "manual_scan"},
            label="重新扫描",
        )
    if (event.topic in {"chapter.chunk_embedding_requested", "chapter.chunk_reindex_requested"}
            and isinstance(chapter_id, str) and ProjectPermission.EDIT_BODY in grants):
        return TaskRetry(path=f"/chapters/{_path_segment(chapter_id)}/chunks/reindex", label="补齐本章索引")
    return None


def _draft_retry(draft: GenerationDraft) -> TaskRetry | None:
    if draft.status != "failed" or not (draft.content_text or "").strip():
        return None
    summary = draft.request_summary if isinstance(draft.request_summary, dict) else {}
    target_words = summary.get("targetWords", summary.get("target_words", 1000))
    model = summary.get("model", "basic")
    if not isinstance(target_words, int):
        target_words = 1000
    if not isinstance(model, str) or model not in {"basic", "advanced"}:
        model = "basic"
    return TaskRetry(
        path=f"/generate/drafts/{_path_segment(draft.id)}/continue",
        body={"targetWords": max(200, min(20000, target_words)), "model": model},
        label="查看残稿",
    )


def _phase_label(value: str) -> str:
    return {
        "pending": "排队",
        "running": "运行中",
        "succeeded": "完成",
        "failed": "失败",
    }.get(value, value)



def _event_destination(topic: str, project_id: str, chapter_id: str | None) -> tuple[str, str]:
    title, section = {
        "codex.initial_index_requested": ("建立开书设定索引", "codex"),
        "chapter.body_saved": ("保存正文", "write"),
        "chapter.outline_updated": ("更新章纲", "outline"),
        "chapter.scene_updated": ("更新场景", "outline"),
        "chapter.chunk_embedding_requested": ("建立正文索引", "write"),
        "chapter.chunk_reindex_requested": ("重建正文索引", "write"),
        "consistency.manual_scan": ("下发一致性扫描", "guard"),
    }.get(topic, ("后台投递", "write"))
    path = f"/projects/{_path_segment(project_id)}/{section}"
    if chapter_id:
        path += f"?chapter={_path_segment(chapter_id)}"
    return title, path


def _task_index(project_ids: list[str], kind: TaskKind | None, q: str, *, reviewable):
    """Use narrow rows for counts and pagination. Load draft content only for the page."""
    draft, run, job, event = GenerationDraft, ConsistencyRun, CodexEmbeddingJob, OutboxEvent
    event_project = event.payload["project_id"].as_string()
    event_chapter = event.payload["chapter_id"].as_string()
    sources = {
        "generation": select(
            literal("generation").label("kind"), draft.id.label("record_id"),
            draft.project_id, draft.chapter_id, draft.updated_at,
            case(
                (and_(draft.status == "ready", draft.generated_words > 0, reviewable), "review"),
                (draft.status.in_(("ready", "accepted")), "succeeded"),
                (draft.status == "failed", "failed"),
                (draft.status == "rejected", "cancelled"),
                else_="running",
            ).label("state"),
        ).where(draft.project_id.in_(project_ids)),
        "consistency": select(
            literal("consistency").label("kind"), cast(run.id, String).label("record_id"),
            run.project_id, run.chapter_id, run.updated_at,
            case(
                (run.status == "completed", "succeeded"),
                (or_(ChapterBody.rev.is_(None), ChapterBody.rev != run.body_rev,
                     run.pipeline_version != PIPELINE_VERSION), "cancelled"),
                (run.status == "pending", "queued"),
                (run.status == "failed", "failed"),
                else_="running",
            ).label("state"),
        ).outerjoin(ChapterBody, ChapterBody.chapter_id == run.chapter_id)
        .where(run.project_id.in_(project_ids)),
        "embedding": select(
            literal("embedding").label("kind"), job.project_id.label("record_id"),
            job.project_id, literal(None, String).label("chapter_id"), job.updated_at,
            case(
                (job.status == "succeeded", "succeeded"), (job.status == "dead_letter", "failed"),
                (job.status == "running", "running"), else_="queued",
            ).label("state"),
        ).where(job.project_id.in_(project_ids)),
        "outbox": select(
            literal("outbox").label("kind"), cast(event.id, String).label("record_id"),
            event_project.label("project_id"), event_chapter.label("chapter_id"), event.updated_at,
            case(
                (event.status == "sent", "succeeded"), (event.status == "pending", "queued"),
                (event.status == "dispatching", "running"), else_="failed",
            ).label("state"),
        ).where(event_project.in_(project_ids)),
    }
    index = (sources[kind] if kind else union_all(*sources.values())).subquery()
    chapters = ordered_chapter_index(project_ids)
    stmt = (
        select(index, Project.title.label("project_title"), chapters.c.title.label("chapter_title"),
               chapters.c.ordinal)
        .join(Project, Project.id == index.c.project_id)
        .outerjoin(chapters, and_(chapters.c.id == index.c.chapter_id,
                                 chapters.c.project_id == index.c.project_id))
        .where(or_(index.c.chapter_id.is_(None), chapters.c.id.is_not(None)))
    )
    ordinal = re.fullmatch(r"(?:(.*?)\s*第\s*(\d{1,9})\s*章|(\d{1,9}))", q)
    if ordinal:
        stmt = stmt.where(chapters.c.ordinal == int(ordinal[2] or ordinal[3]))
        q = (ordinal[1] or "").strip()
    if q:
        stmt = stmt.where(or_(Project.title.icontains(q, autoescape=True),
                              chapters.c.title.icontains(q, autoescape=True)))
    return stmt.subquery()


@router.get("/overview", response_model=TaskOverviewResponse)
async def get_task_overview(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=10_000_000),
    state: Literal["all", "active", "review", "failed", "finished"] = "all",
    kind: TaskKind | None = None,
    q: str = Query(default="", max_length=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskOverviewResponse:
    """按授权作品、类型和章名统计全量活动，再筛选状态并分页。"""
    memberships = await db.execute(
        select(Project.id, Project.owner_id, OrgMember.role)
        .outerjoin(OrgMember, and_(OrgMember.org_id == Project.org_id, OrgMember.user_id == user.id))
        .where(or_(Project.owner_id == user.id, OrgMember.user_id == user.id))
    )
    membership_rows = memberships.all()
    writer_projects = {row.id for row in membership_rows if row.owner_id != user.id and row.role == "writer"}
    permissions = {
        row.id: frozenset(ProjectPermission) if row.owner_id == user.id else permissions_for_org_role(row.role)
        for row in membership_rows
    }
    visible = [pid for pid, grants in permissions.items() if ProjectPermission.VIEW in grants]
    editable = [pid for pid, grants in permissions.items() if ProjectPermission.EDIT_BODY in grants]
    reviewable = GenerationDraft.project_id.in_(editable)
    if writer_projects:
        reviewable = and_(reviewable, or_(
            GenerationDraft.project_id.not_in(writer_projects),
            func.coalesce(current_assignee_id(GenerationDraft.chapter_id), user.id) == user.id,
        ))
    index = _task_index(visible, kind, q.strip(), reviewable=reviewable)
    counts = {key: 0 for key in ("queued", "running", "review", "succeeded", "failed", "cancelled")}
    if visible:
        counts.update((await db.execute(
            select(index.c.state, func.count()).group_by(index.c.state)
        )).all())
    selected = {
        "all": tuple(counts), "active": ("queued", "running"),
        "review": ("review",), "failed": ("failed",), "finished": ("succeeded", "cancelled"),
    }[state]
    total_matching = sum(counts[key] for key in selected)
    page = []
    if total_matching > offset:
        page = (await db.execute(
            select(index).where(index.c.state.in_(selected))
            .order_by(index.c.updated_at.desc(), index.c.kind, index.c.record_id)
            .limit(limit).offset(offset)
        )).all()
    contexts = {(row.kind, row.record_id): row for row in page}
    keys: dict[str, list] = {"generation": [], "consistency": [], "embedding": [], "outbox": []}
    for row in page:
        key = int(row.record_id) if row.kind in {"consistency", "outbox"} else row.record_id
        keys[row.kind].append(key)

    items: list[TaskItem] = []
    drafts = (await db.execute(
        select(GenerationDraft, reviewable)
        .where(GenerationDraft.id.in_(keys["generation"]))
    )).all() if keys["generation"] else []
    for draft, can_review in drafts:
        ctx = contexts["generation", draft.id]
        grants = permissions[draft.project_id]
        open_path = f"/projects/{_path_segment(draft.project_id)}/write"
        if draft.chapter_id:
            open_path += f"?chapter={_path_segment(draft.chapter_id)}"
            if can_review and draft.status in {"ready", "failed"} and (draft.content_text or "").strip():
                open_path += f"&draft={_path_segment(draft.id)}"
        summary = draft.request_summary if isinstance(draft.request_summary, dict) else {}
        target = summary.get("targetWords", summary.get("target_words"))
        progress = None
        if isinstance(target, int) and target > 0:
            progress = min(100, round((draft.generated_words / target) * 100))
        if draft.status in {"ready", "accepted"}:
            progress = 100
        items.append(
            TaskItem(
                id=f"generation:{draft.id}",
                kind="generation",
                title="正文生成" if draft.kind == "chapter" else "段落生成",
                project_id=draft.project_id,
                project_title=ctx.project_title,
                chapter_id=ctx.chapter_id,
                chapter_index=ctx.ordinal,
                chapter_title=ctx.chapter_title,
                state=ctx.state,
                source_status=draft.status,
                progress=progress,
                progress_label=(f"{draft.generated_words:,} 字" if draft.generated_words else None),
                created_at=_iso(draft.created_at) or "",
                updated_at=_iso(draft.updated_at) or _iso(draft.created_at) or "",
                finished_at=_iso(draft.accepted_at or draft.rejected_at),
                error_code=draft.error_code,
                open_path=open_path,
                retry=_draft_retry(draft) if can_review and ProjectPermission.GENERATE in grants else None,
            )
        )

    runs = (await db.scalars(
        select(ConsistencyRun).where(ConsistencyRun.id.in_(keys["consistency"]))
    )).all() if keys["consistency"] else []
    for run in runs:
        ctx = contexts["consistency", str(run.id)]
        phases = [run.extract_state, run.summary_state, run.scan_state]
        progress = round(sum(phase == "succeeded" for phase in phases) / 3 * 100)
        items.append(
            TaskItem(
                id=f"consistency:{run.id}",
                kind="consistency",
                title="一致性扫描",
                project_id=run.project_id,
                project_title=ctx.project_title,
                chapter_id=ctx.chapter_id,
                chapter_index=ctx.ordinal,
                chapter_title=ctx.chapter_title,
                state=ctx.state,
                source_status=run.status,
                progress=progress,
                progress_label=(
                    f"抽取 {_phase_label(run.extract_state)} · "
                    f"摘要 {_phase_label(run.summary_state)} · "
                    f"扫描 {_phase_label(run.scan_state)}"
                ),
                created_at=_iso(run.created_at) or "",
                updated_at=_iso(run.updated_at) or _iso(run.created_at) or "",
                started_at=_iso(run.started_at),
                finished_at=_iso(run.finished_at),
                error_code=run.error_code,
                error_detail=public_task_error(run.error_detail) if ctx.state == "failed" else None,
                open_path=(
                    f"/projects/{_path_segment(run.project_id)}/guard"
                    + (f"?chapter={_path_segment(run.chapter_id)}" if run.chapter_id else "")
                ),
                retry=(_consistency_retry(run) if ctx.state == "failed"
                       and ProjectPermission.RUN_GUARD in permissions[run.project_id] else None),
            )
        )

    embeddings = (await db.scalars(
        select(CodexEmbeddingJob).where(CodexEmbeddingJob.project_id.in_(keys["embedding"]))
    )).all() if keys["embedding"] else []
    for job in embeddings:
        ctx = contexts["embedding", job.project_id]
        total = job.embedded_count + job.remaining_count
        progress = min(100, round(job.embedded_count / total * 100)) if total else (100 if ctx.state == "succeeded" else 0)
        items.append(
            TaskItem(
                id=f"embedding:{job.project_id}",
                kind="embedding",
                title="设定库语义索引",
                project_id=job.project_id,
                project_title=ctx.project_title,
                state=ctx.state,
                source_status=job.status,
                progress=progress,
                progress_label=f"{job.embedded_count:,} / {total:,} 条" if total else None,
                created_at=_iso(job.created_at) or "",
                updated_at=_iso(job.updated_at) or _iso(job.created_at) or "",
                started_at=_iso(job.started_at),
                finished_at=_iso(job.completed_at or job.exhausted_at),
                error_code=job.error_code,
                error_detail=public_task_error(job.last_error),
                open_path=f"/projects/{_path_segment(job.project_id)}/codex",
                retry=(_embedding_retry(job.project_id) if ctx.state == "failed"
                       and ProjectPermission.MANAGE_CODEX in permissions[job.project_id] else None),
            )
        )

    outbox_rows = (await db.scalars(
        select(OutboxEvent).where(OutboxEvent.id.in_(keys["outbox"]))
    )).all() if keys["outbox"] else []
    for event in outbox_rows:
        ctx = contexts["outbox", str(event.id)]
        project_id = ctx.project_id
        title, path = _event_destination(event.topic, project_id, ctx.chapter_id)
        retry = _outbox_retry(event, permissions[project_id]) if ctx.state == "failed" else None
        items.append(
            TaskItem(
                id=f"outbox:{event.id}",
                kind="outbox",
                title=title,
                project_id=project_id,
                project_title=ctx.project_title,
                chapter_id=ctx.chapter_id,
                chapter_index=ctx.ordinal,
                chapter_title=ctx.chapter_title,
                state=ctx.state,
                source_status=event.status,
                progress=None,
                progress_label=("等待投递" if ctx.state == "queued" else "已投递" if ctx.state == "succeeded" else None),
                created_at=_iso(event.created_at) or "",
                updated_at=_iso(event.updated_at) or _iso(event.created_at) or "",
                error_detail=public_task_error(event.last_error) if ctx.state == "failed" else None,
                open_path=path,
                retry=retry,
            )
        )

    positions = {f"{row.kind}:{row.record_id}": i for i, row in enumerate(page)}
    items.sort(key=lambda item: positions[item.id])
    return TaskOverviewResponse(
        generated_at=_iso(datetime.now(UTC)) or "",
        counts=TaskCounts(total=sum(counts.values()), **counts),
        items=items,
        limit=limit,
        offset=offset,
        total_matching=total_matching,
        has_more=offset + limit < total_matching,
    )


__all__ = ["router"]
