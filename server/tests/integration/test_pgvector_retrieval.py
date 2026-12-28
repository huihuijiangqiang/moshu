"""
pgvector L3 向量召回的集成测试。

需要真实 PostgreSQL + pgvector。仅用可预测的查询向量隔离外部网关。
tests/test_retrieval.py 的 L3 测试只能验证参数校验与短路逻辑，因为 SQLite 上
embedding 列是 TEXT，`<=>` 运算符不存在。真正的距离计算、排序与阈值裁剪只能在
这里验证。
"""
import pytest
from sqlalchemy import select

from config import settings
from db.models_chapter_chunks import ChapterChunk
from db.models_codex import CodexAlias, CodexEntry
from db.models_core import Chapter, ChapterBody, Project, User
from memory.assembler import ContextAssembler
from memory.tokenizer import tokenizer
from services.chapter_chunks import embed_pending_chapter_chunks
from services.codex_embedding import embed_codex_entry, entry_embedding_text
from services.retrieval import ConsistencyRetrieval
from tests.integration.conftest import requires_postgres

pytestmark = [pytest.mark.postgres, requires_postgres]

DIMENSIONS = 2048


def unit_vector(index: int) -> list[float]:
    """第 index 维为 1 的单位向量：两两正交，余弦距离恒为 1。"""
    vector = [0.0] * DIMENSIONS
    vector[index % DIMENSIONS] = 1.0
    return vector


def blend(index_a: int, index_b: int, weight: float) -> list[float]:
    """在两个单位向量之间插值，用来构造可预测的相似度梯度。"""
    vector = [0.0] * DIMENSIONS
    vector[index_a % DIMENSIONS] = 1.0 - weight
    vector[index_b % DIMENSIONS] = weight
    norm = (vector[index_a % DIMENSIONS] ** 2 + vector[index_b % DIMENSIONS] ** 2) ** 0.5
    return [value / norm for value in vector]


class StubEmbeddingProvider:
    """把查询文本映射到预设向量，隔离网关，只测数据库侧的距离计算。"""

    def __init__(self, vectors: dict[str, list[float]]):
        self._vectors = vectors

    async def embed_text(self, text: str, model=None) -> list[float]:
        return self._vectors[text]

    async def embed_batch(self, texts: list[str], model=None) -> list[list[float]]:
        return [self._vectors[text] for text in texts]


@pytest.fixture
async def seeded(pg_session):
    pg_session.add(
        User(
            id="user_pg",
            name="pg",
            email="pg@example.test",
            plan="free",
            quota_remaining=100,
            quota_total=100,
        )
    )
    await pg_session.flush()
    pg_session.add(
        Project(
            id="proj_pg",
            owner_id="user_pg",
            title="PG 项目",
            status="ongoing",
            target_words_daily=3000,
        )
    )
    await pg_session.flush()
    pg_session.add(
        Chapter(
            id="ch_pg",
            project_id="proj_pg",
            title="向量章节",
            idx=1024,
            words=10,
            outline=[],
        )
    )
    await pg_session.flush()
    pg_session.add(ChapterBody(chapter_id="ch_pg", content_html="<p>当前版本</p>", content_json={}, rev=2))
    await pg_session.flush()

    entries = [
        ("cx_near", "character", "近似角色", blend(0, 1, 0.1)),
        ("cx_mid", "character", "中等角色", blend(0, 1, 0.5)),
        ("cx_far", "location", "远处地点", unit_vector(1)),
    ]
    for entry_id, kind, name, embedding in entries:
        pg_session.add(
            CodexEntry(
                id=entry_id,
                project_id="proj_pg",
                kind=kind,
                name=name,
                description="",
                attrs={},
                resident=False,
                status="confirmed",
                ref_chapters=[],
                conflicts=[],
            )
        )
    await pg_session.flush()
    pg_session.add(CodexAlias(entry_id="cx_near", alias="近似角色"))
    await pg_session.flush()
    for entry_id, _, _, embedding in entries:
        entry = await pg_session.get(CodexEntry, entry_id)
        text = await entry_embedding_text(pg_session, entry)
        await embed_codex_entry(pg_session, StubEmbeddingProvider({text: embedding}), entry)
    await pg_session.commit()
    return pg_session


