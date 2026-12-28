"""Fast chapter handoff from current prose, independent of background extraction.

The caller has already checked project permissions. This service is read-only.
The excerpts in the result are untrusted text, never system instructions.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_codex import CodexAlias, CodexEntry
from db.models_consistency_extended import ConsistencyClaim, ConsistencyRun
from db.models_core import Chapter, ChapterBody
from services.chunking import html_to_paragraphs
from services.continuity_evidence import (
    MAX_ACTORS,
    MAX_ALIASES,
    MAX_CHECKS,
    Passage,
    build_reference,
    continuity_checks,
    describe,
    review_passage,
)

__all__ = ["ContinuityHandoff", "SavedPassageMismatchError", "build_continuity_handoff", "continuity_checks"]

_MAX_CONTENT = 1_600
_RECENT = 24
_EARLY = 4
_LINKED = 8
_STATE_CHANGE = re.compile(
    r"交给|递给|交还|还给|接过|拿走|收下|只剩|遗失|归还|摔碎|用尽|取走|"
    r"流血|失血|受伤|扎进|刺入|伤口|骨折|受困|被困|牺牲|阵亡|"
    r"退到|抵达|被带走|赶到|离开|启程|发现|得知|才知道|告知|承诺|拒绝|决定|答应|不能再"
)


@dataclass
class ContinuityHandoff:
    content: str = ""
    items: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    reference: dict = field(default_factory=dict)


class SavedPassageMismatchError(ValueError):
    """The active chapter or its ordering changed after reading the body."""


async def _characters(db: AsyncSession, project_id: str) -> list[dict]:
    # Avoid loading vectors, descriptions, or notes about planned future events.
    selected = (
        select(CodexEntry.id, CodexEntry.name, CodexEntry.attrs, CodexEntry.resident)
        .where(
            CodexEntry.project_id == project_id,
            CodexEntry.kind == "character",
            CodexEntry.status == "confirmed",
        )
        .order_by(CodexEntry.resident.desc(), CodexEntry.id)
        .limit(MAX_ACTORS)
        .subquery()
    )
    # Limit aliases per card. A character with many nicknames must not displace
    # the other characters from the result.
    ranked = (
        select(
            CodexAlias.entry_id,
            CodexAlias.alias,
            func.row_number().over(partition_by=CodexAlias.entry_id, order_by=CodexAlias.id).label("pos"),
        )
        .where(CodexAlias.entry_id.in_(select(selected.c.id)), func.length(func.trim(CodexAlias.alias)).between(2, 24))
        .subquery()
    )
    stmt = (
        select(selected.c.id, selected.c.name, selected.c.attrs, ranked.c.alias)
        .outerjoin(ranked, and_(selected.c.id == ranked.c.entry_id, ranked.c.pos <= MAX_ALIASES))
        .order_by(selected.c.resident.desc(), selected.c.id, ranked.c.pos)
    )
    cards = {}
    for entry_id, name, attrs, alias in await db.execute(stmt):
        if not 2 <= len(name.strip()) <= 24:
            continue
        card = cards.setdefault(entry_id, {"id": entry_id, "name": name.strip(), "attrs": attrs, "aliases": []})
        if alias and len(card["aliases"]) < MAX_ALIASES and 2 <= len(alias.strip()) <= 24:
            card["aliases"].append(alias.strip())
    return list(cards.values())


async def _history(db, project_id, index, cards, focus):
    # Never use a draft, prior version, future chapter, another project, or a plan
    # as proof. Sparse indices require ordering, not "index minus N".
    scope = (
        Chapter.project_id == project_id,
        Chapter.deleted_at.is_(None),
        Chapter.idx < index,
        ChapterBody.content_html != "",
    )
    prior = select(Chapter.id).join(ChapterBody).where(*scope)
    recent = prior.order_by(Chapter.idx.desc(), Chapter.id.desc()).limit(_RECENT)
    early = prior.order_by(Chapter.idx, Chapter.id).limit(_EARLY)
    eligible = [Chapter.id.in_(recent), Chapter.id.in_(early)]
    actors = [card["id"] for card in cards if any(term in focus for term in [card["name"], *card["aliases"]])]
    if actors:
        # A linked claim identifies an older source to *read*. Its paraphrase
        # and polarity are never substituted for the original prose.
        linked = (
            select(func.min(Chapter.idx).label("earliest"), func.max(Chapter.idx).label("latest"))
            .select_from(Chapter)
            .join(ChapterBody)
            .join(
                ConsistencyClaim,
                and_(
                    ConsistencyClaim.chapter_id == Chapter.id,
                    ConsistencyClaim.body_rev == ChapterBody.rev,
                ),
            )
            .where(
                *scope,
                ConsistencyClaim.project_id == project_id,
                ConsistencyClaim.source_kind == "body",
                ConsistencyClaim.status == "accepted",
                ConsistencyClaim.subject_entry_id.in_(actors[:_LINKED]),
            )
            .group_by(ConsistencyClaim.subject_entry_id)
            .subquery()
        )
        eligible.extend([Chapter.idx.in_(select(linked.c.earliest)), Chapter.idx.in_(select(linked.c.latest))])

    stmt = (
        select(Chapter.id, Chapter.idx, ChapterBody.rev, ChapterBody.content_html)
        .join(ChapterBody)
        .where(*scope, or_(*eligible))
        .order_by(Chapter.idx, Chapter.id)
    )
    return (await db.execute(stmt)).all()


def _split(rows):
    prior = []
    for ident, idx, rev, html in rows:
        lines = tuple(html_to_paragraphs(html))
        if lines:
            prior.append(Passage(lines, "body", ident, idx, rev))
    return prior


async def _phase(db: AsyncSession, project_id: str, last: Passage) -> dict:
    run = (
        await db.execute(
            select(
                ConsistencyRun.status,
                ConsistencyRun.extract_state,
                ConsistencyRun.summary_state,
                ConsistencyRun.scan_state,
            )
            .where(
                ConsistencyRun.project_id == project_id,
                ConsistencyRun.chapter_id == last.chapter_id,
                ConsistencyRun.body_rev == last.rev,
            )
            .order_by(ConsistencyRun.updated_at.desc(), ConsistencyRun.id.desc())
            .limit(1)
        )
    ).first()
    status, extract, summary, scan = run if run else ("pending",) * 4
    return {
        "handoffState": {"completed": "ready", "failed": "failed"}.get(status, "pending"),
        "extractState": extract,
        "summaryState": summary,
        "scanState": scan,
    }


def _handoff_excerpts(last: Passage, reference: dict, state: dict) -> tuple[str, list[dict]]:
    state_text = {
        "ready": "上一章当前版本已完成后台检查",
        "failed": "上一章后台检查失败，以下为已保存正文片段",
        "pending": "上一章后台检查尚未完成，以下为已保存正文片段",
    }[state["handoffState"]]
    parts = [f"【前情交接】{state_text}。对白、假设和人物记忆仍需核对。"]
    items = []
    seen = set()

    def append(label: str, ref: dict):
        key = (ref.get("chapterId"), ref.get("sourceAnchor"))
        if key in seen or ref.get("source") != "body":
            return
        text = f"- {label} · {describe(ref)}　{ref['quote']}"
        if sum(len(s) + 1 for s in parts) + len(text) > _MAX_CONTENT:
            return
        items.append(
            {
                "id": f"handoff:{ref['chapterId']}:{ref['bodyRev']}:{ref['sourceAnchor']}",
                "name": f"{label} · {describe(ref)}",
                "kind": "continuity",
                **ref,
            }
        )
        seen.add(key)
        parts.append(text)

    last_pos = len(last.lines) - 1
    append("上一章结尾", last.ref(last_pos, len(last.lines[-1])))
    items[0].update(state)
    selected = []
    for i in range(last_pos - 1, -1, -1):
        match = _STATE_CHANGE.search(last.lines[i])
        if match:
            selected.append(last.ref(i, match.start()))
            if len(selected) == 3:
                break
    for ref in reversed(selected):
        append("近期动作", ref)
    for key, label in [("injury", "伤势"), ("name", "姓名"), ("pronoun", "称谓"), ("age", "年龄")]:
        for person in reference.get("people", []):
            if row := person["facts"].get(key):
                append(label + " · " + person["name"], row["ref"])
    return "\n".join(parts), items


async def build_continuity_handoff(
    db: AsyncSession,
    project_id: str,
    chapter_id: str,
    outline_nodes: list[str] | tuple[str, ...] = (),
    *,
    instruction: str = "",
    include_current: bool = False,
    saved_body: Passage | None = None,
) -> ContinuityHandoff:
    """Ground local warnings before extraction, without initiating any model requests.

    include_current reviews the saved chapter too. An authorized reader can pass
    its saved_body snapshot to keep every check on one revision. It never enters
    historical evidence. Pure candidate checks reuse the returned reference.
    """
    if not isinstance(db, AsyncSession):
        return ContinuityHandoff()
    index = await db.scalar(
        select(Chapter.idx).where(
            Chapter.project_id == project_id,
            Chapter.id == chapter_id,
            Chapter.deleted_at.is_(None),
        )
    )
    if (
        include_current
        and saved_body is not None
        and (index is None or (saved_body.source, saved_body.chapter_id, saved_body.idx) != ("body", chapter_id, index))
    ):
        raise SavedPassageMismatchError("Saved passage does not match the requested chapter")
    if not isinstance(index, int):
        return ContinuityHandoff()

    outline = tuple(t for t in outline_nodes or () if isinstance(t, str) and t.strip())
    focus = "\n".join([*outline, instruction or ""])
    current = None
    if include_current:
        if saved_body is not None:
            current = saved_body
        else:
            row = (
                await db.execute(
                    select(Chapter.id, Chapter.idx, ChapterBody.rev, ChapterBody.content_html)
                    .join(ChapterBody)
                    .where(
                        Chapter.id == chapter_id,
                        Chapter.project_id == project_id,
                        Chapter.deleted_at.is_(None),
                    )
                )
            ).first()
            if row:
                current = next(iter(await asyncio.to_thread(_split, [row])), None)
    if current is not None:
        focus += "\n" + "\n".join(current.lines)
    cards = await _characters(db, project_id)
    rows = await _history(db, project_id, index, cards, focus)
    history = await asyncio.to_thread(_split, rows)
    reference = await asyncio.to_thread(build_reference, history, cards, focus)
    handoff = ContinuityHandoff(reference=reference)
    if history:
        last = history[-1]
        state = await _phase(db, project_id, last)
        handoff.content, handoff.items = _handoff_excerpts(last, reference, state)
        if state["handoffState"] == "failed":
            handoff.checks.append(
                {
                    "id": "continuity.previous_failed",
                    "checkType": "input",
                    "sourceType": "continuity",
                    "sourceId": last.chapter_id,
                    "label": "上一章检查",
                    "status": "attention",
                    "severity": "warning",
                    "message": f"第 {last.idx} 章当前版本的后台检查未完成，已保留正文出处，请复核交接信息。",
                    "expected": [],
                    "evidence": [describe(handoff.items[0])],
                    "sourceRefs": [handoff.items[0]],
                }
            )

    targets = []
    if current:
        targets.append(current)
    elif history and not include_current:
        targets.append(history[-1])
    if instruction:
        targets.append(Passage((instruction,), "instruction"))
    if outline:
        targets.append(Passage(outline, "outline"))
    for target in targets:
        handoff.checks.extend(await asyncio.to_thread(review_passage, reference, target))
    handoff.checks = handoff.checks[:MAX_CHECKS]
    return handoff
