"""
Consistency API - status, scan, issues, resolutions with authentication
"""
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional, get_args
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import ProjectPermission, get_current_user, get_project_permissions, verify_project_permission
from config import settings
from db.models_codex import CodexEntry
from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyClaim, ConsistencyRun, GuardIssueEvidence, GuardResolution
from db.models_core import Chapter, ChapterBody, User
from db.models_guard import Foreshadow, GuardIssue
from db.session import get_db
from services import summary_refresh
from services.chapter_order import ordered_chapter_index
from services.claim_link_repair import LinkRepair, repair_missing_links
from services.consistency import PIPELINE_VERSION, get_or_create_run
from services.exporting import html_to_text
from services.outbox import OutboxService
from services.task_errors import public_task_error
from services.temporal_decisions import (
    TemporalClaimNotFoundError,
    TemporalDecisionConflictError,
    TemporalDecisionError,
    decide_temporal_review,
    list_temporal_reviews,
)
from services.temporal_reflow import enqueue_temporal_rescans, reflow_project_timeline
from services.timeline_board import build_timeline_board
from services.timeline_entries import (
    TimelineEntryConflictError,
    TimelineEntryError,
    TimelineEntryNotFoundError,
    archive_timeline_entry,
    create_timeline_entry,
    update_timeline_entry,
)

router = APIRouter(tags=["consistency"])


class ConsistencyPhases(BaseModel):
    """三条支线各自的状态（pending / running / succeeded / failed）。

    单个 status 表达不了并行支线：扫描成功而摘要仍在跑时，run 既不是 completed 也
    不是 failed。调用方要判断「摘要能不能用」必须看 summary，不能看 status。
    """

    extract: str
    summary: str
    scan: str


class ConsistencyStatusResponse(BaseModel):
    chapter_id: str
    body_rev: int
    pipeline_version: str
    status: str
    #: 三个阶段的独立状态；status=completed 蕴含三者都是 succeeded
    phases: ConsistencyPhases
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    error_code: Optional[str] = None
    #: 首个失败原因的详情（只保留根因，后发生的连带失败不覆盖它）
    error_detail: Optional[str] = None


class ScanRequest(BaseModel):
    chapter_id: str
    body_rev: int = Field(gt=0)
    trigger: str = "manual_scan"
    retry_failed_only: bool = False


class ScanResponse(BaseModel):
    run_id: int
    status: str


class SummaryRefreshRequest(BaseModel):
    body_rev: int = Field(gt=0, strict=True)
    summary_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm_model_usage: StrictBool


class SummaryRefreshResponse(BaseModel):
    body_rev: int
    state: Literal["ready", "queued", "running", "failed", "succeeded"]
    summary_revision: str
    summary: str
    language_warning: bool
    model: str
    queued: bool = False


class IssueListItem(BaseModel):
    id: str
    chapter_id: str
    issue_type: str
    severity: str
    description: str
    status: str
    resolved: bool
    issue_rev: int
    confidence: float
    chapter_index: int
    chapter_title: str
    evidence: list[dict]
    actions: list[str]
    arbitration_status: str
    arbitration_confidence: Optional[float] = None
    arbitration_rationale: Optional[str] = None
    updated_at: str


class IssueDetailResponse(BaseModel):
    id: str
    project_id: str
    chapter_id: str
    entry_id: Optional[str]
    issue_type: str
    rule_version: str
    fingerprint: str
    severity: str
    confidence: float
    description: str
    evidence: dict
    anchor: dict
    actions: list[str]
    status: str
    issue_rev: int
    resolved: bool
    resolution: Optional[str]
    false_positive: bool
    arbitration_status: str
    arbitration_confidence: Optional[float]
    arbitration_rationale: Optional[str]
    arbitration_model: Optional[str]
    arbitration_version: Optional[str]
    arbitration_error: Optional[str]
    arbitrated_at: Optional[str]


#: GuardResolution.action 的 CHECK 约束允许值，必须与 ORM 保持一致。
ResolutionAction = Literal[
    "accept_old_fact",
    "accept_new_fact",
    "intentional_exception",
    "false_positive",
    "fixed_in_body",
    "defer",
]
VALID_RESOLUTION_ACTIONS: tuple[str, ...] = get_args(ResolutionAction)


class ResolveIssueRequest(BaseModel):
    action: ResolutionAction
    note: Optional[str] = None
    issue_rev: int


class ProjectScanResponse(BaseModel):
    queued: int
    run_ids: list[int]


class FailedScanBatch(BaseModel):
    """Only retry the exact failed revisions confirmed by the author."""

    failed_revisions: dict[str, int] = Field(min_length=1, max_length=10)


class TimelineReflowResponse(BaseModel):
    claims_examined: int
    claims_changed: int
    affected_chapter_ids: list[str]
    resolved: int
    unresolved: int
    ambiguous: int
    cyclic: int
    cycles: list[list[str]]
    rescans_queued: int
    rescan_run_ids: list[int]


