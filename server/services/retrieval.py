"""
RAG retrieval layers for consistency checking
Layer 1: Resident codex (already in memory assembler)
Layer 2: Alias exact match
Layer 3: Vector similarity fallback
Layer 4: Adjacent chapter summaries and recent context

**默认只召回作者已确认的条目（status='confirmed'）。** 架构 3 的权威层级把
「作者确认的设定库事实」放在第 1 级、「模型抽取尚未确认的候选」放在第 4 级；
检索层解析出的 entry_id 会被 claim 拿去分组，规则再按分组判冲突。所以一旦把
pending 条目解析出去，模型的猜测就以作者事实的身份进入了判定 —— 而且是静默的：
错连之后规则看到的是两条「同一实体」的矛盾陈述，报出来的告警指向一个作者从未
确认过的实体。

要包含其他状态必须显式传 statuses（例如设定库 UI 想给作者列出待确认候选）。
默认值不是「不过滤」：默认放开的接口，漏传参数就等于降级授权，而这个降级不会
报错 —— 取值收敛见 db.models_codex.resolve_codex_statuses。
"""
import asyncio
import hashlib
import time
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models_chapter_chunks import ChapterChunk
from db.models_codex import CodexAlias, CodexEntry, resolve_codex_statuses
from db.models_consistency_extended import DocumentSummary
from db.models_core import Chapter, ChapterBody
from services.chapter_chunks import current_chunk_query
from services.distant_text import local_distant_evidence
from services.providers import EmbeddingProvider

STRUCTURED_QUERY_GROUPS = ("characters", "locations", "items", "foreshadows", "scenes")
_QUERY_GROUP_ALIASES = {
    "character": "characters",
    "characters": "characters",
    "人物": "characters",
    "location": "locations",
    "locations": "locations",
    "地点": "locations",
    "item": "items",
    "items": "items",
    "物品": "items",
    "foreshadow": "foreshadows",
    "foreshadows": "foreshadows",
    "伏笔": "foreshadows",
    "scene": "scenes",
    "scenes": "scenes",
    "场景": "scenes",
}
_QUERY_GROUP_CODEX_KINDS: dict[str, tuple[str, ...]] = {
    "characters": ("character",),
    "locations": ("location",),
    "items": ("item",),
    "foreshadows": ("event",),
    # 场景不是 CodexEntry.kind；它只检索章节正文证据。
    "scenes": (),
}


def normalize_retrieval_text(value: str) -> str:
    """Build a stable comparison form without pretending to tokenize Chinese."""

    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def normalize_query_term(text: str) -> str:
    """Use the same Unicode form for scene and full-outline semantic queries."""
    return unicodedata.normalize("NFKC", text).strip()


def normalize_structured_queries(
    queries: Mapping[str, str | Sequence[str]],
    *,
    max_terms_per_group: int = 12,
) -> dict[str, list[str]]:
    """Validate and normalize structured query groups while preserving author order."""

    if max_terms_per_group <= 0:
        raise ValueError("max_terms_per_group must be positive")
    normalized: dict[str, list[str]] = {group: [] for group in STRUCTURED_QUERY_GROUPS}
    seen: dict[str, set[str]] = {group: set() for group in STRUCTURED_QUERY_GROUPS}
    for raw_group, raw_terms in queries.items():
        group = _QUERY_GROUP_ALIASES.get(str(raw_group).strip().casefold())
        if group is None:
            raise ValueError(
                f"unknown structured query group: {raw_group!r}; expected {list(STRUCTURED_QUERY_GROUPS)}"
            )
        terms: Sequence[str]
        if isinstance(raw_terms, str):
            terms = (raw_terms,)
        elif isinstance(raw_terms, Sequence):
            terms = raw_terms
        else:
            raise ValueError(f"structured query group {raw_group!r} must be a string or sequence of strings")
        for raw_term in terms:
            if not isinstance(raw_term, str):
                raise ValueError(f"structured query group {raw_group!r} contains a non-string term")
            term = normalize_query_term(raw_term)
            identity = normalize_retrieval_text(term)
            if not identity or identity in seen[group]:
                continue
            seen[group].add(identity)
            normalized[group].append(term)
            if len(normalized[group]) >= max_terms_per_group:
                break
    return {group: terms for group, terms in normalized.items() if terms}


