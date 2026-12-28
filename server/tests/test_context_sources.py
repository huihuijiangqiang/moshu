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
from services.retrieval import ConsistencyRetrieval


def _summary(owner: str, content: str, *, kind: str = "chapter", rev: int = 1, status: str = "active"):
    return DocumentSummary(
        owner_type=kind, owner_id=owner, source_rev=rev, summary_version="unit",
        model_id="unit", content=content, status=status,
    )


async def test_refresh_of_an_older_summary_format_beats_later_ids_for_the_current_body(
    async_db_session, seed_project,
):
    db = async_db_session
    await seed_project(chapter_ids=("old", "here"))
    refreshed = _summary("old", "她决定去看海。", rev=3)
    refreshed.updated_at = datetime(2026, 1, 12, tzinfo=UTC)
    older = _summary("old", "她还没有想好。", rev=3)
    older.updated_at = datetime(2026, 1, 10, tzinfo=UTC)
    older.summary_version = "another"
    db.add_all([
        ChapterBody(chapter_id="old", rev=3, content_html="<p>去看海。</p>", content_json={}),
        refreshed, older, _summary("old", "另一版正文。", rev=4),
    ])
    await db.flush()
    assert refreshed.id < older.id
    layer = (await ContextAssembler(db, tokenizer).build("proj_a", "here", [])).layer3_summary
    assert "去看海" in layer.content and "没有想好" not in layer.content and "另一版" not in layer.content
    adjacent = await ConsistencyRetrieval(embedding_provider=None).retrieve_adjacent_summaries_l4(db, "here")
    assert [row["summary"] for row in adjacent] == [refreshed.content]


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


async def test_smart_recent_prose_balances_old_clues_but_preserves_unsummarized_chapters_and_deep_mode(
    async_db_session, seed_project,
):
    db = async_db_session
    prior = [f"chapter_{n}" for n in range(6)]
    await seed_project(chapter_ids=(*prior, "here"))
    summaries = []
    for i, chapter_id in enumerate(prior):
        db.add(ChapterBody(
            chapter_id=chapter_id, rev=1, content_json={},
            content_html=f"<p>起点{i}。" + "穿过码头。" * 39 + f"尾声{i}。</p>",
        ))
        summaries.append(_summary(chapter_id, f"已确认前情{i}。"))
    db.add_all(summaries)
    await db.flush()
    assembler = ContextAssembler(db, SimpleNamespace(count=len))
    lookup = AsyncMock(return_value=[{
        "chunk_id": "old", "chapter_id": prior[0], "source": "local_phrase", "content_text": "旧站里有来信。",
    }])
    assembler._retrieve_structured_evidence = lookup
    smart = ContextBudgetPolicy(max_context_tokens=2080)
    result = await assembler.build("proj_a", "here", ["旧站来信"], policy=smart)
    assert lookup.await_args.kwargs["near_window"] == 3
    assert result.layer4_adjacent.tokens <= 720
    assert [item["id"] for item in result.layer4_adjacent.items if not item.get("partial")] == prior[-3:]
    assert "起点4。" in result.layer4_adjacent.content and "起点5。" in result.layer4_adjacent.content
    assert "旧站里有来信" in result.layer3_summary.content
    assert "已确认前情0" in result.layer3_summary.content
    assert result.total_tokens <= result.target_tokens

    lookup.return_value = []
    deep = await assembler.build(
        "proj_a", "here", ["旧站来信"], policy=ContextBudgetPolicy(mode="deep", max_context_tokens=2080),
    )
    assert lookup.await_args.kwargs["near_window"] == 12
    assert [item["id"] for item in deep.layer4_adjacent.items] == prior
    assert deep.layer4_adjacent.tokens > result.layer4_adjacent.tokens

    # Without a usable substitute, do not hide the older chapter or repeat
    # the full prose as a distant excerpt when unused space is returned.
    summaries[0].status = "stale"
    await db.flush()
    lookup.return_value = [{
        "chunk_id": "old", "chapter_id": prior[0], "source": "local_phrase", "content_text": "穿过码头。",
    }]
    restored = await assembler.build("proj_a", "here", ["旧站来信"], policy=smart)
    assert [item["id"] for item in restored.layer4_adjacent.items] == prior
    assert not any(row["kind"] == "chapter_chunk" for row in restored.layer3_summary.items)
    assert restored.total_tokens <= restored.target_tokens