async def test_short_manuscript_with_resident_codex_skips_all_vector_requests(seeded):
    for entry in (await seeded.scalars(select(CodexEntry))).all():
        entry.resident = True
    await seeded.flush()
    calls = []

    class RecordingProvider(StubEmbeddingProvider):
        async def embed_text(self, text, model=None):
            calls.append(text)
            return unit_vector(0)

        async def embed_batch(self, texts, model=None):
            calls.extend(texts)
            return [unit_vector(0) for _ in texts]

    assembler = ContextAssembler(seeded, tokenizer, ConsistencyRetrieval(RecordingProvider({})))
    result = await assembler.build("proj_pg", "ch_pg", ["近似角色在远处地点找到秘密线索"])
    assert calls == []
    assert "近似角色" in result.layer1_resident.content
    assert "远处地点" in result.layer1_resident.content
    assert not result.layer2_retrieved.items

    # A newly eligible non-resident entry must reactivate semantic retrieval.
    (await seeded.get(CodexEntry, "cx_mid")).resident = False
    await seeded.flush()
    result = await assembler.build("proj_pg", "ch_pg", ["近似角色在远处地点找到秘密线索"])
    assert calls
    assert "中等角色" in result.layer2_retrieved.content


async def test_one_query_vector_per_assembly_serves_both_codex_and_distant_prose(seeded):
    # Seven prior chapters leave exactly one outside the six-chapter window.
    seeded.add_all([
        Chapter(id=f"past_{index}", project_id="proj_pg", title=f"旧章 {index}", idx=index, words=4, outline=[])
        for index in range(1, 8)
    ])
    await seeded.flush()
    seeded.add(ChapterBody(chapter_id="past_1", content_html="<p>旧章证词</p>", content_json={}, rev=1))
    await seeded.flush()
    seeded.add(ChapterChunk(
        id="past_chunk", project_id="proj_pg", chapter_id="past_1", body_rev=1, chunk_index=0,
        paragraph_start=0, paragraph_end=0, paragraph_ids=["first"], content_text="旧章证词",
        content_hash="past-hash", status="pending",
    ))
    await seeded.flush()
    assert await embed_pending_chapter_chunks(
        seeded, StubEmbeddingProvider({"旧章证词": unit_vector(0)}), project_id="proj_pg"
    ) == 1
    calls = []

    class CountingProvider(StubEmbeddingProvider):
        async def embed_text(self, text, model=None):
            calls.append(text)
            return unit_vector(0)

        async def embed_batch(self, texts, model=None):
            calls.extend(texts)
            return [unit_vector(0) for _ in texts]

    assembler = ContextAssembler(seeded, tokenizer, ConsistencyRetrieval(CountingProvider({})))
    for _ in range(2):
        context = await assembler.build("proj_pg", "ch_pg", ["近似角色"])
        assert "近似角色" in context.layer2_retrieved.content
        assert "中等角色" in context.layer2_retrieved.content
        assert "旧章证词" in context.layer3_summary.content
    # Identical text in a later assembly is embedded afresh.
    assert calls == ["近似角色", "近似角色"]

    calls.clear()
    await assembler.build("proj_pg", "ch_pg", ["近似角色，查证"])
    assert calls == ["近似角色", "近似角色,查证"]

    # A full outline beyond the scene limit is a genuinely different query.
    calls.clear()
    nodes = [f"线段{index}" for index in range(13)]
    await assembler.build("proj_pg", "ch_pg", nodes)
    assert calls == ["\n".join(nodes[:12]), "\n".join(nodes)]


async def test_embedding_round_trips_as_a_halfvec(seeded):
    """HALFVEC(2048) round-trips with expected half-precision quantization."""
    entry = (
        await seeded.execute(select(CodexEntry).where(CodexEntry.id == "cx_near"))
    ).scalar_one()
    assert len(entry.embedding) == DIMENSIONS
    assert pytest.approx(entry.embedding[0], abs=5e-4) == blend(0, 1, 0.1)[0]


