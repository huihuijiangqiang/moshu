from datetime import UTC, datetime, timedelta

from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyRun
from db.models_core import ChapterBody, Volume
from db.models_embedding import CodexEmbeddingJob
from db.models_org import ChapterAssignment, Org, OrgMember
from db.models_usage import GenerationDraft


async def test_task_overview_aggregates_visible_records_and_retry_actions(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers
):
    user = make_user("task_user")
    other = make_user("hidden_user")
    async_db_session.add_all([user, other])
    await async_db_session.flush()
    project = make_project("task_project", owner_id=user.id, title="我的长篇")
    hidden = make_project("hidden_project", owner_id=other.id, title="不可见作品")
    async_db_session.add_all([project, hidden])
    await async_db_session.flush()
    chapter = make_chapter("task_chapter", project_id=project.id, idx=1024, title="第一章")
    hidden_chapter = make_chapter("hidden_chapter", project_id=hidden.id)
    async_db_session.add_all([chapter, hidden_chapter])
    await async_db_session.flush()
    now = datetime.now(UTC)
    async_db_session.add_all(
        [
            ChapterBody(chapter_id=chapter.id, rev=1, content_html="<p>正文</p>", content_json={}),
            GenerationDraft(
                id="draft_failed",
                user_id=user.id,
                project_id=project.id,
                chapter_id=chapter.id,
                kind="chapter",
                status="failed",
                content_text="已生成的一段正文",
                generated_words=300,
                request_summary={"targetWords": 1000, "model": "advanced"},
                error_code="stream_interrupted",
                created_at=now - timedelta(minutes=3),
                updated_at=now - timedelta(minutes=2),
            ),
            GenerationDraft(
                id="draft_hidden",
                user_id=other.id,
                project_id=hidden.id,
                chapter_id=hidden_chapter.id,
                kind="chapter",
                status="streaming",
                content_text="hidden",
                generated_words=1,
                request_summary={"targetWords": 1000},
            ),
            ConsistencyRun(
                id=7,
                project_id=project.id,
                chapter_id=chapter.id,
                body_rev=1,
                pipeline_version="1.0.0",
                status="failed",
                extract_state="succeeded",
                summary_state="failed",
                scan_state="succeeded",
                trigger="manual_scan",
                error_code="provider_error",
                error_detail="authorization: Bearer sk-secret-key",
                created_at=now - timedelta(minutes=4),
                updated_at=now - timedelta(minutes=1),
            ),
            CodexEmbeddingJob(
                project_id=project.id,
                status="dead_letter",
                attempts=5,
                embedded_count=2,
                remaining_count=3,
                error_code="EmbeddingProviderError",
                last_error="embedding unavailable",
                created_at=now - timedelta(minutes=5),
                updated_at=now - timedelta(minutes=4),
            ),
            OutboxEvent(
                id=11,
                topic="consistency.manual_scan",
                aggregate_id=chapter.id,
                aggregate_rev=1,
                payload={"project_id": project.id, "chapter_id": chapter.id, "body_rev": 1},
                status="failed",
                attempts=1,
                available_at=now,
                last_error="worker unavailable",
                created_at=now - timedelta(minutes=6),
                updated_at=now - timedelta(minutes=5),
            ),
        ]
    )
    await async_db_session.commit()

    response = await app_client.get("/tasks/overview?limit=20", headers=auth_headers(user.id))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["counts"]["total"] == 4
    assert all(item["project_id"] == project.id for item in payload["items"])
    by_kind = {item["kind"]: item for item in payload["items"]}
    assert by_kind["generation"]["state"] == "failed"
    assert by_kind["generation"]["open_path"] == "/projects/task_project/write?chapter=task_chapter&draft=draft_failed"
    assert by_kind["generation"]["retry"]["path"] == "/generate/drafts/draft_failed/continue"
    assert by_kind["consistency"]["retry"]["path"] == "/consistency/scan"
    assert "sk-secret-key" not in (by_kind["consistency"]["error_detail"] or "")
    assert by_kind["embedding"]["retry"]["path"] == "/codex/task_project/embedding-backfill"
    assert by_kind["consistency"]["retry"]["body"]["retry_failed_only"]
    assert by_kind["consistency"]["chapter_index"] == 1
    assert by_kind["outbox"]["retry"]["path"] == "/consistency/scan"


async def test_task_overview_requires_authentication(app_client):
    response = await app_client.get("/tasks/overview")
    assert response.status_code == 401


