from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from db.models_core import Chapter, Project, User
from db.models_org import ChapterAssignment, Org, OrgMember
from services.project_permissions import ProjectPermission, job_permitted


@pytest.mark.parametrize("role,allowed", [
    ("writer", {"generate", "manage_outline"}),
    ("editor", {"manage_codex"}),
    ("viewer", set()),
    ("owner", {"manage_outline", "manage_codex", "generate"}),
    ("lead", {"manage_outline", "manage_codex", "generate"}),
])
async def test_worker_uses_same_current_permissions_as_web(
    async_db_session, seed_project, make_user, role, allowed,
):
    db = async_db_session
    await seed_project(user_id="owner", project_id="book", chapter_ids=("chapter",))
    db.add_all([Org(id="org", name="审读团队"), make_user("member")])
    await db.flush()
    book = await db.get(Project, "book")
    book.org_id = "org"
    member = OrgMember(org_id="org", user_id="member", role=role)
    db.add(member)
    await db.commit()
    for permission in (ProjectPermission.GENERATE, ProjectPermission.MANAGE_CODEX, ProjectPermission.MANAGE_OUTLINE):
        actual = await job_permitted(db, user_id="member", project_id="book", permission=permission)
        assert actual == (permission.value in allowed)
    await db.execute(update(OrgMember).where(OrgMember.id == member.id).values(role="viewer")
                     .execution_options(synchronize_session=False))
    assert not await job_permitted(db, user_id="member", project_id="book", permission=ProjectPermission.GENERATE)


async def test_reassigned_writer_and_disabled_owner_are_stopped(async_db_session, seed_project, make_user):
    db = async_db_session
    await seed_project(user_id="owner", project_id="book", chapter_ids=("chapter",))
    db.add_all([Org(id="org", name="审读团队"), make_user("writer"), make_user("other")])
    await db.flush()
    book = await db.get(Project, "book")
    book.org_id = "org"
    db.add(OrgMember(org_id="org", user_id="writer", role="writer"))
    await db.flush()

    async def allowed(user, chapter="chapter"):
        return await job_permitted(db, user_id=user, project_id="book",
                                   permission=ProjectPermission.GENERATE, chapter_id=chapter)

    assert await allowed("writer")
    assert not await allowed("writer", "unknown")
    db.add(ChapterAssignment(chapter_id="chapter", assigned_to="other", assigned_by="owner", status="claimed"))
    await db.flush()
    assert not await allowed("writer")
    assert await allowed("owner")
    await db.execute(update(User).where(User.id == "owner").values(is_active=False))
    assert not await allowed("owner")
    await db.execute(update(User).where(User.id == "owner").values(is_active=True))
    await db.execute(update(Chapter).values(deleted_at=datetime.now(UTC)))
    assert not await allowed("owner")