class TemporalReviewItemResponse(BaseModel):
    claim_id: int
    chapter_id: Optional[str]
    chapter_index: Optional[int]
    chapter_title: Optional[str]
    event_ref: Optional[str]
    relation: Optional[str]
    relation_ref: Optional[str]
    original: str
    normalized: str
    offset_min_seconds: float
    offset_max_seconds: float
    dependency_status: str
    override_seconds: Optional[float]
    override_version: int


class TemporalDecisionRequest(BaseModel):
    action: Literal["confirm", "clear"]
    expected_version: int = Field(ge=0)
    offset_seconds: Optional[float] = None


class TemporalDecisionResponse(BaseModel):
    item: TemporalReviewItemResponse
    reflow: TimelineReflowResponse


class TimelineBoardEventResponse(BaseModel):
    event_id: str
    source: Literal["extracted", "planned"]
    claim_id: Optional[int]
    entry_id: Optional[str]
    timeline_id: str
    event_ref: str
    detail: Optional[str]
    chapter_id: Optional[str]
    chapter_index: Optional[int]
    chapter_title: Optional[str]
    time_text: Optional[str]
    story_order: Optional[float]
    placement_status: Literal["placed", "review", "ambiguous", "cyclic", "unplaced"]
    dependency_status: str
    relation: Optional[str]
    relation_ref: Optional[str]
    source_anchor: Optional[str]
    confidence: Optional[float]
    resolution_source: Optional[str]
    time_start: Optional[str]
    time_end: Optional[str]
    editable: bool
    revision: Optional[int]


class TimelineBoardLaneResponse(BaseModel):
    timeline_id: str
    label: str
    event_count: int
    placed_count: int
    review_count: int
    events: list[TimelineBoardEventResponse]


class TimelineBoardResponse(BaseModel):
    lanes: list[TimelineBoardLaneResponse]
    event_count: int
    placed_count: int
    review_count: int
    unplaced_count: int
    story_order_min: Optional[float]
    story_order_max: Optional[float]


class TimelineEntryWriteRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    detail: Optional[str] = Field(default=None, max_length=2000)
    timeline_id: str = Field(default="main", min_length=1, max_length=64)
    chapter_id: Optional[str] = Field(default=None, max_length=32)
    time_text: Optional[str] = Field(default=None, max_length=200)
    story_order: Optional[float] = None
    time_start: Optional[datetime] = None
    time_end: Optional[datetime] = None


class TimelineEntryUpdateRequest(TimelineEntryWriteRequest):
    expected_rev: int = Field(ge=1)


class TimelineEntryDeleteRequest(BaseModel):
    expected_rev: int = Field(ge=1)


class TimelineEntryResponse(BaseModel):
    id: str
    project_id: str
    chapter_id: Optional[str]
    timeline_id: str
    title: str
    detail: Optional[str]
    time_text: Optional[str]
    story_order: Optional[float]
    time_start: Optional[str]
    time_end: Optional[str]
    status: str
    rev: int
    created_at: str
    updated_at: str


def _timeline_entry_response(entry) -> TimelineEntryResponse:
    return TimelineEntryResponse(
        id=entry.id,
        project_id=entry.project_id,
        chapter_id=entry.chapter_id,
        timeline_id=entry.timeline_id,
        title=entry.title,
        detail=entry.detail,
        time_text=entry.time_text,
        story_order=float(entry.story_order) if entry.story_order is not None else None,
        time_start=entry.time_start.isoformat() if entry.time_start is not None else None,
        time_end=entry.time_end.isoformat() if entry.time_end is not None else None,
        status=entry.status,
        rev=entry.rev,
        created_at=entry.created_at.isoformat(),
        updated_at=entry.updated_at.isoformat(),
    )


def _raise_timeline_entry_error(exc: Exception) -> None:
    if isinstance(exc, TimelineEntryNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, TimelineEntryConflictError):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "TIMELINE_ENTRY_CONFLICT",
                "message": str(exc),
                "current_rev": exc.current_rev,
            },
        ) from exc
    raise HTTPException(status_code=422, detail=str(exc)) from exc


class RunOverview(BaseModel):
    chapter_id: str
    chapter_index: int
    chapter_title: str
    body_rev: int
    status: str
    phases: ConsistencyPhases
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    updated_at: str


class ProjectConsistencyOverview(BaseModel):
    can_run_guard: bool
    body_revisions: dict[str, int]
    status: str
    queued: int
    running: int
    completed: int
    failed: int
    outbox_pending: int
    outbox_dead_letter: int
    latest_activity_at: Optional[str]
    runs: list[RunOverview]


ACTIVE_RUN_STATES = {"pending", "extracting", "summarizing", "scanning"}
# Celery's hard limit is 30 minutes.  Manual recovery must not reset a valid
# streamed extraction while it is still inside that execution envelope.
STALE_RUN_AFTER = timedelta(minutes=31)