async def test_task_links_respect_assignments_and_draft_state(
    app_client, async_db_session, seed_project, make_user, auth_headers,
):
    db = async_db_session
    db.add_all([Org(id="team", name="共同写作"), make_user("writer"), make_user("reader")])
    await db.flush()
    await seed_project(org_id="team")
    db.add_all([
        OrgMember(org_id="team", user_id="writer", role="writer"),
        OrgMember(org_id="team", user_id="reader", role="viewer"),
        ChapterAssignment(chapter_id="ch_a", assigned_by="user_a", assigned_to="user_a"),
    ])
    for status in ("ready", "accepted", "failed", "rejected"):
        db.add(GenerationDraft(
            id=f"d_{status}", kind="chapter", chapter_id="ch_a", project_id="proj_a",
            user_id="user_a", status=status, content_text="私有片段", generated_words=4,
        ))
    await db.commit()
    for user in ("user_a", "reader", "writer"):
        response = await app_client.get("/tasks/overview?kind=generation", headers=auth_headers(user))
        assert response.status_code == 200 and "私有片段" not in response.text
        rows = response.json()["items"]
        assert len(rows) == 4
        for item in rows:
            status = item["source_status"]
            readable = user == "user_a" and status in ("ready", "failed")
            assert ("&draft=" in item["open_path"]) == readable
            assert bool(item["retry"]) == (readable and status == "failed")
        pending = await app_client.get("/tasks/overview?state=review", headers=auth_headers(user))
        assert pending.json()["counts"]["review"] == (1 if user == "user_a" else 0)
        expected = ["generation:d_ready"] if user == "user_a" else []
        assert [row["id"] for row in pending.json()["items"]] == expected


async def test_full_counts_search_pagination_and_team_retries(
    app_client, async_db_session, make_user, make_project, make_chapter, make_run, auth_headers
):
    db = async_db_session
    db.add_all([make_user("owner"), make_user("reader"), make_user("stranger"),
                Org(id="team", name="共同写作")])
    await db.flush()
    db.add_all([
        OrgMember(org_id="team", user_id="reader", role="viewer"),
        make_project("book", owner_id="owner", org_id="team", title="最后一封信"),
        make_project("other", owner_id="stranger", title="他人的书"),
    ])
    await db.flush()
    db.add_all([
        Volume(id="vol2", project_id="book", title="下卷", idx=2048),
        Volume(id="vol1", project_id="book", title="上卷", idx=1024),
    ])
    await db.flush()
    now = datetime.now(UTC)
    db.add_all([
        make_chapter("a", project_id="book", idx=4096, title="出发", volume_id="vol1"),
        make_chapter("b", project_id="book", idx=1024, title="抵达", volume_id="vol2"),
        make_chapter("c", project_id="book", deleted_at=now),
    ])
    await db.flush()
    db.add_all([
        ChapterBody(chapter_id="a", rev=2, content_html="<p>正文</p>", content_json={}),
        make_run(id=1, project_id="book", chapter_id="a", body_rev=1, status="failed"),
        make_run(id=2, project_id="book", chapter_id="a", body_rev=2, status="failed",
                 updated_at=now - timedelta(days=2), error_detail="HTTP 503 https://provider.invalid"),
        make_run(id=3, project_id="book", chapter_id="c", body_rev=1, status="failed"),
    ])
    for i in range(35):
        db.add(OutboxEvent(
            id=i + 1, topic="chapter.chunk_embedding_requested", aggregate_id=f"chapter-{i}",
            aggregate_rev=1, status="failed" if i == 0 else "sent", available_at=now,
            payload={"project_id": "book" if i < 9 else "other", "chapter_id": "b" if i < 9 else "foreign"},
            updated_at=now if i < 9 else now + timedelta(days=1),
        ))
    await db.commit()

    async def load(uid="owner", **params):
        response = await app_client.get("/tasks/overview", params=params, headers=auth_headers(uid))
        assert response.status_code == 200, response.text
        return response.json()

    first = await load(limit=2)
    assert first["counts"] == dict(total=11, cancelled=1, succeeded=8, failed=2, running=0, queued=0, review=0)
    assert first["total_matching"] == 11 and first["has_more"]
    rows = []
    for offset in range(0, 11, 2):
        page = await load(limit=2, offset=offset)
        rows += [item["id"] for item in page["items"]]
        assert page["has_more"] == (offset < 10)
    assert len(set(rows)) == len(rows) == 11
    assert rows[-1] == "consistency:2"
    for query in ["第 1 章", "1", "出发", "一封信 第1章"]:
        found = await load(q=query, state="failed", kind="consistency", limit=1)
        assert found["counts"]["total"] == 2
        assert found["total_matching"] == 1 and not found["has_more"]
        assert found["items"][0]["id"] == "consistency:2"
        assert "provider.invalid" not in found["items"][0]["error_detail"]
    assert (await load(q="%"))["counts"]["total"] == 0
    assert (await load(q="他人的书"))["items"] == []
    old = (await load(q="1", state="finished"))["items"][0]
    assert old["state"] == "cancelled" and old["retry"] is None
    failed = (await load(state="failed", q="第2章"))["items"]
    assert len(failed) == 1 and failed[0]["retry"]["path"] == "/chapters/b/chunks/reindex"
    reader = await load("reader", state="failed")
    assert reader["total_matching"] == 2 and all(item["retry"] is None for item in reader["items"])
    assert (await load(kind="embedding"))["counts"]["total"] == 0
