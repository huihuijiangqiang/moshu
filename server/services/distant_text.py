"""Literal clues in older prose, independent of embedding availability."""

import asyncio
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from itertools import zip_longest
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from db.models_chapter_chunks import ChapterChunk
from db.models_core import Chapter
from services.chapter_chunks import current_prose_query

_WORD = re.compile(r"[\u3400-\u9fff]{2,}|[a-z0-9_-]{3,}")
_COMMON = re.compile(r"[的了着过是啊吗地得我你他她它们这那也就把在又和与而不一]")
_MAX_TERMS = 320


def _node_terms(node: str, named: bool):
    """Prefer whole names, then overlapping phrases for unsegmented prose."""
    words = _WORD.findall(unicodedata.normalize("NFKC", node[:1200]).casefold())
    for word in words:
        if len(word) <= 24 and (named or len(word) >= 3 or not _COMMON.search(word)):
            yield word, 6 if named else 3
    # Cover both ends even when a description has no punctuation.
    for word in words:
        if len(word) > 3 and not word.isascii():
            yield word[:3], 2
            yield word[-3:], 2
    for word in words:
        if word.isascii():
            continue
        for offset in range(len(word) - 1):
            if offset + 3 <= len(word):
                yield word[offset:offset + 3], 2
            pair = word[offset:offset + 2]
            if not _COMMON.search(pair):
                yield pair, 1


def _terms(queries: Mapping[str, list[str]]) -> dict[str, int]:
    """Share the bounded literal search across nodes, including the last scene."""
    generators = []
    seen = set()
    for group in ("characters", "locations", "items", "foreshadows", "hint", "scenes"):
        for node in queries.get(group, [])[:12]:
            if node not in seen:
                seen.add(node)
                generators.append(_node_terms(node, group in ("characters", "locations", "items")))
    terms: dict[str, int] = {}
    for batch in zip_longest(*generators):
        for item in batch:
            if item is None:
                continue
            term, weight = item
            terms[term] = max(weight, terms.get(term, 0))
            if len(terms) >= _MAX_TERMS:
                return terms
    return terms


def _rank(rows, terms: dict[str, int], limit: int) -> list[dict[str, Any]]:
    # A long chapter split into many overlapping chunks is still one document.
    matched = []
    documents: dict[str, set[str]] = {}
    for row in rows:
        text = unicodedata.normalize("NFKC", row.content_text).casefold()
        hits = [term for term in terms if term in text]
        documents.setdefault(row.chapter_id, set()).update(hits)
        if hits:
            matched.append((row, hits))
    counts = Counter(term for terms_hit in documents.values() for term in terms_hit)
    weights = {
        term: weight * math.log((len(documents) + 1) / (counts[term] + 0.5))
        for term, weight in terms.items()
    }
    ranked = sorted(matched, key=lambda pair: sum(weights[t] for t in pair[1]), reverse=True)
    selected: list[dict[str, Any]] = []
    secondary: list[dict[str, Any]] = []
    per_chapter: Counter[str] = Counter()
    seen: set[str] = set()
    for row, hits in ranked:
        if row.content_hash in seen or per_chapter[row.chapter_id] >= 2:
            continue
        # A single common fragment such as "的时候" is not enough.
        if sum(terms[term] for term in hits) < 3:
            continue
        seen.add(row.content_hash)
        per_chapter[row.chapter_id] += 1
        # Two neighbouring chunks may both contain the same overlapping clue.
        # Prefer another chapter before offering the second perspective.
        target = selected if per_chapter[row.chapter_id] == 1 else secondary
        target.append({
            "chunk_id": row.id, "chapter_id": row.chapter_id, "chapter_index": row.chapter_index,
            "body_rev": row.body_rev, "content_text": row.content_text, "content_hash": row.content_hash,
            "chunk_index": row.chunk_index, "paragraph_start": row.paragraph_start,
            "paragraph_end": row.paragraph_end,
            "kind": "chapter_chunk", "source": "local_phrase", "reason": "local_phrase",
        })
        if len(selected) >= limit:
            break
    return [*selected, *secondary][:limit]


async def local_distant_evidence(
    db: AsyncSession,
    project_id: str,
    chapter_ids: list[str],
    queries: Mapping[str, list[str]],
    limit: int,
) -> list[dict[str, Any]]:
    """Read prose only. Never load embeddings or offer matches as confirmed facts."""
    terms = _terms(queries)
    if not chapter_ids or not terms or limit <= 0:
        return []
    statement = (
        current_prose_query(project_id=project_id, chapter_ids=chapter_ids)
        .with_only_columns(
            ChapterChunk.id, ChapterChunk.chapter_id, ChapterChunk.content_text,
            ChapterChunk.chunk_index, ChapterChunk.paragraph_start, ChapterChunk.paragraph_end,
            ChapterChunk.body_rev, ChapterChunk.content_hash, Chapter.idx.label("chapter_index"),
        )
        .order_by(Chapter.idx.desc(), ChapterChunk.chunk_index.desc())
    )
    rows = (await db.execute(statement)).all()
    return await asyncio.to_thread(_rank, rows, terms, min(limit, 8))