async def prepare_manual_run(
    db: AsyncSession,
    *,
    project_id: str,
    chapter_id: str,
    body_rev: int,
    retry_failed_only: bool = False,
) -> tuple[int, bool]:
    """Return ``(run_id, should_enqueue)`` for a manual current-revision scan.

    Fresh active runs are left alone. Terminal runs and active runs older than
    the worker hard timeout are reset so a user can recover a failed or lost
    task without violating the unique run key.
    """
    result = await db.execute(
        select(ConsistencyRun).where(
            ConsistencyRun.chapter_id == chapter_id,
            ConsistencyRun.body_rev == body_rev,
            ConsistencyRun.pipeline_version == PIPELINE_VERSION,
        ).with_for_update()
    )
    existing = result.scalar_one_or_none()
    if retry_failed_only and (existing is None or existing.status != "failed"):
        return (existing.id if existing else 0), False
    if existing is None:
        return (
            await get_or_create_run(
                db,
                project_id=project_id,
                chapter_id=chapter_id,
                body_rev=body_rev,
                pipeline_version=PIPELINE_VERSION,
                trigger="manual_scan",
            ),
            True,
        )

    updated_at = existing.updated_at
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    if existing.status in ACTIVE_RUN_STATES and updated_at >= datetime.now(timezone.utc) - STALE_RUN_AFTER:
        return existing.id, False

    # A failed-only request is bound to this exact revision and pipeline.
    # Successful phases committed their outputs atomically. A full rescan
    # still rebuilds the entire graph, as does a failed extraction.
    resume = retry_failed_only and existing.extract_state == "succeeded" and (
        existing.summary_state != "succeeded" or existing.scan_state != "succeeded"
    )
    await db.execute(
        update(ConsistencyRun)
        .where(ConsistencyRun.id == existing.id)
        .values(
            status="pending",
            extract_state="succeeded" if resume else "pending",
            summary_state="succeeded" if resume and existing.summary_state == "succeeded" else "pending",
            scan_state="succeeded" if resume and existing.scan_state == "succeeded" else "pending",
            trigger="manual_scan",
            started_at=None,
            finished_at=None,
            error_code=None,
            error_detail=None,
            updated_at=datetime.now(timezone.utc),
        )
    )
    return existing.id, True


