"""Shared project roles and chapter assignments for HTTP requests and workers."""

from enum import StrEnum

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_core import Chapter, Project, User
from db.models_org import ChapterAssignment, OrgMember


class ProjectPermission(StrEnum):
    VIEW = "view"
    EDIT_BODY = "edit_body"
    MANAGE_OUTLINE = "manage_outline"
    MANAGE_CODEX = "manage_codex"
    MANAGE_TIMELINE = "manage_timeline"
    RUN_GUARD = "run_guard"
    RESOLVE_GUARD = "resolve_guard"
    GENERATE = "generate"
    EXPORT = "export"
    MANAGE_PROJECT = "manage_project"
    MANAGE_MEMBERS = "manage_members"
    REVIEW_CHAPTER = "review_chapter"


_ORG_ROLE_PERMISSIONS: dict[str, frozenset[ProjectPermission]] = {
    "owner": frozenset(ProjectPermission),
    "lead": frozenset({
        ProjectPermission.VIEW,
        ProjectPermission.EDIT_BODY,
        ProjectPermission.MANAGE_OUTLINE,
        ProjectPermission.MANAGE_CODEX,
        ProjectPermission.MANAGE_TIMELINE,
        ProjectPermission.RUN_GUARD,
        ProjectPermission.RESOLVE_GUARD,
        ProjectPermission.GENERATE,
        ProjectPermission.EXPORT,
        ProjectPermission.REVIEW_CHAPTER,
    }),
    "writer": frozenset({
        ProjectPermission.VIEW,
        ProjectPermission.EDIT_BODY,
        ProjectPermission.MANAGE_OUTLINE,
        ProjectPermission.MANAGE_TIMELINE,
        ProjectPermission.GENERATE,
    }),
    "editor": frozenset({
        ProjectPermission.VIEW,
        ProjectPermission.EDIT_BODY,
        ProjectPermission.MANAGE_CODEX,
        ProjectPermission.MANAGE_TIMELINE,
        ProjectPermission.RESOLVE_GUARD,
        ProjectPermission.EXPORT,
        ProjectPermission.REVIEW_CHAPTER,
    }),
    "viewer": frozenset({ProjectPermission.VIEW}),
}


def permissions_for_org_role(role: str | None) -> frozenset[ProjectPermission]:
    return _ORG_ROLE_PERMISSIONS.get(role or "", frozenset())


def current_assignee_id(chapter_id):
    """同一授权口径供单章校验和目录、任务列表批量查询使用。"""
    return (
        select(ChapterAssignment.assigned_to)
        .where(
            ChapterAssignment.chapter_id == chapter_id,
            ChapterAssignment.status.in_(("assigned", "claimed")),
        )
        .order_by(ChapterAssignment.id.desc())
        .limit(1)
        .correlate_except(ChapterAssignment)
        .scalar_subquery()
    )


async def job_permitted(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    permission: ProjectPermission,
    chapter_id: str | None = None,
) -> bool:
    """Read current scalar values in one statement, never a cached ORM role.

    A queued request is not an enduring grant of permission. Run this check
    immediately before a worker sends any material to a provider.
    """
    query = (
        select(Project.owner_id, OrgMember.role)
        .select_from(Project)
        .join(User, User.id == user_id)
        .outerjoin(OrgMember, and_(OrgMember.org_id == Project.org_id, OrgMember.user_id == user_id))
        .where(Project.id == project_id, User.is_active.is_(True))
    )
    if chapter_id is not None:
        query = (
            query.join(Chapter, Chapter.project_id == Project.id)
            .where(Chapter.id == chapter_id, Chapter.deleted_at.is_(None))
            .add_columns(current_assignee_id(Chapter.id).label("assignee"))
        )
    row = (await db.execute(query)).one_or_none()
    if row is None:
        return False
    if row.owner_id == user_id:
        return True
    if permission not in permissions_for_org_role(row.role):
        return False
    return chapter_id is None or row.role != "writer" or row.assignee in (None, user_id)
