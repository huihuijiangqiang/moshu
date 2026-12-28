"""只读复核当前保存稿，既不发起生成，也不写入审稿记录。"""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import ProjectPermission, get_current_user, verify_project_permission
from db.models_core import Chapter, ChapterBody, User
from db.session import get_db
from services.chunking import html_to_paragraphs
from services.continuity_evidence import Passage
from services.continuity_handoff import SavedPassageMismatchError, build_continuity_handoff
from services.generation_coverage import assess_draft_coverage, build_prompt_coverage

router = APIRouter()


class _PublicFields(BaseModel):
    # Report internals, model configuration and unused handoff excerpts are not
    # part of the response. Apply the allowlist to nested source records too.
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class _SourceRef(_PublicFields):
    source: Literal["body", "codex", "outline"]
    chapter_id: str | None = None
    chapter_index: int | None = None
    body_rev: int | None = None
    source_anchor: str | None = None
    end_anchor: str | None = None
    entry_id: str | None = None
    quote: str | None = None


class _Check(_PublicFields):
    id: str
    check_type: Literal["requirement", "input"]
    source_type: Literal["outline", "continuity"]
    source_id: str | None = None
    label: str
    status: str
    severity: str
    message: str
    expected: list[str]
    evidence: list[str]
    source_refs: list[_SourceRef] | None = None
    outline_order: int | None = None
    semantic_type: str | None = None
    expected_truncated: bool | None = None
    match_level: Literal["supported", "partial", "not_found"] | None = None
    paragraph_numbers: list[int] | None = None


_Phase = Literal["pending", "running", "succeeded", "failed"]


class ManuscriptReview(_PublicFields):
    chapter_id: str
    body_rev: int
    checks: list[_Check]
    handoff_state: Literal["none", "ready", "pending", "failed"]
    extract_state: _Phase | None
    summary_state: _Phase | None
    scan_state: _Phase | None


def _outline_checks(outline: list[str], saved: Passage) -> list[dict]:
    if not outline:
        return []
    # Use the same wording and evidence thresholds as the candidate report,
    # evaluated against today's outline even when no generation record exists.
    prompt = build_prompt_coverage(
        {},
        task="chapter",
        included_content="\n".join(outline),
        outline_nodes=outline,
        outline_source_id=saved.chapter_id,
    )
    report = assess_draft_coverage(prompt, "\n".join(saved.lines))
    return [
        check
        for check in report["checks"]
        if check.get("sourceType") == "outline" and check.get("checkType") == "requirement"
    ]


@router.get(
    "/chapters/{chapter_id}/manuscript-review",
    response_model=ManuscriptReview,
    response_model_exclude_unset=True,
)
async def review_saved_manuscript(
    chapter_id: str,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """核对已保存正文、当前章纲与前情出处。只需本项目阅读权限。"""
    active = (Chapter.id == chapter_id, Chapter.deleted_at.is_(None))
    project_id = await db.scalar(select(Chapter.project_id).where(*active))
    if project_id is None:
        raise HTTPException(404, "章节不存在")
    await verify_project_permission(project_id, ProjectPermission.VIEW, user, db)

    # Read outline and body revision from a single snapshot, only after authorization.
    row = (
        await db.execute(
            select(Chapter.idx, Chapter.outline, ChapterBody.rev, ChapterBody.content_html)
            .outerjoin(ChapterBody)
            .where(*active, Chapter.project_id == project_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "章节不存在")
    lines = await asyncio.to_thread(html_to_paragraphs, row.content_html or "")
    if not lines:
        raise HTTPException(422, {"code": "EMPTY_MANUSCRIPT", "message": "请保存正文后再复核。"})
    saved = Passage(tuple(lines), "body", chapter_id, row.idx, row.rev)
    outline = [node for node in row.outline or [] if isinstance(node, str)]
    try:
        handoff = await build_continuity_handoff(
            db,
            project_id,
            chapter_id,
            outline,
            include_current=True,
            saved_body=saved,
        )
    except SavedPassageMismatchError as exc:
        # A simultaneous chapter reorder invalidates the previous-chapter boundary.
        raise HTTPException(409, "章节顺序已改变，请刷新后重试。") from exc
    outline_checks = await asyncio.to_thread(_outline_checks, outline, saved)
    state = handoff.items[0] if handoff.items else {}
    response.headers["Cache-Control"] = "private, no-store"
    return ManuscriptReview(
        chapter_id=chapter_id,
        body_rev=row.rev,
        checks=[*outline_checks, *handoff.checks],
        handoff_state=state.get("handoffState", "none"),
        extract_state=state.get("extractState"),
        summary_state=state.get("summaryState"),
        scan_state=state.get("scanState"),
    )