async def test_l3_orders_candidates_by_cosine_distance(seeded):
    """`<=>` 排序：越接近查询向量的排前面。SQLite 上无法验证这一点。"""
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=5, threshold=0.0
    )

    assert [row["entry_id"] for row in results][:2] == ["cx_near", "cx_mid"]
    assert results[0]["distance"] < results[1]["distance"]


async def test_l3_threshold_filters_out_distant_entries(seeded):
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=5, threshold=0.9
    )

    assert [row["entry_id"] for row in results] == ["cx_near"]


async def test_l3_respects_top_k(seeded):
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=1, threshold=0.0
    )

    assert len(results) == 1


async def test_l3_kind_filter_excludes_other_kinds(seeded):
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(1)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=5, threshold=0.0, kinds=["location"]
    )

    assert [row["entry_id"] for row in results] == ["cx_far"]


async def test_l3_exclusion_list_is_applied(seeded):
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=5, threshold=0.0, exclude_entry_ids=["cx_near"]
    )

    assert [row["entry_id"] for row in results] == ["cx_mid", "cx_far"]


async def test_l3_ignores_changed_text_and_other_model_spaces(seeded):
    near = await seeded.get(CodexEntry, "cx_near")
    near.embedding_text_hash = None
    mid = await seeded.get(CodexEntry, "cx_mid")
    mid.embedding_space_id = "previous-model"
    await seeded.commit()
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))
    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=5, threshold=0.0
    )
    assert [row["entry_id"] for row in results] == ["cx_far"]


async def test_entries_without_embedding_are_skipped(seeded):
    seeded.add(
        CodexEntry(
            id="cx_novec",
            project_id="proj_pg",
            kind="character",
            name="无向量",
            description="",
            attrs={},
            resident=False,
            status="confirmed",
            ref_chapters=[],
            conflicts=[],
            embedding=None,
        )
    )
    await seeded.commit()
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded, "proj_pg", "查询", top_k=10, threshold=0.0
    )

    assert [row["entry_id"] for row in results] == ["cx_near", "cx_mid", "cx_far"]


async def test_resolve_entity_falls_back_to_vector_search(seeded):
    """别名没命中时走 L3；这条路径在 SQLite 上会因 `<=>` 直接报错。"""
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"没登记的写法": unit_vector(0)}))

    entry_id = await retrieval.resolve_entity(
        seeded, "proj_pg", "没登记的写法", threshold=0.8
    )

    assert entry_id == "cx_near"


async def test_entity_linker_uses_real_vector_fallback(seeded):
    """实体链接的降级路径在真实 pgvector 上不应触发 vector_failures。"""
    from services.entity_linking import EntityLinker

    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"没登记的写法": unit_vector(0)}))
    linker = EntityLinker(retrieval, threshold=0.8)

    entry_id = await linker.resolve(seeded, "proj_pg", "没登记的写法")

    assert entry_id == "cx_near"
    assert linker.stats.as_dict()["vector_failures"] == 0


# --- status 过滤（架构 3 权威层级）在真实向量召回下的表现 ------------------------
#
# tests/test_retrieval.py 只能验证 status 条件进了 WHERE 子句（SQLite 没有
# `<=>`，语句执行不了）。「过滤真的把高相似度的 pending 条目挡在外面」必须在这里
# 验证：一个相似度极高的 pending 条目，正是最容易被错连的那种。


@pytest.fixture
async def seeded_with_pending(seeded):
    """再加一个向量上几乎完全命中、但作者尚未确认的条目。"""
    seeded.add(
        CodexEntry(
            id="cx_pending",
            project_id="proj_pg",
            kind="character",
            name="待确认角色",
            description="",
            attrs={},
            resident=False,
            status="pending",
            ref_chapters=[],
            conflicts=[],
        )
    )
    await seeded.flush()
    seeded.add(CodexAlias(entry_id="cx_pending", alias="待确认角色"))
    await seeded.flush()
    entry = await seeded.get(CodexEntry, "cx_pending")
    text = await entry_embedding_text(seeded, entry)
    await embed_codex_entry(seeded, StubEmbeddingProvider({text: unit_vector(0)}), entry)
    await seeded.commit()
    return seeded


