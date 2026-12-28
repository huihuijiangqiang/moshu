"""Run the legacy volume repair against a separate PostgreSQL schema."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select

from db.models_core import Chapter, ChapterBody, Volume
from tests.integration.conftest import requires_postgres

pytestmark = [pytest.mark.postgres, requires_postgres]


def _repair(conn):
    path = Path(__file__).parents[2] / "alembic" / "versions" / "048_restore_chapter_volumes.py"
    spec = importlib.util.spec_from_file_location("restore_chapter_volumes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(conn)):
        module.upgrade()


async def test_repair_preserves_text_order_and_valid_links_across_books(
    pg_session, make_user, make_project, make_chapter,
):
    db = pg_session
    db.add(make_user("writer"))
    await db.flush()
    for key in ("empty", "legacy", "mixed", "intact", "max"):
        db.add(make_project(key, owner_id="writer"))
    await db.flush()
    for key in ("mixed", "intact"):
        db.add(Volume(id=key, title=key, project_id=key, idx=1024))
    for i in range(100):
        db.add(Volume(id=f"v{i}", title=f"卷{i}", project_id="max", idx=i))
    removed = datetime.now(UTC)
    db.add(Volume(id="deleted", project_id="mixed", idx=1025, title="已删除", deleted_at=removed))
    await db.flush()
    db.add_all([
        make_chapter("first", "legacy", idx=11),
        make_chapter("second", "legacy", idx=25),
        make_chapter("trashed", "legacy", idx=27, deleted_at=removed),
        make_chapter("missing", "mixed", idx=17, volume_id="deleted"),
        make_chapter("other", "mixed", idx=23, volume_id="intact"),
        make_chapter("valid", "mixed", idx=39, volume_id="mixed"),
        make_chapter("full", "max", idx=1),
        make_chapter("original", "intact", idx=2, volume_id="intact"),
    ])
    await db.flush()
    db.add(ChapterBody(chapter_id="first", rev=7, content_html="<p>归航</p>", content_json={"type": "doc"}))
    await db.flush()
    conn = await db.connection()
    for _ in range(2):
        await conn.run_sync(_repair)
        volumes = (await db.scalars(select(Volume).where(Volume.deleted_at.is_(None)))).all()
        assert len(volumes) == 105
        mapping = {row.id: row.project_id for row in volumes}
        assert "empty" in mapping.values()
        rows = {key: (idx, volume) for key, idx, volume in (
            await db.execute(select(Chapter.id, Chapter.idx, Chapter.volume_id))
        ).all()}
        assert rows["first"][1] == rows["second"][1]
        assert mapping[rows["first"][1]] == "legacy"
        assert (rows["first"][0], rows["second"][0]) == (11, 25)
        assert rows["trashed"][1] is None
        assert rows["missing"][1] == rows["other"][1] != "mixed"
        assert mapping[rows["missing"][1]] == "mixed"
        assert rows["valid"][1] == "mixed" and rows["original"][1] == "intact"
        assert rows["full"][1] == "v99"
        body = await db.get(ChapterBody, "first", populate_existing=True)
        assert (body.rev, body.content_html) == (7, "<p>归航</p>")
