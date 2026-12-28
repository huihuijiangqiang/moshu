"""Exercise the registered read-only route with real authorization and a local test DB."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event, select

from db.models_codex import CodexEntry
from db.models_consistency import ChapterOutlineState, OutboxEvent
from db.models_core import ChapterBody
from db.models_org import ChapterAssignment, Org, OrgMember
from db.models_usage import UsageLog

pytestmark = pytest.mark.asyncio


def _path(chapter="ch_a"):
    return f"/generate/chapters/{chapter}/manuscript-review"


def _body(chapter, html, rev=4):
    return ChapterBody(chapter_id=chapter, rev=rev, content_html=html, content_json={})


async def test_review_uses_current_outline_saved_paragraphs_and_revision_scoped_evidence(
    async_db_session,
    async_db_engine,
    app_client,
    seed_project,
    auth_headers,
    make_run,
):
    db = async_db_session
    _, chapter = await seed_project(chapter_ids=("prior", "ch_a"))
    chapter.outline = ["船夫把木箱送到渡口。", "猎户烧掉密信。", "船夫把木箱送到渡口。"]
    body = _body("ch_a", "<p>灯还亮着。</p><p>船夫把木箱送到渡口。</p><p>秦朗今年十八岁。</p>", rev=9)
    db.add_all(
        [
            body,
            _body("prior", "<p>秦朗今年二十六岁。</p><p>请勿展示这段无关的结尾。</p>"),
            CodexEntry(id="c", project_id="proj_a", name="秦朗", kind="character", description="秘密设定"),
            make_run(
                project_id="proj_a",
                chapter_id="prior",
                body_rev=4,
                status="completed",
                extract_state="succeeded",
                summary_state="succeeded",
                scan_state="succeeded",
            ),
        ]
    )
    headers = auth_headers("user_a")
    await db.flush()
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(async_db_engine.sync_engine, "before_cursor_execute", capture)
    try:
        response = await app_client.get(_path(), headers=headers)
    finally:
        event.remove(async_db_engine.sync_engine, "before_cursor_execute", capture)
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    assert statements and all(sql.lstrip().startswith("SELECT") for sql in statements)
    result = response.json()
    assert set(result) == {
        "chapterId",
        "bodyRev",
        "outlineRevision",
        "decisions",
        "checks",
        "handoffState",
        "extractState",
        "summaryState",
        "scanState",
    }
    assert result["chapterId"] == "ch_a" and result["bodyRev"] == 9
    assert result["handoffState"] == "ready" and result["scanState"] == "succeeded"
    assert not any(secret in response.text for secret in ("请勿展示", "秘密设定", "continuityReference"))
    first, second, repeat, conflict = result["checks"]
    assert first["matchLevel"] == repeat["matchLevel"] == "supported"
    assert first["id"] != repeat["id"] and first["paragraphNumbers"] == [2]
    assert second["matchLevel"] == "not_found" and second["status"] == "author_review"
    assert [item["outlineOrder"] for item in (first, second, repeat)] == [1, 2, 3]
    assert conflict["sourceType"] == "continuity"
    old, current = conflict["sourceRefs"]
    assert (old["chapterId"], old["sourceAnchor"], old["bodyRev"]) == ("prior", "P0", 4)
    assert (current["chapterId"], current["sourceAnchor"], current["bodyRev"]) == ("ch_a", "P2", 9)

    # Editing the outline alone changes this review, without regenerating anything.
    chapter.outline = ["灯还亮着。"]
    await db.flush()
    revised = (await app_client.get(_path(), headers=headers)).json()
    assert revised["bodyRev"] == 9
    assert [row["expected"] for row in revised["checks"] if row["sourceType"] == "outline"] == [["灯还亮着。"]]
    body.rev, body.content_html = 10, "<p>灯还亮着。</p><p>秦朗今年二十六岁。</p>"
    await db.flush()
    fixed = (await app_client.get(_path(), headers=headers)).json()
    assert fixed["bodyRev"] == 10 and len(fixed["checks"]) == 1


async def test_review_denies_outsiders_and_deleted_chapters_before_reading_content(
    async_db_session,
    app_client,
    seed_project,
    auth_headers,
):
    db = async_db_session
    (chapter,) = await seed_project()
    await seed_project(project_id="other", user_id="outsider", chapter_ids=("other_ch",))
    db.add(_body("ch_a", "<p>另一位作者的私密正文。</p>"))
    await db.flush()
    assert (await app_client.get(_path())).status_code == 401
    outsider = await app_client.get(_path(), headers=auth_headers("outsider"))
    assert outsider.status_code == 403 and "私密正文" not in outsider.text
    owner = auth_headers("user_a")
    assert (await app_client.get(_path("unknown"), headers=owner)).status_code == 404
    chapter.deleted_at = datetime.now(UTC)
    await db.flush()
    hidden = await app_client.get(_path(), headers=owner)
    assert hidden.status_code == 404 and "私密正文" not in hidden.text


async def test_empty_or_unsaved_body_never_uses_drafts_or_requests_generation(
    async_db_session,
    app_client,
    seed_project,
    auth_headers,
):
    await seed_project(chapter_ids=("missing", "blank"))
    async_db_session.add(_body("blank", "<p> &nbsp; </p><p><br></p>"))
    await async_db_session.flush()
    headers = auth_headers("user_a")
    for chapter_id in ("missing", "blank"):
        response = await app_client.get(_path(chapter_id), headers=headers)
        assert response.status_code == 422 and response.json()["detail"]["code"] == "EMPTY_MANUSCRIPT"
    assert (await app_client.post(_path("blank"), headers=headers)).status_code == 405


async def test_authorized_read_only_member_can_review_first_chapter(
    async_db_session,
    app_client,
    seed_project,
    auth_headers,
    make_user,
):
    db = async_db_session
    db.add_all([Org(id="team", name="编辑部"), make_user("reader")])
    await db.flush()
    await seed_project(org_id="team")
    db.add_all(
        [
            OrgMember(org_id="team", user_id="reader", role="viewer"),
            _body("ch_a", "<p>一场雨。</p>"),
        ]
    )
    await db.flush()
    response = await app_client.get(_path(), headers=auth_headers("reader"))
    assert response.status_code == 200
    report = response.json()
    assert not report["decisions"]["editable"]
    assert report == {
        "chapterId": "ch_a",
        "bodyRev": 4,
        "outlineRevision": 0,
        "decisions": {"version": 0, "editable": False, "items": {}, "basis": report["decisions"]["basis"]},
        "checks": [],
        "handoffState": "none",
        "extractState": None,
        "summaryState": None,
        "scanState": None,
    }


async def test_manual_marks_are_independent_of_lexical_matches_and_do_not_update_the_story(
    async_db_session, app_client, seed_project, auth_headers,
):
    db = async_db_session
    chapter, = await seed_project()
    chapter.outline = ["船夫回家。", "船夫回家。", "遇见驿卒。"]
    body = _body(chapter.id, "<p>船夫回家。</p>")
    db.add(body)
    await db.commit()
    headers = auth_headers("user_a")
    first = (await app_client.get(_path(), headers=headers)).json()
    marks = first["decisions"]
    assert marks["editable"] and not marks["items"] and marks["version"] == 0
    for step, (order, choice) in enumerate([(1, "missing"), (2, "replanned"), (3, "fulfilled"), (1, "pending")]):
        result = await app_client.patch(_path() + "/outline", headers=headers, json={
            "order": order, "decision": choice, "basis": marks["basis"], "baseVersion": step,
        })
        assert result.status_code == 200 and result.headers["cache-control"] == "private, no-store"
        assert result.json()["version"] == step + 1
    latest = (await app_client.get(_path(), headers=headers)).json()
    assert latest["checks"] == first["checks"]
    assert latest["decisions"]["items"] == {"2": "replanned", "3": "fulfilled"}
    assert body.rev == 4 and body.content_html == "<p>船夫回家。</p>"
    assert chapter.outline == ["船夫回家。", "船夫回家。", "遇见驿卒。"]
    assert await db.scalar(select(OutboxEvent)) is None and await db.scalar(select(UsageLog)) is None
    for invalid in [dict(order=4), dict(order=True), dict(decision="invented"), dict(instruction="extra")]:
        request = {"order": 1, "decision": "missing", "basis": marks["basis"], "baseVersion": 4, **invalid}
        assert (await app_client.patch(_path() + "/outline", headers=headers, json=request)).status_code == 422


@pytest.mark.parametrize("change", ["body", "outline", "order", "another_window"])
async def test_outline_mark_refuses_an_outdated_review(
    change, async_db_session, app_client, seed_project, auth_headers,
):
    db = async_db_session
    chapter, = await seed_project()
    chapter.outline = ["送回木箱。", "烧毁密信。"]
    body = _body("ch_a", "<p>他没找到木箱。</p>")
    state = ChapterOutlineState(chapter_id="ch_a", revision=2)
    db.add_all([body, state])
    await db.commit()
    headers = auth_headers("user_a")
    mark = (await app_client.get(_path(), headers=headers)).json()["decisions"]
    request = {"order": 1, "decision": "missing", "basis": mark["basis"], "baseVersion": 0}
    path = _path() + "/outline"
    assert (await app_client.patch(path, headers=headers, json=request)).status_code == 200
    if change == "body":
        body.rev += 1
    elif change == "outline":
        state.revision += 1
    elif change == "order":
        chapter.outline = list(reversed(chapter.outline))
    await db.commit()
    if change != "another_window":
        request["baseVersion"] = 1
    conflict = await app_client.patch(path, headers=headers, json={**request, "decision": "fulfilled"})
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "MANUSCRIPT_REVIEW_STALE"
    fresh = (await app_client.get(_path(), headers=headers)).json()["decisions"]
    assert fresh["items"] == ({"1": "missing"} if change == "another_window" else {})
    request.update(baseVersion=fresh["version"], basis=fresh["basis"], order=2)
    result = await app_client.patch(path, headers=headers, json=request)
    assert result.status_code == 200 and result.json()["items"]["2"] == "missing"
    assert ("1" in result.json()["items"]) == (change == "another_window")


@pytest.mark.parametrize("role", ["viewer", "editor", "writer", "outsider"])
async def test_outline_marks_enforce_membership_and_assignment(
    role, async_db_session, app_client, seed_project, make_user, auth_headers,
):
    db = async_db_session
    db.add_all([Org(id="team", name="编辑部"), make_user("reader")])
    await db.flush()
    chapter, = await seed_project(org_id="team")
    chapter.outline = ["船夫回家。"]
    if role != "outsider":
        db.add(OrgMember(org_id="team", user_id="reader", role=role))
    db.add_all([_body("ch_a", "<p>他离开了。</p>"),
                ChapterAssignment(chapter_id="ch_a", assigned_to="user_a", assigned_by="user_a")])
    await db.commit()
    basis = (await app_client.get(_path(), headers=auth_headers("user_a"))).json()["decisions"]["basis"]
    headers = auth_headers("reader")
    if role != "outsider":
        data = (await app_client.get(_path(), headers=headers)).json()
        assert data["decisions"]["editable"] == (role == "editor")
    result = await app_client.patch(_path() + "/outline", headers=headers, json={
        "basis": basis, "order": 1, "decision": "replanned", "baseVersion": 0,
    })
    assert result.status_code == (200 if role == "editor" else 403)


async def test_failed_background_phase_exposes_only_display_evidence(
    async_db_session,
    app_client,
    seed_project,
    auth_headers,
    make_run,
):
    db = async_db_session
    await seed_project(chapter_ids=("prior", "ch_a"))
    db.add_all(
        [
            _body("prior", "<p>他走到了码头。</p>"),
            _body("ch_a", "<p>雾气笼罩船头。</p>"),
            make_run(
                project_id="proj_a",
                chapter_id="prior",
                body_rev=4,
                status="failed",
                extract_state="failed",
                error_detail="不公开的错误内容",
            ),
        ]
    )
    await db.flush()
    response = await app_client.get(_path(), headers=auth_headers("user_a"))
    assert response.status_code == 200 and "不公开的错误内容" not in response.text
    report = response.json()
    assert report["handoffState"] == "failed" and report["extractState"] == "failed"
    (check,) = report["checks"]
    assert check["id"] == "continuity.previous_failed"
    (ref,) = check["sourceRefs"]
    assert set(ref) == {"source", "sourceAnchor", "chapterId", "chapterIndex", "bodyRev", "quote"}
