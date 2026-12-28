import asyncio
from unittest.mock import AsyncMock

import pytest

from memory.assembler import ContextAssembler
from memory.tokenizer import tokenizer
from services.retrieval import ConsistencyRetrieval, PromptQueryVectors


async def test_queries_are_batched_once_and_scoped_to_one_prompt():
    provider = AsyncMock()
    provider.embed_batch.return_value = [[1.0], [2.0]]
    retrieval = ConsistencyRetrieval(provider)
    queries = PromptQueryVectors(1)
    await queries.load(provider, ["水闸", "驳船", "水闸"])
    assert await retrieval._query_vector("驳船", queries) == [2.0]
    assert await retrieval._query_vector("水闸", queries) == [1.0]
    provider.embed_batch.assert_awaited_once_with(["水闸", "驳船"])
    provider.embed_text.assert_not_awaited()
    assert not queries.incomplete
    provider.embed_text.return_value = [3.0]
    assert await retrieval._query_vector("水闸", PromptQueryVectors(1)) == [3.0]


@pytest.mark.parametrize("cause", ["timeout", "partial", "unavailable"])
async def test_broken_batch_cannot_shift_results_or_retry_per_group(cause):
    provider = AsyncMock()
    if cause == "timeout":
        async def slow(_):
            await asyncio.sleep(5)

        provider.embed_batch.side_effect = slow
    elif cause == "partial":
        provider.embed_batch.return_value = [[0.3]]
    else:
        provider.embed_batch.side_effect = ValueError("provider failed")
    vectors = PromptQueryVectors(0.02)
    async with asyncio.timeout(1):
        await vectors.load(provider, ["一", "二"])
    assert vectors.incomplete and not vectors
    for term in ("一", "二", "补充词"):
        with pytest.raises(RuntimeError):
            await ConsistencyRetrieval(provider)._query_vector(term, vectors)
    provider.embed_batch.assert_awaited_once()
    provider.embed_text.assert_not_awaited()


async def test_cancellation_is_not_mistaken_for_a_provider_failure():
    provider = AsyncMock()
    provider.embed_text.side_effect = asyncio.CancelledError()
    queries = PromptQueryVectors(10)
    with pytest.raises(asyncio.CancelledError):
        await queries.load(provider, ["白湾"])
    assert not queries.incomplete


async def test_preflight_discloses_partial_retrieval_and_keeps_previous_text(
    async_db_session, seed_project, monkeypatch,
):
    from db.models_core import ChapterBody

    await seed_project(user_id="author", project_id="book", chapter_ids=("prev", "next"))
    async_db_session.add(ChapterBody(
        chapter_id="prev", content_html="<p>闸门开了。</p>", content_json={}, rev=1,
    ))
    await async_db_session.flush()
    assembler = ContextAssembler(async_db_session, tokenizer)

    async def incomplete(*args, query_vectors, **kwargs):
        query_vectors.incomplete = True
        return []

    monkeypatch.setattr(assembler, "_retrieve_structured_evidence", incomplete)
    result = await assembler.build("book", "next", ["打开闸门"])
    assert "闸门开了" in result.layer4_adjacent.content
    alerts = [c for c in result.guidance["inputChecks"] if c["id"] == "retrieval.incomplete"]
    assert len(alerts) == 1 and alerts[0]["status"] == "attention"


async def test_retrieval_outage_as_the_only_warning_keeps_prompt_and_draft_reports_available(
    async_db_session, seed_project, monkeypatch,
):
    from db.models_positioning import ProjectPositioning
    from db.models_scene_cards import ChapterScene
    from services.generation_coverage import assess_draft_coverage, build_prompt_coverage

    db = async_db_session
    await seed_project(project_id="book", chapter_ids=("next",))
    db.add_all([
        ProjectPositioning(
            id="position", project_id="book", status="active", selling_point="寻找旧船",
            protagonist_dilemma="大潮将至", first_payoff="救回船夫", long_term_arc="查明沉船原因",
        ),
        ChapterScene(
            id="scene", chapter_id="next", order=1, status="ready",
            goal="寻找旧船", obstacle="大潮将至", turn="救回船夫",
        ),
    ])
    await db.flush()
    assembler = ContextAssembler(db, tokenizer)

    async def unavailable(*args, query_vectors, **kwargs):
        query_vectors.incomplete = True
        return []

    monkeypatch.setattr(assembler, "_retrieve_structured_evidence", unavailable)
    result = await assembler.build("book", "next", ["寻找旧船"])
    assert [row["id"] for row in result.guidance["inputChecks"]] == ["retrieval.incomplete"]
    prompt = build_prompt_coverage(result.guidance, included_content=result.layer1_resident.content, task="chapter")
    draft = assess_draft_coverage(prompt, "大潮将至，她寻找旧船，救回船夫。")
    for report in (prompt, draft):
        assert report["status"] == "needs_attention" and not report["blocking"]
        notice = next(row for row in report["checks"] if row["id"] == "retrieval.incomplete")
        assert notice["severity"] == "warning" and notice["checkType"] == "input"
        assert notice["sourceType"] == "continuity" and notice["sourceId"] is None
        assert notice["label"] and notice["expected"] == notice["evidence"] == []