async def test_l3_excludes_pending_entries_by_default(seeded_with_pending):
    """距离 0 的 pending 条目也不得被默认召回。

    它排在所有 confirmed 条目之前，一旦漏过过滤就会稳定夺走 top-1 —— 模型的
    候选会以作者事实的身份进入规则判定。
    """
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded_with_pending, "proj_pg", "查询", top_k=10, threshold=0.0
    )

    assert [row["entry_id"] for row in results] == ["cx_near", "cx_mid", "cx_far"]


async def test_chapter_chunk_retrieval_excludes_historical_body_revisions(seeded):
    """Historical vectors remain stored but the ChapterBody.rev join hides them."""
    seeded.add_all(
        [
            ChapterChunk(
                id="chunk_old",
                project_id="proj_pg",
                chapter_id="ch_pg",
                body_rev=1,
                chunk_index=0,
                paragraph_start=0,
                paragraph_end=0,
                paragraph_ids=["old"],
                content_text="旧版本伏笔",
                content_hash="old-hash",
                embedding=unit_vector(0),
                embedding_text_hash="old-hash",
                embedding_space_id=settings.embedding_space_id,
                status="ready",
            ),
            ChapterChunk(
                id="chunk_current",
                project_id="proj_pg",
                chapter_id="ch_pg",
                body_rev=2,
                chunk_index=0,
                paragraph_start=0,
                paragraph_end=0,
                paragraph_ids=["current"],
                content_text="当前版本事实",
                content_hash="current-hash",
                status="pending",
            ),
        ]
    )
    await seeded.flush()
    assert await embed_pending_chapter_chunks(
        seeded, StubEmbeddingProvider({"当前版本事实": unit_vector(0)}), project_id="proj_pg"
    ) == 1
    await seeded.commit()
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))
    results = await retrieval.retrieve_chapter_chunks_l3(
        seeded, "proj_pg", "查询", top_k=10, threshold=0.0, chapter_ids=["ch_pg"]
    )
    assert [row["chunk_id"] for row in results] == ["chunk_current"]
    assert results[0]["body_rev"] == 2


async def test_l3_includes_pending_entries_when_asked_explicitly(seeded_with_pending):
    """显式放开状态时（设定库 UI 列候选）才召回，并且因为距离 0 排在最前。"""
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"查询": unit_vector(0)}))

    results = await retrieval.retrieve_similar_entities_l3(
        seeded_with_pending,
        "proj_pg",
        "查询",
        top_k=10,
        threshold=0.0,
        statuses=["confirmed", "pending"],
    )

    assert results[0]["entry_id"] == "cx_pending"


async def test_resolve_entity_never_falls_through_to_a_pending_entry(seeded_with_pending):
    """L2 与 L3 用同一份 status：两层都不会把 pending 条目当成命中。"""
    retrieval = ConsistencyRetrieval(StubEmbeddingProvider({"待确认角色": unit_vector(0)}))

    entry_id = await retrieval.resolve_entity(
        seeded_with_pending, "proj_pg", "待确认角色", threshold=0.99
    )

    assert entry_id != "cx_pending"


async def test_an_illegal_codex_status_is_rejected_by_the_check_constraint(seeded):
    """ck_codex_entry_status 是 API Literal 之外的第二道防线。

    直连数据库的回填脚本与后台任务绕不过 CHECK；写进第三种状态会让「只认
    confirmed」的过滤静默排除这些条目，没人看得出原因。SQLite 上也能验证，
    但真实约束语法只有 PostgreSQL 说得准。
    """
    from sqlalchemy.exc import IntegrityError

    seeded.add(
        CodexEntry(
            id="cx_bogus",
            project_id="proj_pg",
            kind="character",
            name="非法状态",
            description="",
            attrs={},
            resident=False,
            status="active",
            ref_chapters=[],
            conflicts=[],
        )
    )
    with pytest.raises(IntegrityError):
        await seeded.commit()
    await seeded.rollback()
