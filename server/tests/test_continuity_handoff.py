"""Project- and revision-scoped local checks. No model or worker is required."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event

from db.models_codex import CodexAlias, CodexEntry
from db.models_core import ChapterBody, ChapterVersion
from services.continuity_evidence import Passage
from services.continuity_handoff import SavedPassageMismatchError, build_continuity_handoff, continuity_checks

pytestmark = pytest.mark.asyncio


def _body(chapter_id, *lines, rev=3):
    return ChapterBody(
        chapter_id=chapter_id,
        rev=rev,
        content_json={},
        content_html="".join(f"<p>{line}</p>" for line in lines),
    )


def _card(id_, name, *, project="proj_a", status="confirmed", **attrs):
    return CodexEntry(
        id=id_,
        project_id=project,
        kind="character",
        name=name,
        status=status,
        description="人物长描述不该被带入。",
        attrs=attrs,
    )


async def test_only_prior_current_revisions_can_supply_evidence(async_db_session, seed_project, async_db_engine):
    db = async_db_session
    chapters = await seed_project(chapter_ids=("first", "removed", "current", "next"))
    await seed_project(project_id="foreign", user_id="other", chapter_ids=("remote",))
    chapters[1].deleted_at = datetime.now(UTC)
    db.add_all(
        [
            _card("c", "林江"),
            _card("c2", "李蛮", status="pending", age=50),
            _card("c3", "李蛮", project="foreign", age=60),
            _body("first", "林江今年二十八岁。", "林江递给船夫一块银子。", "风声很大。" * 500 + "船靠了岸。"),
            _body("removed", "消失的证据。林江今年三十五岁。"),
            _body("remote", "外部证据。林江今年三十六岁。"),
            _body("current", "眼前的证据。林江今年十九岁。", "李蛮十八岁。", rev=8),
            _body("next", "将来的证据。林江今年三十七岁。"),
            ChapterVersion(
                chapter_id="first",
                rev=2,
                content_html="<p>过期的证据。林江今年三十八岁。</p>",
                content_json={},
                trigger="autosave",
            ),
        ]
    )
    await db.flush()
    statements = []

    def save_statement(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(async_db_engine.sync_engine, "before_cursor_execute", save_statement)
    try:
        result = await build_continuity_handoff(db, "proj_a", "current", include_current=True)
        assert result == await build_continuity_handoff(db, "proj_a", "current", include_current=True)
    finally:
        event.remove(async_db_engine.sync_engine, "before_cursor_execute", save_statement)
    assert statements and all(sql.lstrip().startswith("SELECT") for sql in statements)
    assert len(result.content) <= 1600
    assert "船靠了岸" in result.content and "递给船夫" in result.content
    assert result.items[0]["sourceAnchor"] == "P2" and result.items[0]["handoffState"] == "pending"
    assert all(item["chapterId"] == "first" and item["bodyRev"] == 3 for item in result.items)
    assert "证据" not in result.content + str(result.reference)
    assert "长描述" not in str(result)
    assert len(result.checks) == 1 and result.checks[0]["id"].startswith("continuity.age.body.")
    old, new = result.checks[0]["sourceRefs"]
    assert (old["chapterId"], old["bodyRev"]) == ("first", 3)
    assert (new["chapterId"], new["bodyRev"]) == ("current", 8)
    assert not (await build_continuity_handoff(db, "foreign", "current")).items
    assert not (await build_continuity_handoff(db, "proj_a", "removed")).reference


async def test_first_chapter_card_and_alias_without_an_earlier_chapter(async_db_session, seed_project):
    db = async_db_session
    await seed_project()
    db.add_all([_card("a", "田泽"), _card("b", "林江", age=30)])
    await db.flush()
    # Extra aliases on the first card must not suppress the alias on the second.
    db.add_all([CodexAlias(entry_id="a", alias="昵称" + str(i)) for i in range(390)])
    db.add(CodexAlias(entry_id="b", alias="江儿"))
    await db.flush()
    result = await build_continuity_handoff(db, "proj_a", "ch_a", ["江儿十八岁。"])
    assert not result.items and not result.content
    assert len(result.checks) == 1
    old, new = result.checks[0]["sourceRefs"]
    assert old["entryId"] == "b" and new["source"] == "outline"
    assert not continuity_checks(result.reference, "江儿三十岁。")
    assert continuity_checks(result.reference, "江儿十八岁。")


@pytest.mark.parametrize(
    "status,phase,state",
    [
        ("completed", "succeeded", "ready"),
        ("failed", "failed", "failed"),
        ("extracting", "running", "pending"),
    ],
)
async def test_handoff_reports_the_prior_revision_phase_only(
    async_db_session,
    seed_project,
    make_run,
    status,
    phase,
    state,
):
    db = async_db_session
    await seed_project(chapter_ids=("prev", "current"))
    db.add(_body("prev", "周明交给他一封信。", "窗外开始下雪。"))
    db.add(make_run(project_id="proj_a", chapter_id="prev", body_rev=2, status="failed", scan_state="failed"))
    db.add(
        make_run(
            project_id="proj_a",
            chapter_id="prev",
            body_rev=3,
            status=status,
            extract_state=phase,
            summary_state=phase,
            scan_state=phase,
            error_detail="私有工作线程错误",
        )
    )
    await db.flush()
    handoff = await build_continuity_handoff(db, "proj_a", "current")
    assert handoff.items[0]["handoffState"] == state
    assert all(handoff.items[0][key] == phase for key in ("extractState", "summaryState", "scanState"))
    assert bool(handoff.checks) == (status == "failed")
    assert "私有工作线程错误" not in str(handoff)
    if status == "failed":
        assert handoff.checks[0]["id"] == "continuity.previous_failed"
    assert "窗外开始下雪" in handoff.content


async def test_only_accepted_current_revision_links_recover_distant_sources(
    async_db_session,
    seed_project,
    make_claim,
):
    db = async_db_session
    chapters = await seed_project(chapter_ids=tuple(f"c{i}" for i in range(40)))
    db.add(_card("hero", "黎青"))
    db.add_all([_body(c.id, "黎青二十七岁。" if c.id == "c7" else "日照船头。") for c in chapters[:-1]])
    # No matching name in the outline. The *saved* body is the only lead to this older page.
    db.add(_body("c39", "黎青今年十八岁。"))
    await db.flush()
    claim = make_claim(
        project_id="proj_a",
        chapter_id="c7",
        subject_entry_id="hero",
        body_rev=2,
        object_value="无关的模型转述",
        predicate="age",
    )
    db.add(claim)
    await db.flush()

    async def review():
        return await build_continuity_handoff(db, "proj_a", "c39", include_current=True)

    assert not (await review()).checks
    claim.body_rev, claim.status = 3, "candidate"
    await db.flush()
    assert not (await review()).checks
    claim.status = "accepted"
    await db.flush()
    result = await review()
    assert len(result.checks) == 1 and result.checks[0]["sourceRefs"][0]["chapterId"] == "c7"
    assert "无关的模型转述" not in str(result)


async def test_input_conflicts_remain_separate_from_accepted_candidate_checks(async_db_session, seed_project):
    db = async_db_session
    await seed_project(chapter_ids=("first", "last", "current"))
    db.add_all(
        [
            _card("p", "林江"),
            _body("first", "林江今年二十八岁。"),
            _body("last", "林江今年十九岁。", "刀锋刺入林江肩头。"),
            _body("current", "当前原稿不能成为之前的证据。"),
        ]
    )
    await db.flush()
    result = await build_continuity_handoff(
        db,
        "proj_a",
        "current",
        ["林江才十二岁。"],
        instruction="内部批注，林江颈伤未愈。",
    )
    assert [c["sourceRefs"][-1]["source"] for c in result.checks] == ["body", "instruction", "outline"]
    assert "内部批注" not in str(result) and "颈" not in str(result) and "当前原稿" not in str(result)
    rejected = "林江十二岁。"
    accepted = "林江今年二十八岁。"
    assert continuity_checks(result.reference, rejected + "\n" + accepted)
    assert not continuity_checks(result.reference, accepted)
    with pytest.raises(SavedPassageMismatchError):
        await build_continuity_handoff(
            db,
            "proj_a",
            "current",
            include_current=True,
            saved_body=Passage(("不匹配。",), "body", "last", 2048, 3),
        )
    with pytest.raises(SavedPassageMismatchError):
        await build_continuity_handoff(
            db,
            "proj_a",
            "deleted",
            include_current=True,
            saved_body=Passage(("已删除。",), "body", "deleted", 2048, 3),
        )
