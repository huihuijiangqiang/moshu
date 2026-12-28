"""Local phrase matches for older chapters when interactive embedding is unavailable."""

import asyncio
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from db.models_chapter_chunks import ChapterChunk
from db.models_core import Chapter
from services.chapter_chunks import current_prose_query


def _terms(queries: Mapping[str, list[str]]) -> dict[str, int]:
    """Prefer specific names. Overlapping trigrams also work for unspaced prose."""
    terms: dict[str, int] = {}
    for group in ("characters", "locations", "items", "foreshadows", "scenes"):
        for node in queries.get(group, [])[:12]:
            for word in re.findall(r"[\u3400-\u9fff]{2,}|[a-zA-Z0-9_-]{3,}", node[:600].casefold()):
                if len(word) <= 10 and (len(word) >= 3 or group != "scenes" or node == word):
                    terms.setdefault(word, 4 if group in ("characters", "locations", "items") else 2)
                if len(word) > 3:
                    for offset in range(len(word) - 2):
                        terms.setdefault(word[offset:offset + 3], 1)
                        if len(terms) >= 160:
                            return terms
    return terms


def _rank(rows, terms: dict[str, int], limit: int) -> list[dict[str, Any]]:
    # Frequency is measured only inside this project's eligible current versions.
    matched = []
    counts: Counter[str] = Counter()
    for row in rows:
        text = unicodedata.normalize("NFKC", row.content_text).casefold()
        hits = [term for term in terms if term in text]
        if hits:
            counts.update(hits)
            matched.append((row, hits))
    weights = {
        term: weight * math.log1p(len(rows) / (counts[term] + 1))
        for term, weight in terms.items()
    }
    ranked = sorted(matched, key=lambda pair: sum(weights[t] for t in pair[1]), reverse=True)
    selected: list[dict[str, Any]] = []
    per_chapter: Counter[str] = Counter()
    seen: set[str] = set()
    for row, hits in ranked:
        if row.content_hash in seen or per_chapter[row.chapter_id] >= 2:
            continue
        # A single common fragment such as "的时候" is not enough.
        if len(hits) == 1 and terms[hits[0]] == 1:
            continue
        seen.add(row.content_hash)
        per_chapter[row.chapter_id] += 1
        selected.append({
            "chunk_id": row.id, "chapter_id": row.chapter_id, "chapter_index": row.chapter_index,
            "body_rev": row.body_rev, "content_text": row.content_text, "content_hash": row.content_hash,
            "kind": "chapter_chunk", "source": "local_phrase", "reason": "local_phrase",
        })
        if len(selected) >= limit:
            break
    return selected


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
            ChapterChunk.body_rev, ChapterChunk.content_hash, Chapter.idx.label("chapter_index"),
        )
        .order_by(Chapter.idx.desc(), ChapterChunk.chunk_index.desc())
    )
    rows = (await db.execute(statement)).all()
    return await asyncio.to_thread(_rank, rows, terms, min(limit, 8))