@router.get("/status/{chapter_id}/{body_rev}", response_model=ConsistencyStatusResponse)
async def get_consistency_status(
    chapter_id: str,
    body_rev: int,
    pipeline_version: str = PIPELINE_VERSION,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取章节版本的一致性处理状态"""
    result = await db.execute(
        select(ConsistencyRun)
        .join(Chapter, Chapter.id == ConsistencyRun.chapter_id)
        .where(
            ConsistencyRun.chapter_id == chapter_id,
            ConsistencyRun.body_rev == body_rev,
            ConsistencyRun.pipeline_version == pipeline_version,
            Chapter.deleted_at.is_(None),
        )
        .limit(1)
    )
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Consistency run not found")

    # Verify project access
    await verify_project_permission(run.project_id, ProjectPermission.VIEW, user, db)

    return ConsistencyStatusResponse(
        chapter_id=run.chapter_id,
        body_rev=run.body_rev,
        pipeline_version=run.pipeline_version,
        status=run.status,
        phases=ConsistencyPhases(
            extract=run.extract_state,
            summary=run.summary_state,
            scan=run.scan_state,
        ),
        started_at=run.started_at.isoformat() if run.started_at else None,
        finished_at=run.finished_at.isoformat() if run.finished_at else None,
        error_code=run.error_code,
        error_detail=public_task_error(run.error_detail),
    )


async def _summary_target(
    project_id: str, chapter_id: str, rev: int, user: User, db: AsyncSession, *, lock: bool,
) -> summary_refresh.Target:
    _, grants = await get_project_permissions(project_id, user, db)
    if not {ProjectPermission.RUN_GUARD, ProjectPermission.GENERATE} <= grants:
        raise HTTPException(status_code=403, detail="需要同时具备一致性守卫和生成权限。")
    try:
        return await summary_refresh.load_target(db, project_id, chapter_id, rev, lock=lock)
    except summary_refresh.SummaryUnavailableError:
        raise HTTPException(status_code=409, detail="正文版本已变更，或本版没有已完成的摘要。请刷新后重试。") from None


async def _private_summary_response(response: Response) -> None:
    # Both preview and confirmation include the active manuscript summary.
    response.headers["Cache-Control"] = "private, no-store"


@router.get(
    "/projects/{project_id}/chapters/{chapter_id}/summary", response_model=SummaryRefreshResponse,
    dependencies=[Depends(_private_summary_response)],
)
async def get_chapter_summary(
    project_id: str, chapter_id: str, body_rev: int,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Preview the active saved summary and cost scope. This never submits work."""
    target = await _summary_target(project_id, chapter_id, body_rev, user, db, lock=False)
    event = await summary_refresh.receipt(db, chapter_id, body_rev)
    if summary_refresh.state(event) == "succeeded":
        # A publication between these two reads must not pair the previous
        # content with a successful terminal result.
        await db.refresh(target.summary)
    return SummaryRefreshResponse(
        body_rev=body_rev, state=summary_refresh.state(event), summary_revision=target.revision,
        language_warning=not summary_refresh.usable_summary(target.content_html, target.summary.content),
        summary=target.summary.content, model=settings.consistency_summary_model,
    )


@router.post(
    "/projects/{project_id}/chapters/{chapter_id}/summary/refresh",
    response_model=SummaryRefreshResponse, status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_private_summary_response)],
)
async def refresh_chapter_summary(
    project_id: str, chapter_id: str, request: SummaryRefreshRequest,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Refresh only the approved summary, never claims, rules, issues or the body."""
    if not request.confirm_model_usage:
        raise HTTPException(status_code=422, detail="请先确认调用模型可能产生的上游费用。")
    target = await _summary_target(project_id, chapter_id, request.body_rev, user, db, lock=True)
    if target.revision != request.summary_revision:
        raise HTTPException(status_code=409, detail="摘要或模型已更新，请刷新并重新确认。")
    try:
        state, queued = await summary_refresh.enqueue(db, target, user.id)
    except summary_refresh.SummaryUnavailableError:
        raise HTTPException(status_code=409, detail="上次任务正在结束，请刷新后重试。") from None
    result = SummaryRefreshResponse(
        body_rev=request.body_rev, state=state, summary_revision=target.revision,
        language_warning=not summary_refresh.usable_summary(target.content_html, target.summary.content),
        summary=target.summary.content, model=settings.consistency_summary_model, queued=queued,
    )
    await db.commit()
    return result


@router.post("/scan", response_model=ScanResponse)
async def trigger_consistency_scan(
    request: ScanRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """触发一致性扫描"""
    # Get chapter and verify access
    result = await db.execute(
        select(Chapter).where(Chapter.id == request.chapter_id, Chapter.deleted_at.is_(None))
    )
    chapter = result.scalar_one_or_none()
    if not chapter:
        raise HTTPException(status_code=404, detail="Chapter not found")

    await verify_project_permission(chapter.project_id, ProjectPermission.RUN_GUARD, user, db)

    body = (await db.execute(
        select(ChapterBody.rev, ChapterBody.content_html)
        .where(ChapterBody.chapter_id == chapter.id)
        .with_for_update()
    )).one_or_none()
    if not body or body.rev != request.body_rev:
        raise HTTPException(status_code=409, detail="正文版本已变更，请刷新后再扫描。")
    if not html_to_text(body.content_html).strip():
        raise HTTPException(status_code=422, detail="本章尚无正文，请先写入内容。")

    run_id, should_enqueue = await prepare_manual_run(
        db,
        project_id=chapter.project_id,
        chapter_id=request.chapter_id,
        body_rev=request.body_rev,
        retry_failed_only=request.retry_failed_only,
    )
    if request.retry_failed_only and not should_enqueue:
        raise HTTPException(status_code=409, detail="这次扫描已不在失败状态，请刷新任务列表。")

    if should_enqueue:
        await OutboxService.enqueue(
            db,
            topic="consistency.manual_scan",
            aggregate_id=f"{request.chapter_id}:{request.body_rev}:{uuid4().hex}",
            aggregate_rev=request.body_rev,
            payload={
                "run_id": run_id,
                "project_id": chapter.project_id,
                "chapter_id": request.chapter_id,
                "body_rev": request.body_rev,
                "trigger": "manual_scan",
                **({"retry_failed_only": True} if request.retry_failed_only else {}),
            },
        )
    await db.commit()

    status_result = await db.execute(
        select(ConsistencyRun.status).where(ConsistencyRun.id == run_id)
    )

    return ScanResponse(
        run_id=run_id,
        status=status_result.scalar_one(),
    )


@router.post("/projects/{project_id}/scan", response_model=ProjectScanResponse)
async def trigger_project_scan(
    project_id: str,
    request: FailedScanBatch | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把作品内所有已有正文的当前版本加入一致性扫描队列。"""
    await verify_project_permission(project_id, ProjectPermission.RUN_GUARD, user, db)
    statement = (
        select(Chapter.id, ChapterBody.rev, ChapterBody.content_html)
        .join(ChapterBody, ChapterBody.chapter_id == Chapter.id)
        .where(Chapter.project_id == project_id, Chapter.deleted_at.is_(None), ChapterBody.rev > 0)
        .order_by(Chapter.idx, Chapter.id)
        .with_for_update(of=ChapterBody)
    )
    if request:
        statement = statement.where(Chapter.id.in_(request.failed_revisions))
    result = await db.execute(statement)

    run_ids: list[int] = []
    for chapter_id, rev, html in result:
        if request and request.failed_revisions.get(chapter_id) != rev:
            continue
        if not html_to_text(html).strip():
            continue
        run_id, should_enqueue = await prepare_manual_run(
            db,
            project_id=project_id,
            chapter_id=chapter_id,
            body_rev=rev,
            retry_failed_only=request is not None,
        )
        if not should_enqueue:
            continue
        await OutboxService.enqueue(
            db,
            topic="consistency.manual_scan",
            aggregate_id=f"{chapter_id}:{rev}:{uuid4().hex}",
            aggregate_rev=rev,
            payload={
                "run_id": run_id,
                "project_id": project_id,
                "chapter_id": chapter_id,
                "body_rev": rev,
                "trigger": "manual_scan",
                **({"retry_failed_only": True} if request is not None else {}),
            },
        )
        run_ids.append(run_id)

    await db.commit()
    return ProjectScanResponse(queued=len(run_ids), run_ids=run_ids)


@router.post("/projects/{project_id}/codex/relink", response_model=LinkRepair)
async def relink_project_claims(
    project_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LinkRepair:
    """Use confirmed names from this project only, without invoking a model."""
    await verify_project_permission(project_id, ProjectPermission.RUN_GUARD, user, db)
    result = await repair_missing_links(db, project_id)
    await db.commit()
    return result


@router.post(
    "/projects/{project_id}/timeline/reflow",
    response_model=TimelineReflowResponse,
)
async def reflow_project_temporal_dependencies(
    project_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TimelineReflowResponse:
    """Recompute all accepted temporal claims after an upstream anchor edit.

    Exact unambiguous chains receive a new ``story_order`` immediately. Fuzzy,
    ambiguous, and cyclic dependencies remain excluded from hard rules and are
    returned as diagnostics for the author.
    """
    await verify_project_permission(project_id, ProjectPermission.RUN_GUARD, user, db)
    result = await reflow_project_timeline(db, project_id=project_id)
    run_ids = await enqueue_temporal_rescans(
        db,
        project_id=project_id,
        chapter_ids=result.affected_chapter_ids,
        cause_id=f"manual-reflow-{user.id}-{uuid4().hex[:8]}",
    )
    await db.commit()
    return TimelineReflowResponse(
        **result.as_dict(),
        rescans_queued=len(run_ids),
        rescan_run_ids=run_ids,
    )


@router.get(
    "/projects/{project_id}/timeline/reviews",
    response_model=list[TemporalReviewItemResponse],
)
async def get_project_temporal_reviews(
    project_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[TemporalReviewItemResponse]:
    await verify_project_permission(project_id, ProjectPermission.VIEW, user, db)
    items = await list_temporal_reviews(db, project_id=project_id)
    return [TemporalReviewItemResponse(**item.as_dict()) for item in items]


@router.get(
    "/projects/{project_id}/timeline/board",
    response_model=TimelineBoardResponse,
)
async def get_project_timeline_board(
    project_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TimelineBoardResponse:
    await verify_project_permission(project_id, ProjectPermission.VIEW, user, db)
    board = await build_timeline_board(db, project_id=project_id)
    return TimelineBoardResponse(**board.as_dict())


@router.post(
    "/projects/{project_id}/timeline/entries",
    response_model=TimelineEntryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_timeline_entry(
    project_id: str,
    request: TimelineEntryWriteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TimelineEntryResponse:
    await verify_project_permission(project_id, ProjectPermission.MANAGE_TIMELINE, user, db)
    try:
        entry = await create_timeline_entry(
            db,
            project_id=project_id,
            actor_id=user.id,
            **request.model_dump(),
        )
    except TimelineEntryError as exc:
        await db.rollback()
        _raise_timeline_entry_error(exc)
    await db.commit()
    await db.refresh(entry)
    return _timeline_entry_response(entry)


@router.put(
    "/projects/{project_id}/timeline/entries/{entry_id}",
    response_model=TimelineEntryResponse,
)
async def update_project_timeline_entry(
    project_id: str,
    entry_id: str,
    request: TimelineEntryUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TimelineEntryResponse:
    await verify_project_permission(project_id, ProjectPermission.MANAGE_TIMELINE, user, db)
    try:
        entry = await update_timeline_entry(
            db,
            project_id=project_id,
            entry_id=entry_id,
            **request.model_dump(),
        )
    except (TimelineEntryError, TimelineEntryNotFoundError, TimelineEntryConflictError) as exc:
        await db.rollback()
        _raise_timeline_entry_error(exc)
    await db.commit()
    await db.refresh(entry)
    return _timeline_entry_response(entry)


@router.delete(
    "/projects/{project_id}/timeline/entries/{entry_id}",
    response_model=TimelineEntryResponse,
)
async def delete_project_timeline_entry(
    project_id: str,
    entry_id: str,
    request: TimelineEntryDeleteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TimelineEntryResponse:
    await verify_project_permission(project_id, ProjectPermission.MANAGE_TIMELINE, user, db)
    try:
        entry = await archive_timeline_entry(
            db,
            project_id=project_id,
            entry_id=entry_id,
            expected_rev=request.expected_rev,
        )
    except (TimelineEntryNotFoundError, TimelineEntryConflictError) as exc:
        await db.rollback()
        _raise_timeline_entry_error(exc)
    await db.commit()
    await db.refresh(entry)
    return _timeline_entry_response(entry)


@router.post(
    "/projects/{project_id}/timeline/reviews/{claim_id}",
    response_model=TemporalDecisionResponse,
)
async def decide_project_temporal_review(
    project_id: str,
    claim_id: int,
    request: TemporalDecisionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TemporalDecisionResponse:
    await verify_project_permission(project_id, ProjectPermission.MANAGE_TIMELINE, user, db)
    if request.action == "confirm" and request.offset_seconds is None:
        raise HTTPException(status_code=422, detail="offset_seconds is required for confirm")
    try:
        result = await decide_temporal_review(
            db,
            project_id=project_id,
            claim_id=claim_id,
            actor_id=user.id,
            action=request.action,
            expected_version=request.expected_version,
            offset_seconds=request.offset_seconds,
        )
    except TemporalClaimNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TemporalDecisionConflictError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail={
                "code": "TEMPORAL_DECISION_CONFLICT",
                "message": str(exc),
                "current_version": exc.current_version,
            },
        ) from exc
    except TemporalDecisionError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    return TemporalDecisionResponse(
        item=TemporalReviewItemResponse(**result.item.as_dict()),
        reflow=TimelineReflowResponse(
            **result.reflow.as_dict(),
            rescans_queued=len(result.rescan_run_ids),
            rescan_run_ids=result.rescan_run_ids,
        ),
    )
class EvidenceCoverage(BaseModel):
    facts: int
    chapters: int
    linked: int
    ordered: int
    ordered_chapters: int


@router.get("/projects/{project_id}/evidence-coverage", response_model=EvidenceCoverage)
async def get_evidence_coverage(
    project_id: str,
    chapter_id: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只在守卫页按需统计当前正文证据，避免在侧栏轮询时扫描整本事实库。"""
    await verify_project_permission(project_id, ProjectPermission.VIEW, user, db)
    claim = ConsistencyClaim
    confirmed = select(CodexEntry.id).where(
        CodexEntry.project_id == project_id, CodexEntry.status == "confirmed",
    )
    linked = or_(claim.subject_entry_id.in_(confirmed), claim.object_entry_id.in_(confirmed))
    ordered = claim.story_order.is_not(None)
    query = (
        select(
            func.count().label("facts"),
            func.count(claim.chapter_id.distinct()).label("chapters"),
            func.count().filter(linked).label("linked"),
            func.count().filter(ordered).label("ordered"),
            func.count(claim.chapter_id.distinct()).filter(ordered).label("ordered_chapters"),
        )
        .select_from(claim)
        .join(Chapter, Chapter.id == claim.chapter_id)
        .join(ChapterBody, ChapterBody.chapter_id == Chapter.id)
        .where(
            claim.project_id == project_id,
            Chapter.project_id == project_id,
            Chapter.deleted_at.is_(None),
            claim.source_kind == "body",
            claim.body_rev == ChapterBody.rev,
            claim.status == "accepted",
        )
    )
    if chapter_id is not None:
        query = query.where(Chapter.id == chapter_id)
    return (await db.execute(query)).mappings().one()


@router.get("/projects/{project_id}/overview", response_model=ProjectConsistencyOverview)
async def get_project_consistency_overview(
    project_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回当前稿件的覆盖情况，未扫描和旧稿不能代表当前正文。"""
    _, grants = await get_project_permissions(project_id, user, db)
    if ProjectPermission.VIEW not in grants:
        raise HTTPException(status_code=403, detail="Access denied")
    chapters = ordered_chapter_index([project_id])
    result = await db.execute(
        select(
            chapters, ChapterBody.rev, ConsistencyRun,
            # 只有旧版字数为零的章节需要核实内容。正常章节不将整本正文带回应用。
            case((chapters.c.words == 0, ChapterBody.content_html)).label("zero_word_html"),
        )
        .select_from(chapters)
        .join(ChapterBody, ChapterBody.chapter_id == chapters.c.id)
        .outerjoin(ConsistencyRun, and_(
            ConsistencyRun.chapter_id == chapters.c.id, ConsistencyRun.project_id == project_id,
            ConsistencyRun.body_rev == ChapterBody.rev, ConsistencyRun.pipeline_version == PIPELINE_VERSION,
        ))
        .where(ChapterBody.rev > 0)
        .order_by(chapters.c.ordinal)
    )
    chapters_with_body = [row for row in result if row.words > 0 or html_to_text(row.zero_word_html)]
    body_revisions = {c.id: c.rev for c in chapters_with_body}
    rows = [(c.ConsistencyRun, c) for c in chapters_with_body if c.ConsistencyRun]
    queued = sum(run.status == "pending" for run, _ in rows)
    running = sum(run.status in {"extracting", "summarizing", "scanning"} for run, _ in rows)
    completed = sum(run.status == "completed" for run, _ in rows)
    failed = sum(run.status == "failed" for run, _ in rows)

    event_counts = dict((await db.execute(
        select(OutboxEvent.status, func.count())
        .where(
            OutboxEvent.topic.in_(("chapter.body_saved", "consistency.manual_scan")),
            OutboxEvent.payload["project_id"].as_string() == project_id,
            OutboxEvent.status.in_(("pending", "dispatching", "dead_letter")),
        )
        .group_by(OutboxEvent.status)
    )).all())
    outbox_pending = event_counts.get("pending", 0) + event_counts.get("dispatching", 0)
    outbox_dead_letter = event_counts.get("dead_letter", 0)

    latest_activity = max((run.updated_at for run, _ in rows), default=None)
    if running:
        overall = "running"
    elif outbox_pending or queued:
        overall = "queued"
    elif failed or outbox_dead_letter:
        overall = "failed"
    elif completed:
        overall = "completed"
    else:
        overall = "idle"

    return ProjectConsistencyOverview(
        can_run_guard=ProjectPermission.RUN_GUARD in grants,
        body_revisions=body_revisions,
        status=overall,
        queued=queued,
        running=running,
        completed=completed,
        failed=failed,
        outbox_pending=outbox_pending,
        outbox_dead_letter=outbox_dead_letter,
        latest_activity_at=latest_activity.isoformat() if latest_activity else None,
        runs=[
            RunOverview(
                chapter_id=run.chapter_id,
                chapter_index=chapter.ordinal,
                chapter_title=chapter.title,
                body_rev=run.body_rev,
                status=run.status,
                phases=ConsistencyPhases(
                    extract=run.extract_state,
                    summary=run.summary_state,
                    scan=run.scan_state,
                ),
                error_code=run.error_code,
                error_detail=public_task_error(run.error_detail),
                updated_at=run.updated_at.isoformat(),
            )
            for run, chapter in rows
        ],
    )


@router.get("/issues/{project_id}", response_model=list[IssueListItem])
async def list_issues(
    project_id: str,
    chapter_id: Optional[str] = None,
    status_filter: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出一致性问题"""
    await verify_project_permission(project_id, ProjectPermission.VIEW, user, db)

    query = (
        select(GuardIssue, Chapter)
        .join(Chapter, Chapter.id == GuardIssue.chapter_id)
        .where(GuardIssue.project_id == project_id, Chapter.deleted_at.is_(None))
    )

    if chapter_id:
        query = query.where(GuardIssue.chapter_id == chapter_id)
    if status_filter:
        query = query.where(GuardIssue.status == status_filter)

    result = await db.execute(query)
    rows = result.all()
    issue_ids = [issue.id for issue, _ in rows]
    evidence_by_issue: dict[str, list[dict]] = {issue_id: [] for issue_id in issue_ids}
    if issue_ids:
        evidence_result = await db.execute(
            select(GuardIssueEvidence)
            .where(GuardIssueEvidence.issue_id.in_(issue_ids))
            .order_by(GuardIssueEvidence.issue_id, GuardIssueEvidence.sort_order)
        )
        labels = {"expected": "已有事实", "actual": "本次正文", "context": "相关上下文"}
        for evidence in evidence_result.scalars().all():
            evidence_by_issue[evidence.issue_id].append({
                "label": labels.get(evidence.side, evidence.side),
                "text": evidence.quote or "暂无可引用原文",
                "accent": evidence.side == "actual",
                "chapter_id": evidence.chapter_id,
                "paragraph_id": evidence.paragraph_id,
            })

    return [
        IssueListItem(
            id=issue.id,
            chapter_id=issue.chapter_id,
            issue_type=issue.issue_type,
            severity=issue.severity,
            description=issue.description,
            status=issue.status,
            resolved=issue.resolved,
            issue_rev=issue.issue_rev,
            confidence=float(issue.confidence),
            chapter_index=chapter.idx,
            chapter_title=chapter.title,
            evidence=evidence_by_issue[issue.id],
            actions=issue.actions,
            arbitration_status=issue.arbitration_status,
            arbitration_confidence=(
                float(issue.arbitration_confidence)
                if issue.arbitration_confidence is not None
                else None
            ),
            arbitration_rationale=issue.arbitration_rationale,
            updated_at=issue.updated_at.isoformat(),
        )
        for issue, chapter in rows
    ]


@router.get("/issues/{project_id}/{issue_id}", response_model=IssueDetailResponse)
async def get_issue_detail(
    project_id: str,
    issue_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取问题详情"""
    await verify_project_permission(project_id, ProjectPermission.VIEW, user, db)

    result = await db.execute(
        select(GuardIssue)
        .join(Chapter, Chapter.id == GuardIssue.chapter_id)
        .where(
            GuardIssue.id == issue_id,
            GuardIssue.project_id == project_id,
            Chapter.deleted_at.is_(None),
        )
    )
    issue = result.scalar_one_or_none()

    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    return IssueDetailResponse(
        id=issue.id,
        project_id=issue.project_id,
        chapter_id=issue.chapter_id,
        entry_id=issue.entry_id,
        issue_type=issue.issue_type,
        rule_version=issue.rule_version,
        fingerprint=issue.fingerprint,
        severity=issue.severity,
        confidence=float(issue.confidence),
        description=issue.description,
        evidence=issue.evidence,
        anchor=issue.anchor,
        actions=issue.actions,
        status=issue.status,
        issue_rev=issue.issue_rev,
        resolved=issue.resolved,
        resolution=issue.resolution,
        false_positive=issue.false_positive,
        arbitration_status=issue.arbitration_status,
        arbitration_confidence=(
            float(issue.arbitration_confidence)
            if issue.arbitration_confidence is not None
            else None
        ),
        arbitration_rationale=issue.arbitration_rationale,
        arbitration_model=issue.arbitration_model,
        arbitration_version=issue.arbitration_version,
        arbitration_error=public_task_error(issue.arbitration_error),
        arbitrated_at=issue.arbitrated_at.isoformat() if issue.arbitrated_at else None,
    )


@router.post("/issues/{project_id}/{issue_id}/resolve")
async def resolve_issue(
    project_id: str,
    issue_id: str,
    request: ResolveIssueRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """处置一致性问题 - 使用 issue_rev 乐观锁"""
    await verify_project_permission(project_id, ProjectPermission.RESOLVE_GUARD, user, db)

    # 用带 issue_rev 条件的原子 UPDATE 实现乐观并发控制：
    # 并发的两个相同 issue_rev 请求里，只有一个能命中 rowcount==1。
    update_result = await db.execute(
        update(GuardIssue)
        .where(
            GuardIssue.id == issue_id,
            GuardIssue.project_id == project_id,
            GuardIssue.issue_rev == request.issue_rev,
            GuardIssue.chapter_id.in_(select(Chapter.id).where(Chapter.deleted_at.is_(None))),
        )
        .values(
            status="false_positive" if request.action == "false_positive" else "resolved",
            resolved=True,
            resolution=request.action,
            false_positive=request.action == "false_positive",
            issue_rev=GuardIssue.issue_rev + 1,
            updated_at=datetime.now(timezone.utc),
        )
    )

    if update_result.rowcount == 0:
        # 要么 issue 不存在（404），要么 issue_rev 不匹配（409）
        existing = await db.execute(
            select(GuardIssue.issue_rev)
            .join(Chapter, Chapter.id == GuardIssue.chapter_id)
            .where(
                GuardIssue.id == issue_id,
                GuardIssue.project_id == project_id,
                Chapter.deleted_at.is_(None),
            )
        )
        current_rev = existing.scalar_one_or_none()
        if current_rev is None:
            await db.rollback()
            raise HTTPException(status_code=404, detail="Issue not found")
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Issue revision mismatch: expected {request.issue_rev}, current {current_rev}",
        )

    if request.action == "fixed_in_body":
        lifecycle_row = (
            await db.execute(
                select(Foreshadow, ConsistencyRun.chapter_id)
                .join(GuardIssue, GuardIssue.entry_id == Foreshadow.entry_id)
                .join(ConsistencyRun, ConsistencyRun.id == GuardIssue.run_id)
                .where(
                    GuardIssue.id == issue_id,
                    GuardIssue.project_id == project_id,
                    GuardIssue.issue_type == "foreshadow_overdue",
                )
            )
        ).one_or_none()
        if lifecycle_row:
            lifecycle, resolved_chapter_id = lifecycle_row
            lifecycle.resolved = True
            lifecycle.resolved_chapter_id = resolved_chapter_id

    # 处置记录绑定被处置的那个 issue_rev，created_by 是 ORM 的真实字段名
    db.add(
        GuardResolution(
            issue_id=issue_id,
            issue_rev=request.issue_rev,
            action=request.action,
            note=request.note,
            created_by=user.id,
        )
    )

    await db.commit()

    return {
        "status": "resolved",
        "action": request.action,
        "new_issue_rev": request.issue_rev + 1,
    }
