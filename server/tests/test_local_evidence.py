from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from db.models_chapter_chunks import ChapterChunk
from db.models_core import ChapterBody
from services.retrieval import ConsistencyRetrieval, PromptQueryVectors


def chunk(chapter, index, text, *, version=1, project="story", status="pending"):
    return ChapterChunk(
        id=f"chunk_{chapter}_{index}", project_id=project, chapter_id=chapter,
        chunk_index=index, content_text=text, paragraph_ids=[], paragraph_start=0,
        paragraph_end=1, body_rev=version, content_hash=f"hash_{chapter}_{index}", status=status,
    )


async def test_fallback_is_local_current_and_earlier_only(async_db_session, seed_project):
    db = async_db_session
    chapters = await seed_project(user_id="one", project_id="story",
                                  chapter_ids=("past", "removed", "near", "here", "later"))
    await seed_project(user_id="two", project_id="other", chapter_ids=("private",))
    chapters[1].deleted_at = datetime.now(UTC)
    for key in ("past", "removed", "near", "here", "later", "private"):
        db.add(ChapterBody(chapter_id=key, rev=2, content_html="<p>水闸</p>", content_json={}))
        db.add(chunk(key, 0, "沉灯水闸下有船。", version=2, project="other" if key == "private" else "story"))
    db.add_all([
        chunk("past", 1, "沉灯水闸的旧版。", version=1),
        chunk("past", 2, "沉灯水闸的无效块。", version=2, status="stale"),
        chunk("past", 3, "附近没有人。", version=2),
    ])
    await db.flush()
    provider = AsyncMock()
    provider.embed_batch.side_effect = TimeoutError()
    retrieval = ConsistencyRetrieval(provider)
    vectors = PromptQueryVectors(1)
    matches = await retrieval.retrieve_structured_context(
        db, "story", {"scenes": ["今天去沉灯水闸下找船"], "locations": ["沉灯水闸"]},
        current_chapter_id="here", near_window=1, query_vectors=vectors,
    )
    assert vectors.incomplete
    assert [item["chunk_id"] for item in matches] == ["chunk_past_0"]
    assert matches[0]["source"] == "local_phrase" and matches[0]["body_rev"] == 2
    assert "similarity" not in matches[0]
    provider.embed_batch.assert_awaited_once()
    provider.embed_text.assert_not_awaited()


@pytest.mark.parametrize("top_k", [1, 8])
async def test_local_matches_are_bounded_and_deduplicated(async_db_session, seed_project, top_k):
    db = async_db_session
    await seed_project(user_id="one", project_id="story", chapter_ids=("past", "here"))
    db.add(ChapterBody(chapter_id="past", rev=1, content_html="<p>水闸</p>", content_json={}))
    for index in range(8):
        db.add(chunk("past", index, f"沉灯水闸开了{index}次。"))
    await db.flush()
    provider = AsyncMock()
    provider.embed_text.side_effect = TimeoutError()
    rows = await ConsistencyRetrieval(provider).retrieve_structured_context(
        db, "story", {"scenes": ["沉灯水闸"]}, current_chapter_id="here",
        near_window=0, top_k=top_k, query_vectors=PromptQueryVectors(1),
    )
    assert len(rows) == min(2, top_k)
    assert len({row["chunk_id"] for row in rows}) == len(rows)


async def test_private_hint_has_local_matches_without_any_embedding_or_hint_in_evidence(
    async_db_session, seed_project,
):
    db = async_db_session
    await seed_project(user_id="one", project_id="story", chapter_ids=("past", "here", "future"))
    for chapter in ("past", "future"):
        db.add(ChapterBody(chapter_id=chapter, rev=1, content_html="<p>船票</p>", content_json={}))
        db.add(chunk(chapter, 0, "北城的船票压在铜盘下。"))
    await db.flush()
    provider = AsyncMock()
    results = await ConsistencyRetrieval(provider).retrieve_structured_context(
        db, "story", {}, current_chapter_id="here", near_window=0,
        query_vectors=PromptQueryVectors(1), local_hint="私下查证北城的船票，后续由作者决定",
    )
    assert [r["chapter_id"] for r in results] == ["past"]
    assert "私下查证" not in repr(results) and "query_text" not in results[0]
    provider.embed_batch.assert_not_awaited()
    provider.embed_text.assert_not_awaited()
