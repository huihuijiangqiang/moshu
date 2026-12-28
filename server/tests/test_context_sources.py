"""Generation must distinguish authored plans from evidence grounded in earlier prose."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from db.models_codex import CodexAlias, CodexEntry
from db.models_consistency_extended import DocumentSummary
from db.models_core import ChapterBody, Volume
from db.models_positioning import ProjectPositioning
from db.models_scene_cards import ChapterScene
from memory.assembler import ContextAssembler, ContextBudgetPolicy, ContextLayer
from memory.tokenizer import tokenizer


def _summary(owner: str, content: str, *, kind: str = "chapter", rev: int = 1, status: str = "active"):
    return DocumentSummary(
        owner_type=kind, owner_id=owner, source_rev=rev, summary_version="unit",
        model_id="unit", content=content, status=status,
    )


async def test_volume_boundary_uses_current_prose_summaries_without_replaying_author_plans(
    async_db_session, seed_project,
):
    db = async_db_session
    old, pivot, here, future = await seed_project(chapter_ids=("old", "pivot", "here", "future"))
    db.add_all([
        Volume(id="vol_1", project_id="proj_a", title="序幕", idx=1024, summary="原计划卷末才破案"),
        Volume(id="vol_2", project_id="proj_a", title="续幕", idx=2048),
    ])
    await db.flush()
    old.volume_id = pivot.volume_id = "vol_1"
    here.volume_id = future.volume_id = "vol_2"
    old.summary = "更早的章纲写她尚在家中"
    db.add_all([
        ChapterBody(chapter_id="old", rev=2, content_html="<p>启程。</p>", content_json={}),
        ChapterBody(chapter_id="pivot", rev=1, content_html="<p>破案。</p>", content_json={}),
        ChapterBody(chapter_id="future", rev=1, content_html="<p>凯旋。</p>", content_json={}),
        _summary("old", "改稿前留下的旧摘要"),
        _summary("pivot", "她从失物箱找回遗信。"),
        _summary("future", "不能泄露后续。"),
        _summary("vol_1", "旧卷摘要已经失效。", kind="volume", status="stale"),
    ])
    await db.flush()

    assembler = ContextAssembler(db, tokenizer)
    layer = (await assembler.build("proj_a", "here", [])).layer3_summary
    assert "失物箱" in layer.content
    assert all(word not in layer.content for word in ("卷末", "尚在家中", "旧摘要", "后续", "失效"))
    assert [(i["id"], i["bodyRev"]) for i in layer.items] == [("pivot", 1)]

    db.add(_summary("vol_1", "卷内实绩。", kind="volume", rev=2))
    await db.flush()
    volume = (await assembler.build("proj_a", "here", [])).layer3_summary
    assert "卷内实绩" in volume.content and "失物箱" not in volume.content
    assert [i["sourceRev"] for i in volume.items] == [2]

    # Moving a later chapter to an earlier volume must not make future events visible.
    future.volume_id = "vol_1"
    await db.flush()
    after_move = (await assembler.build("proj_a", "here", [])).layer3_summary
    assert "卷内实绩" not in after_move.content and "后续" not in after_move.content
    assert "失物箱" in after_move.content


async def test_author_time_decisions_respect_chapter_and_body_revision(
    async_db_session, seed_project, make_claim,
):
    db = async_db_session
    chapters = await seed_project(chapter_ids=("old", "removed", "here", "later"))
    chapters[1].deleted_at = datetime.now(UTC)
    for c in chapters:
        db.add(ChapterBody(chapter_id=c.id, content_html="<p>晨会。</p>", content_json={}, rev=2))
    for chapter, rev, name in [
        ("old", 2, "启程"), ("old", 1, "旧事件"), ("removed", 2, "已删除"),
        ("here", 2, "本章旧稿"), ("later", 2, "未来事件"),
    ]:
        db.add(make_claim(
            project_id="proj_a", chapter_id=chapter, body_rev=rev, fingerprint=name, subject_text=name,
            temporal_anchor_text="过几日后", temporal_relation="after", temporal_relation_ref="晨会",
            temporal_resolution={"author_override": {"offset_seconds": 4 * 86400}, "author_override_version": 1},
            order_basis="relative_to_anchor",
        ))
    await db.flush()
    result = await ContextAssembler(db, tokenizer).build("proj_a", "here", [])
    assert "启程" in result.layer1_resident.content
    assert [item["name"] for item in result.layer1_resident.items] == ["启程"]


async def test_local_chapter_sources_outrank_book_wide_synopsis_and_keep_author_hint_private(
    async_db_session, seed_project,
):
    db = async_db_session
    await seed_project(chapter_ids=("current",))
    db.add_all([
        ProjectPositioning(
            id="pitch", project_id="proj_a", platform="general", selling_point="沉船之谜",
            synopsis="序章商人现身", tags=[], revision=1, status="active",
        ),
        ChapterScene(
            id="scene", chapter_id="current", order=1, goal="寻找城楼哨兵",
            status="ready", rev=1, outline_rev=0,
        ),
    ])
    for key, name in (("opening", "序章商人"), ("watch", "城楼哨兵"), ("captain", "郑先"), ("late", "戴掌柜")):
        db.add(CodexEntry(
            id=key, project_id="proj_a", kind="character", name=name, description="有名字的角色",
            attrs={}, resident=False, status="confirmed", ref_chapters=[], conflicts=[],
        ))
    await db.flush()
    db.add(CodexAlias(entry_id="captain", alias="小郑"))
    await db.flush()

    assembler = ContextAssembler(db, tokenizer)
    recorded = AsyncMock(return_value=[])
    assembler._retrieve_structured_evidence = recorded  # type: ignore[method-assign]
    result = await assembler.build(
        "proj_a", "current", ["翻看船册"], retrieval_hint="私下查小郑" + " " * 1200 + "戴掌柜"
    )
    assert "序章商人" in result.layer1_resident.content
    assert [i["id"] for i in result.layer2_retrieved.items] == ["watch", "captain"]
    assert recorded.await_args.args[2] == ["翻看船册", "寻找城楼哨兵"]
    assert recorded.await_args.kwargs["local_hint"] == "私下查小郑"
    assert "私下查" not in repr(result)


async def test_handoff_shares_the_context_budget_and_counts_once(async_db_session, seed_project):
    db = async_db_session
    await seed_project(chapter_ids=("past", "here"))
    db.add(ChapterBody(
        chapter_id="past", rev=1, content_json={}, content_html="<p>" + "她循声望去。" * 1000 + "</p>",
    ))
    await db.flush()
    policy = ContextBudgetPolicy.create(
        model_window_tokens=4000, reserved_output_tokens=1700, safety_margin_tokens=1000,
    )
    assembler = ContextAssembler(db, tokenizer)
    context = await assembler.build("proj_a", "here", [], policy=policy, handoff_tokens=700)
    layers = (
        context.layer1_resident, context.layer2_retrieved, context.layer3_summary, context.layer4_adjacent,
    )
    assert 0 < context.layer4_adjacent.tokens <= 600
    assert 700 + sum(layer.tokens for layer in layers) == context.total_tokens <= context.target_tokens == 1300
    with pytest.raises(ValueError, match="handoff_tokens"):
        await assembler.build("proj_a", "here", [], policy=policy, handoff_tokens=1301)


def test_trimming_uses_record_boundaries_when_a_description_contains_its_own_heading():
    assembler = ContextAssembler(None, SimpleNamespace(count=len))
    layer = assembler._item_layer(
        "retrieved", ["## 条目甲\n" + "甲" * 500 + "\n## 文中的标题\n甲尾", "## 条目乙\n乙的属性"],
        [{"id": "a"}, {"id": "b"}],
    )
    selected = assembler._trim_layer(layer, 55)
    assert selected.items == [{"id": "b"}]
    assert "条目乙" in selected.content and "甲" not in selected.content
    assert "文中的标题" not in selected.content
    empty = assembler._trim_layer(layer, 8)
    assert not empty.items and not empty.content and empty.tokens == 0


def test_short_summary_and_partial_adjacent_chapter_keep_only_visible_source_metadata():
    assembler = ContextAssembler(None, SimpleNamespace(count=len))
    summary = assembler._item_layer(
        "summary", ["## 无法裁剪\n" + "长" * 600, "## 远距片段\n" + "原文片段。" * 100],
        [{"id": "old"}, {"id": "chunk:new", "contentHash": "whole", "bodyRev": 9}],
    )
    selected = assembler._trim_layer(summary, 47)
    assert selected.content.startswith("## 远距片段\n原文片段。")
    assert selected.items == [{"id": "chunk:new", "contentHash": "whole", "bodyRev": 9, "partial": True}]
    assert "partial" not in summary.items[1]
    # Older callers can still supply plain heading blocks when one-to-one.
    content = "## 旧\n" + "忘记。" * 200 + "\n## 中\n" + "保留。" * 80 + "\n## 近\n章末。"
    adjacent = ContextLayer("adjacent", content, len(content), [{"id": "a"}, {"id": "b"}, {"id": "c"}])
    tail = assembler._trim_layer(adjacent, 60, keep_tail=True)
    assert tail.items == [{"id": "b", "partial": True}, {"id": "c"}]
    assert tail.content.endswith("章末。") and "保留。" in tail.content and "忘记。" not in tail.content


async def test_omitted_scene_and_local_search_counts_reflect_only_the_packed_prompt(
    async_db_session, seed_project,
):
    db = async_db_session
    await seed_project(chapter_ids=("past", "here"))
    db.add_all([
        ChapterScene(
            id="large", chapter_id="here", order=1, goal="待核对" * 200 + "\n## 假标题\n旧要点",
            status="ready", rev=1, outline_rev=0,
        ),
        ChapterScene(
            id="small", chapter_id="here", order=2, goal="抵达南城", status="ready", rev=1, outline_rev=0,
        ),
    ])
    await db.flush()
    assembler = ContextAssembler(db, SimpleNamespace(count=len))

    async def lookup(*args, query_vectors, **kwargs):
        query_vectors.incomplete = True
        return [
            {"chunk_id": "a", "chapter_id": "past", "source": "local_phrase", "content_text": "长" * 1600},
            {"chunk_id": "b", "chapter_id": "past", "source": "local_phrase", "content_text": "找到旧册。"},
        ]

    assembler._retrieve_structured_evidence = lookup
    # The chapter plan fits the preliminary guidance allowance but the final
    # resident layer has to share a small window with the reserved handoff.
    result = await assembler.build(
        "proj_a", "here", [], policy=ContextBudgetPolicy(max_context_tokens=1024), handoff_tokens=650,
    )
    assert [r["id"] for r in result.layer1_resident.items] == ["small"]
    assert "抵达南城" in result.layer1_resident.content and "旧要点" not in result.layer1_resident.content
    assert [r["id"] for r in result.layer3_summary.items] == ["chunk:b"]
    notices = {row["id"]: row["message"] for row in result.guidance["inputChecks"]}
    assert result.guidance["storyGuidanceTrimmed"] and "1 项" in notices["story_guidance.trimmed"]
    assert "1 段" in notices["retrieval.incomplete"]
