"""Two editors reading the same fresh manuscript cannot silently overwrite one another."""

import asyncio

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.manuscript_review import OutlineDecisionUpdate, decide_outline_node
from db.models_core import ChapterBody, User
from db.models_org import Org, OrgMember
from db.models_review import ChapterOutlineReview
from services.outline_review import outline_review_basis
from tests.integration.conftest import requires_postgres

pytestmark = [pytest.mark.postgres, requires_postgres]


async def test_simultaneous_first_decisions_preserve_the_winner(
    pg_engine, pg_session, make_user, make_chapter, make_project,
):
    engine, schema = pg_engine
    db = pg_session
    nodes = ["她卖掉船票。"]
    db.add_all([make_user("owner"), make_user("editor"), Org(id="org", name="编辑部")])
    await db.flush()
    db.add_all([make_project("project", owner_id="owner", org_id="org"),
                OrgMember(org_id="org", user_id="editor", role="editor")])
    await db.flush()
    db.add(make_chapter("chapter", project_id="project", outline=nodes))
    await db.flush()
    db.add(ChapterBody(chapter_id="chapter", rev=1, content_html="<p>只有一张船票。</p>", content_json={}))
    await db.commit()
    ready = asyncio.Barrier(2)

    async def decide(user_id, decision):
        async with engine.connect() as connection:
            await connection.execute(text(f'SET search_path TO "{schema}", public'))
            await connection.execute(text("SET lock_timeout = '5s'"))
            await connection.commit()
            async with AsyncSession(connection, expire_on_commit=False) as session:
                user = await session.get(User, user_id)
                await asyncio.wait_for(ready.wait(), timeout=8)
                try:
                    return await decide_outline_node(
                        "chapter", OutlineDecisionUpdate(basis=outline_review_basis(1, 0, nodes),
                                                        base_version=0, order=1, decision=decision),
                        Response(), user, session,
                    )
                except HTTPException as error:
                    assert error.status_code == 409
                    return None

    results = await asyncio.gather(decide("owner", "missing"), decide("editor", "fulfilled"))
    winner, = (result for result in results if result)
    await db.execute(text(f'SET search_path TO "{schema}", public'))
    row = await db.get(ChapterOutlineReview, "chapter")
    assert row.version == winner.version == 1
    assert row.decisions == winner.items
