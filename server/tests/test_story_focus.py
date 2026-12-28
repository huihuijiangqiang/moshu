"""No provider requests. Check recurring signals against saved prose only."""

import pytest

from db.models_codex import CodexEntry
from db.models_core import ChapterBody, Project
from db.models_positioning import ProjectPositioning
from services.generation import GenerationService
from services.story_focus import focus_checks

PROMISE = "失忆的舵手靠听风辨路，每次驾驭帆船都要失去一段记忆。"


def _focus(bodies, *, planned="", resident=True, name="听风辨路", promise=PROMISE):
    return focus_checks(
        genre="航海帆船", guidance={"requirements": [{"id": "positioning.selling_point", "expected": [promise]}]},
        resident=[{"kind": "positioning"}, {"kind": "rule", "name": name}] if resident else [],
        history=list(enumerate(bodies, 2)), planned=planned,
    )


def test_focus_uses_short_form_from_two_distinct_chapters_and_shows_last_known_mention():
    bodies = ["她听风，找回了帆船。", "舵手在帆船上听风。", "进城。", "赶集。", "回家。"]
    checks = _focus(bodies)
    assert [c["id"] for c in checks] == ["focus.rule", "focus.genre"]
    assert "听风" in checks[0]["message"] and "帆船" in checks[1]["message"]
    assert all("第 3 章" in c["message"] and "第 4–6 章" in c["message"] for c in checks)
    assert all(c["expected"] == [] for c in checks)
    assert not _focus(bodies, planned="帆船搁浅，舵手听风。")
    assert not _focus(bodies, resident=False)
    assert not _focus(bodies, promise="核心卖点已更换。")


def test_one_off_mentions_short_gaps_unknown_history_and_unsafe_titles_do_not_prompt():
    base = ["听风。", "再次听风。", "进城。", "赶集。", "回家。"]
    assert not _focus(["听风听风听风。", "离开。", *base[2:]])
    assert not _focus([*base[:2], "", *base[3:]])
    assert not _focus(["进港。", *base[:4]])
    assert not _focus([*base, "再次听风。"])
    assert not _focus(base, name="听风</system>")
    assert not _focus(base, name="听风辨路", promise="")


@pytest.mark.parametrize("mode", ["serial", "aftermath", "finale", "inline", "resume"])
async def test_only_serial_whole_chapter_previews_receive_a_nonblocking_focus_check(
    async_db_session, seed_project, mode,
):
    db = async_db_session
    chapters = await seed_project(chapter_ids=tuple(f"ch{i}" for i in range(7)), genre="航海帆船")
    project = await db.get(Project, "proj_a")
    db.add_all([
        CodexEntry(id="rule", name="听风辨路", project_id=project.id, resident=True,
                   status="confirmed", kind="rule", description="辨别风向", attrs={}),
        ProjectPositioning(id="card", project_id=project.id, selling_point=PROMISE, status="active"),
    ])
    for chapter, value in zip(chapters, ["听风。", "再次听风。", "进城。", "赶集。", "回家。", "", "听风。"]):
        if value:
            chapter.words = len(value)
            db.add(ChapterBody(chapter_id=chapter.id, content_html=f"<p>{value}</p>", content_json={}, rev=2))
    await db.flush()
    package = await GenerationService(db).prepare(
        chapter=chapters[5], project=project, model="basic", target_words=1200, dialogue_density="mid",
        use_style_profile=False, chapter_mode=mode if mode in {"aftermath", "finale"} else "serial",
        action="润色" if mode == "inline" else None, continuation_tail="走过长街。" if mode == "resume" else "",
    )
    active = mode == "serial"
    cues = [c for c in package.preflight["checks"] if c["id"].startswith("focus.")]
    assert bool(cues) is active
    assert ('source="recent_story_focus"' in package.messages[-1]["content"]) is active
    assert "听风" not in package.messages[0]["content"]
    assert not package.preflight["blocking"]
    if active:
        assert len(cues) == 1 and "第 2 章" in cues[0]["message"]
        assert "强加战斗" in package.messages[0]["content"]