def deduplicate_retrieval_results(results: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stable de-duplication by source identity, persisted hash, or normalized content."""

    output: list[dict[str, Any]] = []
    seen_source_ids: set[tuple[str, str]] = set()
    seen_hashes: set[str] = set()
    seen_content: set[str] = set()
    for result in results:
        source_id = None
        if result.get("entry_id"):
            source_id = ("entry", str(result["entry_id"]))
        elif result.get("chunk_id"):
            source_id = ("chunk", str(result["chunk_id"]))
        content_hash = str(result.get("content_hash") or "").strip()
        normalized_content = normalize_retrieval_text(str(result.get("content_text") or ""))
        if source_id is not None and source_id in seen_source_ids:
            continue
        if content_hash and content_hash in seen_hashes:
            continue
        if normalized_content and normalized_content in seen_content:
            continue
        if source_id is not None:
            seen_source_ids.add(source_id)
        if content_hash:
            seen_hashes.add(content_hash)
        if normalized_content:
            seen_content.add(normalized_content)
        output.append(result)
    return output


def _merge_evidence(
    candidates: list[dict[str, Any]],
    local: list[dict[str, Any]],
    group_limits: dict[str, int],
    top_k: int,
) -> list[dict[str, Any]]:
    """Protect exact aliases and reserve some space for literal clues.

    Local document-frequency scores and cosine similarity have different
    scales. Merge by rank, keeping vector provenance when both found a chunk.
    """
    candidates.sort(
        key=lambda row: (
            row.get("source") == "codex_alias",
            float(row.get("score") or 0.0),
            row.get("chapter_index") or 0,
            str(row.get("entry_id") or row.get("chunk_id") or ""),
        ),
        reverse=True,
    )
    candidates = deduplicate_retrieval_results(candidates)
    exact = [row for row in candidates if row.get("source") == "codex_alias"]
    semantic = {row["chunk_id"]: row for row in candidates if row.get("chunk_id")}
    literal = [
        {**semantic[row["chunk_id"]], "local_match": True} if row["chunk_id"] in semantic else row
        for row in local
    ]
    reserve = max(1, top_k // 4)
    ranked = deduplicate_retrieval_results([*exact, *literal[:reserve], *candidates, *literal[reserve:]])
    results = []
    groups: Counter[str] = Counter()
    chapters: Counter[str] = Counter()
    for row in ranked:
        # Limits are shared across all query groups and both retrieval paths.
        chapter = row.get("chapter_id")
        group = row.get("query_kind")
        if chapter and chapters[chapter] >= 2:
            continue
        if group and groups[group] >= group_limits[group]:
            continue
        if group:
            groups[group] += 1
        if chapter:
            chapters[chapter] += 1
        results.append(row)
        if len(results) == top_k:
            break
    return results


def _content_hash(content: str) -> str:
    return hashlib.sha256(normalize_retrieval_text(content).encode("utf-8")).hexdigest()


def _codex_content(entry: CodexEntry) -> str:
    prefix = f"{entry.kind}: {entry.name}"
    description = (entry.description or "").strip()
    return f"{prefix}\n{description}" if description else prefix


class PromptQueryVectors(dict[str, list[float]]):
    """Only one prompt's optional embeddings, with a shared time limit.

    Cancel only provider I/O. Timing out a database operation instead could
    leave the transaction unusable for exact matches and chapter summaries.
    """

    def __init__(self, timeout: float):
        super().__init__()
        self.timeout = timeout
        self.deadline: float | None = None
        self.incomplete = False

    async def load(self, provider: EmbeddingProvider, texts: list[str]) -> None:
        missing = list(dict.fromkeys(text for text in texts if text not in self))
        if not missing or self.incomplete:
            return
        if self.deadline is None:
            self.deadline = time.monotonic() + self.timeout
        try:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                if len(missing) == 1:
                    vectors = [await provider.embed_text(missing[0])]
                else:
                    vectors = await provider.embed_batch(missing)
            if len(vectors) != len(missing):
                raise ValueError("incomplete query embedding batch")
            self.update(zip(missing, vectors, strict=True))
        except Exception:
            # A single outage must not cause another attempt per group.
            # Cancellation of the calling task still propagates.
            self.incomplete = True


class ConsistencyRetrieval:
    """Retrieval service for consistency checking context"""

    def __init__(self, embedding_provider: EmbeddingProvider):
        self.embedding_provider = embedding_provider

    async def _query_vector(self, text: str, vectors: dict[str, list[float]] | None) -> list[float]:
        """Share exact query inputs within one assembly, never its database hits."""
        if vectors is None:
            return await self.embedding_provider.embed_text(text)
        if isinstance(vectors, PromptQueryVectors):
            await vectors.load(self.embedding_provider, [text])
            if text not in vectors:
                raise RuntimeError("prompt query embedding unavailable")
            return vectors[text]
        if text not in vectors:
            vectors[text] = await self.embedding_provider.embed_text(text)
        return vectors[text]

    async def resolve_entity_by_alias_l2(
        self,
        db: AsyncSession,
        project_id: str,
        text: str,
        statuses: list[str] | None = None,
        kinds: list[str] | None = None,
    ) -> str | None:
        """
        Layer 2: 精确别名匹配（Unicode NFC 规范化）

        Args:
            db: Database session
            project_id: Project ID
            text: Entity text to resolve
            statuses: 只召回这些 status；None = 只要 confirmed（见模块文档）
            kinds: 可选的 CodexEntry.kind 白名单

        Returns:
            Entry ID if found, None otherwise
        """
        normalized = unicodedata.normalize("NFC", text.strip())
        stmt = (
            select(CodexEntry.id)
            .join(CodexAlias, CodexAlias.entry_id == CodexEntry.id)
            .where(CodexEntry.project_id == project_id)
            .where(CodexEntry.status.in_(resolve_codex_statuses(statuses)))
            .where(CodexAlias.alias == normalized)
            .order_by(CodexEntry.id)
            .limit(1)
        )
        if kinds:
            stmt = stmt.where(CodexEntry.kind.in_(kinds))
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def _resolve_exact_entity_l2(
        self,
        db: AsyncSession,
        project_id: str,
        text: str,
        *,
        kinds: list[str] | None = None,
        statuses: list[str] | None = None,
    ) -> CodexEntry | None:
        """Resolve an exact alias first, then an exact canonical name."""

        normalized = unicodedata.normalize("NFC", text.strip())
        entry_id = await self.resolve_entity_by_alias_l2(
            db,
            project_id,
            normalized,
            statuses=statuses,
            kinds=kinds,
        )
        if entry_id is None:
            stmt = (
                select(CodexEntry.id)
                .where(
                    CodexEntry.project_id == project_id,
                    CodexEntry.status.in_(resolve_codex_statuses(statuses)),
                    CodexEntry.name == normalized,
                )
                .order_by(CodexEntry.id)
                .limit(1)
            )
            if kinds:
                stmt = stmt.where(CodexEntry.kind.in_(kinds))
            entry_id = (await db.execute(stmt)).scalar_one_or_none()
        return await db.get(CodexEntry, entry_id) if entry_id else None

    async def retrieve_similar_entities_l3(
        self,
        db: AsyncSession,
        project_id: str,
        query_text: str,
        top_k: int = 5,
        threshold: float = 0.8,
        kinds: list[str] | None = None,
        exclude_entry_ids: list[str] | None = None,
        statuses: list[str] | None = None,
        *,
        query_vectors: dict[str, list[float]] | None = None,
    ) -> list[dict]:
        """
        Layer 3: 向量相似度召回

        Args:
            db: Database session
            project_id: Project ID
            query_text: Query text
            top_k: Number of results
            threshold: 余弦相似度下限（0~1，越大越严）
            kinds: 只召回这些 kind（character/location/item/...）
            exclude_entry_ids: 排除这些条目（例如已由 L2 精确命中的）
            statuses: 只召回这些 status；None = 只要 confirmed（见模块文档）

        Returns:
            List of {"entry_id", "name", "kind", "distance", "similarity"}
        """
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be between 0 and 1")
        resolve_codex_statuses(statuses)
        if not query_text or not query_text.strip():
            return []

        query_embedding = await self._query_vector(query_text, query_vectors)
        return await self._retrieve_similar_entities_for_embedding(
            db,
            project_id,
            query_embedding,
            top_k=top_k,
            threshold=threshold,
            kinds=kinds,
            exclude_entry_ids=exclude_entry_ids,
            statuses=statuses,
        )

    async def _retrieve_similar_entities_for_embedding(
        self,
        db: AsyncSession,
        project_id: str,
        query_embedding: list[float],
        *,
        top_k: int,
        threshold: float,
        kinds: list[str] | None,
        exclude_entry_ids: list[str] | None,
        statuses: list[str] | None,
    ) -> list[dict]:
        """Run the pgvector part after the embedding has already been computed."""
        from sqlalchemy import text

        effective_statuses = resolve_codex_statuses(statuses)
        # pgvector cosine distance: 0 = 完全相同，1 = 正交，2 = 完全相反。
        # similarity = 1 - distance，所以 similarity >= threshold 等价于
        # distance <= 1 - threshold。
        distance_threshold = 1.0 - threshold
        distance = CodexEntry.embedding.cosine_distance(query_embedding)

        stmt = (
            select(
                CodexEntry.id,
                CodexEntry.name,
                CodexEntry.kind,
                CodexEntry.description,
                CodexEntry.embedding_text_hash,
                distance.label("distance"),
            )
            .where(CodexEntry.project_id == project_id)
            .where(CodexEntry.embedding.isnot(None))
            .where(CodexEntry.embedding_text_hash.is_not(None))
            .where(CodexEntry.embedding_space_id == settings.embedding_space_id)
            .where(CodexEntry.status.in_(effective_statuses))
            .where(distance <= distance_threshold)
        )
        if kinds:
            stmt = stmt.where(CodexEntry.kind.in_(kinds))
        if exclude_entry_ids:
            stmt = stmt.where(CodexEntry.id.notin_(exclude_entry_ids))

        result = await db.execute(stmt.order_by(text("distance")).limit(top_k))

        candidates = []
        for row in result:
            content = f"{row.kind}: {row.name}"
            if row.description and row.description.strip():
                content += f"\n{row.description.strip()}"
            similarity = 1.0 - float(row.distance)
            candidates.append(
                {
                    "entry_id": row.id,
                    "chunk_id": None,
                    "name": row.name,
                    "kind": row.kind,
                    "source": "codex_vector",
                    "reason": "semantic_similarity",
                    "score": similarity,
                    "content_text": content,
                    "content_hash": _content_hash(content),
                    "embedding_text_hash": row.embedding_text_hash,
                    "chapter_id": None,
                    "chapter_index": None,
                    "chapter_title": None,
                    "body_rev": None,
                    "revision": None,
                    "distance": float(row.distance),
                    "similarity": similarity,
                }
            )

        return candidates

    async def retrieve_similar_entities_l3_batch(
        self,
        db: AsyncSession,
        project_id: str,
        query_texts: list[str],
        top_k: int = 5,
        threshold: float = 0.8,
        kinds: list[str] | None = None,
        statuses: list[str] | None = None,
    ) -> list[list[dict]]:
        """Batch embedding-backed entity retrieval while preserving input order.

        Entity linking often resolves the same handful of names across hundreds of
        claims.  Sending all unresolved names through ``embed_batch`` avoids one
        network round trip per claim; the pgvector queries remain isolated so a
        candidate from one text can never leak into another result.
        """
        if not query_texts:
            return []
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be between 0 and 1")
        resolve_codex_statuses(statuses)
        if any(not text or not text.strip() for text in query_texts):
            raise ValueError("query texts must not be empty")

        vectors = await self.embedding_provider.embed_batch(query_texts)
        if len(vectors) != len(query_texts):
            raise ValueError("embedding provider returned a different number of vectors")
        return [
            await self._retrieve_similar_entities_for_embedding(
                db,
                project_id,
                vector,
                top_k=top_k,
                threshold=threshold,
                kinds=kinds,
                exclude_entry_ids=None,
                statuses=statuses,
            )
            for vector in vectors
        ]

    async def resolve_entity(
        self,
        db: AsyncSession,
        project_id: str,
        text: str,
        *,
        kinds: list[str] | None = None,
        threshold: float = 0.8,
        statuses: list[str] | None = None,
    ) -> str | None:
        """L2 精确别名 → L3 向量兜底，返回最可能的 entry_id。

        claim 的 subject_entry_id / object_entry_id 靠这个解析；只有精确匹配
        或高于阈值的向量召回才算命中，否则返回 None（宁可不解析也不错连）。

        两层用同一份 statuses：只在一层放开状态会让「精确别名命中不了、向量却
        命中了」这种结果出现，那比两层都不命中更难排查。
        """
        exact = await self.resolve_entity_by_alias_l2(
            db, project_id, text, statuses=statuses, kinds=kinds
        )
        if exact:
            return exact

        candidates = await self.retrieve_similar_entities_l3(
            db, project_id, text, top_k=1, threshold=threshold, kinds=kinds, statuses=statuses
        )
        return candidates[0]["entry_id"] if candidates else None

    async def retrieve_adjacent_summaries_l4(
        self,
        db: AsyncSession,
        chapter_id: str,
        window: int = 2,
    ) -> list[dict]:
        """
        Layer 4: 检索相邻章节摘要

        Args:
            db: Database session
            chapter_id: Current chapter ID
            window: Number of chapters before/after

        Returns:
            List of {"chapter_id": str, "title": str, "summary": str, "position": str}
        """
        # Get current chapter position (Chapter 的排序列是 idx，没有 sort_order)
        current_result = await db.execute(
            select(Chapter.idx, Chapter.project_id)
            .where(Chapter.id == chapter_id, Chapter.deleted_at.is_(None))
        )
        current = current_result.one_or_none()
        if not current:
            return []

        current_order, project_id = current

        # idx 是稀疏排序值（LexoRank 风格），不能用 idx±window 当「前后 N 章」。
        # 正确做法：按 idx 排序后取当前章前后各 window 条。
        ordered_result = await db.execute(
            select(Chapter.id, Chapter.title, Chapter.idx)
            .where(Chapter.project_id == project_id, Chapter.deleted_at.is_(None))
            .order_by(Chapter.idx)
        )
        ordered_chapters = ordered_result.all()

        position_index = next(
            (i for i, row in enumerate(ordered_chapters) if row.id == chapter_id), None
        )
        if position_index is None:
            return []

        start = max(0, position_index - window)
        end = position_index + window + 1
        adjacent_chapters = [
            row for row in ordered_chapters[start:end] if row.id != chapter_id
        ]

        if not adjacent_chapters:
            return []
        rows = await db.execute(
            select(DocumentSummary.owner_id, DocumentSummary.content)
            .outerjoin(ChapterBody, ChapterBody.chapter_id == DocumentSummary.owner_id)
            .where(
                DocumentSummary.owner_type == "chapter",
                DocumentSummary.owner_id.in_([row.id for row in adjacent_chapters]),
                DocumentSummary.status == "active",
                func.trim(DocumentSummary.content) != "",
                or_(ChapterBody.rev.is_(None), ChapterBody.rev == DocumentSummary.source_rev),
            )
            .order_by(
                DocumentSummary.source_rev.desc(), DocumentSummary.updated_at.desc(), DocumentSummary.id.desc(),
            )
        )
        summaries = {}
        for owner_id, content in rows:
            summaries.setdefault(owner_id, content)

        results = []
        for chapter in adjacent_chapters:
            position = "before" if chapter.idx < current_order else "after"
            results.append({
                "chapter_id": chapter.id,
                "title": chapter.title,
                "summary": summaries.get(chapter.id, ""),
                "position": position,
            })

        return results

    async def retrieve_chapter_chunks_l3(
        self,
        db: AsyncSession,
        project_id: str,
        query_text: str,
        *,
        top_k: int = 8,
        threshold: float = 0.50,
        chapter_ids: list[str] | None = None,
        query_vectors: dict[str, list[float]] | None = None,
    ) -> list[dict]:
        """Semantic retrieval over current, ready chapter-body chunks.

        The join against ``chapter_bodies`` is deliberate: rows for historical
        body revisions remain for audit purposes, but can never be returned after
        the chapter head advances.
        """
        from sqlalchemy import text

        if top_k <= 0:
            raise ValueError("top_k must be positive")
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be between 0 and 1")
        if not query_text or not query_text.strip():
            return []
        query_embedding = await self._query_vector(query_text, query_vectors)
        distance = ChapterChunk.embedding.cosine_distance(query_embedding)
        stmt = current_chunk_query(project_id=project_id, chapter_ids=chapter_ids).with_only_columns(
            ChapterChunk.id,
            ChapterChunk.chapter_id,
            ChapterChunk.body_rev,
            ChapterChunk.chunk_index,
            ChapterChunk.paragraph_start,
            ChapterChunk.paragraph_end,
            ChapterChunk.paragraph_ids,
            ChapterChunk.content_text,
            ChapterChunk.content_hash,
            Chapter.idx.label("chapter_index"),
            Chapter.title.label("chapter_title"),
            distance.label("distance"),
        )
        stmt = stmt.where(distance <= 1.0 - threshold)
        result = await db.execute(stmt.order_by(text("distance")).limit(top_k))
        return [
            {
                "chunk_id": row.id,
                "chapter_id": row.chapter_id,
                "body_rev": row.body_rev,
                "chunk_index": row.chunk_index,
                "paragraph_start": row.paragraph_start,
                "paragraph_end": row.paragraph_end,
                "paragraph_ids": row.paragraph_ids or [],
                "content_text": row.content_text,
                "content_hash": row.content_hash,
                "kind": "chapter_chunk",
                "source": "chapter_chunk",
                "reason": "semantic_similarity",
                "score": 1.0 - float(row.distance),
                "chapter_index": row.chapter_index,
                "chapter_title": row.chapter_title,
                "revision": row.body_rev,
                "distance": float(row.distance),
                "similarity": 1.0 - float(row.distance),
            }
            for row in result
        ]

    async def _eligible_distant_chapter_ids(
        self,
        db: AsyncSession,
        project_id: str,
        current_chapter_id: str,
        *,
        near_window: int,
        chapter_ids: list[str] | None = None,
    ) -> list[str]:
        """Return prior chapters outside the near-context window in narrative order."""

        if near_window < 0:
            raise ValueError("near_window must not be negative")
        rows = (
            await db.execute(
                select(Chapter.id)
                .where(Chapter.project_id == project_id, Chapter.deleted_at.is_(None))
                .order_by(Chapter.idx, Chapter.id)
            )
        ).all()
        ordered_ids = [row.id for row in rows]
        try:
            current_position = ordered_ids.index(current_chapter_id)
        except ValueError:
            # An unknown or cross-project current chapter must not open the whole
            # book to retrieval, because that would include future information.
            return []
        eligible = ordered_ids[:current_position]
        if near_window:
            eligible = eligible[:-near_window] if len(eligible) > near_window else []
        if chapter_ids is not None:
            allowed = set(chapter_ids)
            eligible = [chapter_id for chapter_id in eligible if chapter_id in allowed]
        return eligible

    @staticmethod
    def _exact_codex_result(entry: CodexEntry, *, group: str, query_text: str) -> dict[str, Any]:
        content = _codex_content(entry)
        return {
            "entry_id": entry.id,
            "chunk_id": None,
            "name": entry.name,
            "kind": entry.kind,
            "source": "codex_alias",
            "reason": f"exact_name_or_alias:{group}",
            "score": 1.0,
            "content_text": content,
            "content_hash": _content_hash(content),
            "embedding_text_hash": entry.embedding_text_hash,
            "chapter_id": None,
            "chapter_index": None,
            "chapter_title": None,
            "body_rev": None,
            "revision": None,
            "distance": 0.0,
            "similarity": 1.0,
            "query_kind": group,
            "query_text": query_text,
        }

    async def retrieve_structured_context(
        self,
        db: AsyncSession,
        project_id: str,
        queries: Mapping[str, str | Sequence[str]],
        *,
        current_chapter_id: str,
        top_k: int = 12,
        near_window: int = 2,
        entity_threshold: float = 0.8,
        chunk_threshold: float = 0.50,
        chapter_ids: list[str] | None = None,
        statuses: list[str] | None = None,
        needed_entity_kinds: set[str] | None = None,
        query_vectors: dict[str, list[float]] | None = None,
        local_hint: str = "",
    ) -> list[dict[str, Any]]:
        """Retrieve explainable Codex and distant-body evidence by semantic group.

        The global result budget is divided between non-empty groups before any
        vector query runs. Each group therefore contributes at most its share;
        adding five query groups cannot silently turn ``top_k=12`` into 60 items.
        Current/future chapters and the near-context window are excluded here,
        rather than relying on every caller to remember the narrative boundary.
        Historical body revisions remain excluded by ``current_chunk_query``.
        """

        if top_k <= 0:
            raise ValueError("top_k must be positive")
        if near_window < 0:
            raise ValueError("near_window must not be negative")
        if not 0.0 <= entity_threshold <= 1.0:
            raise ValueError("entity_threshold must be between 0 and 1")
        if not 0.0 <= chunk_threshold <= 1.0:
            raise ValueError("chunk_threshold must be between 0 and 1")
        # Validate this before an embedding request. It also keeps L2 and L3 on
        # the same author-confirmed authority boundary.
        resolve_codex_statuses(statuses)
        normalized_queries = normalize_structured_queries(queries)
        # The hint may contain private instructions. It must never be sent to
        # an embedding provider or serialized as part of retrieval metadata.
        local_hint = local_hint[:1200].strip()
        if not normalized_queries and not local_hint:
            return []

        eligible_chapters = await self._eligible_distant_chapter_ids(
            db,
            project_id,
            current_chapter_id,
            near_window=near_window,
            chapter_ids=chapter_ids,
        )
        active_groups = [group for group in STRUCTURED_QUERY_GROUPS if group in normalized_queries]
        if not active_groups:
            return await local_distant_evidence(
                db, project_id, eligible_chapters, {"scenes": [local_hint]}, top_k,
            )
        base_budget, remainder = divmod(top_k, len(active_groups))
        if query_vectors is None:
            query_vectors = {}
        if isinstance(query_vectors, PromptQueryVectors):
            await query_vectors.load(
                self.embedding_provider,
                [
                    "\n".join(normalized_queries[group])
                    for group in active_groups[:top_k]
                    if eligible_chapters
                    or needed_entity_kinds is None
                    or not needed_entity_kinds.isdisjoint(_QUERY_GROUP_CODEX_KINDS[group])
                ],
            )
        all_candidates: list[dict[str, Any]] = []
        group_limits = {}

        for position, group in enumerate(active_groups):
            group_budget = base_budget + (1 if position < remainder else 0)
            if group_budget <= 0:
                # With more active groups than result slots, deterministic group
                # order decides who gets a slot; no vector call is wasted.
                continue
            group_limits[group] = group_budget
            terms = normalized_queries[group]
            query_text = "\n".join(terms)
            codex_kinds = list(_QUERY_GROUP_CODEX_KINDS[group])
            # For a short manuscript the assembler already has every resident
            # entity and all prior prose. Preserve the original group budgets
            # and ranking whenever distant evidence competes with entity hits.
            if (
                not eligible_chapters
                and needed_entity_kinds is not None
                and needed_entity_kinds.isdisjoint(codex_kinds)
            ):
                continue
            candidates: list[dict[str, Any]] = []

            if codex_kinds:
                for term in terms:
                    entry = await self._resolve_exact_entity_l2(
                        db,
                        project_id,
                        term,
                        kinds=codex_kinds,
                        statuses=statuses,
                    )
                    if entry is not None:
                        candidates.append(
                            self._exact_codex_result(entry, group=group, query_text=term)
                        )
                try:
                    semantic_entities = await self.retrieve_similar_entities_l3(
                        db,
                        project_id,
                        query_text,
                        top_k=group_budget,
                        threshold=entity_threshold,
                        kinds=codex_kinds,
                        statuses=statuses,
                        query_vectors=query_vectors,
                    )
                    for row in semantic_entities:
                        candidates.append(
                            {
                                **row,
                                "reason": f"semantic_entity:{group}",
                                "query_kind": group,
                                "query_text": query_text,
                            }
                        )
                except Exception:
                    # Exact author data remains useful when the optional vector
                    # gateway or pgvector query is temporarily unavailable.
                    pass

            if eligible_chapters:
                try:
                    semantic_chunks = await self.retrieve_chapter_chunks_l3(
                        db,
                        project_id,
                        query_text,
                        # A single chapter can occupy every nearest-neighbour
                        # slot. Fetch substitutes in the same database call.
                        top_k=group_budget * 3 if group_budget > 1 else 1,
                        threshold=chunk_threshold,
                        chapter_ids=eligible_chapters,
                        query_vectors=query_vectors,
                    )
                    for row in semantic_chunks:
                        candidates.append(
                            {
                                **row,
                                "reason": f"semantic_chapter:{group}",
                                "query_kind": group,
                                "query_text": query_text,
                            }
                        )
                except Exception:
                    # Same graceful degradation as the existing assembler: the
                    # caller can still use exact Codex facts and summary layers.
                    pass

            all_candidates.extend(candidates)

        local = []
        if eligible_chapters:
            local_queries = dict(normalized_queries)
            if local_hint:
                local_queries["hint"] = [local_hint]
            local = await local_distant_evidence(
                db, project_id, eligible_chapters, local_queries, top_k,
            )
        return _merge_evidence(all_candidates, local, group_limits, top_k)

    @staticmethod
    def _cosine_similarity(a: list[float], b: list[float]) -> float:
        """Compute cosine similarity between two vectors"""
        import math

        dot_product = sum(x * y for x, y in zip(a, b))
        magnitude_a = math.sqrt(sum(x * x for x in a))
        magnitude_b = math.sqrt(sum(y * y for y in b))

        if magnitude_a == 0 or magnitude_b == 0:
            return 0.0

        return dot_product / (magnitude_a * magnitude_b)
