"""Exercise the registered read-only route with real authorization and a local test DB."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event

from db.models_codex import CodexEntry
from db.models_core import ChapterBody
from db.models_org import Org, OrgMember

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
    assert response.json() == {
        "chapterId": "ch_a",
        "bodyRev": 4,
        "checks": [],
        "handoffState": "none",
        "extractState": None,
        "summaryState": None,
        "scanState": None,
    }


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
