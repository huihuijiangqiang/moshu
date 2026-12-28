from sqlalchemy import select

from db.models_codex import CodexEntry
from db.models_consistency import OutboxEvent
from db.models_consistency_extended import ConsistencyRun
from db.models_core import ChapterBody
from services.consistency import PIPELINE_VERSION


async def test_relink_is_scoped_to_author_current_accepted_evidence(
    app_client, async_db_session, auth_headers, seed_project, make_claim
):
    db = async_db_session
    await seed_project()
    await seed_project(user_id="user_b", project_id="proj_b", chapter_ids=("ch_b",))
    db.add_all([
        CodexEntry(id="pilot", project_id="proj_a", name="叶子", kind="character", description="驾驶员"),
        CodexEntry(id="bay", project_id="proj_a", name="汐湾", kind="location", description="港口"),
        CodexEntry(id="pending", project_id="proj_a", name="沈青", kind="character", status="pending", description="新成员"),
        CodexEntry(id="outside", project_id="proj_b", name="季霜", kind="character", description="局外人"),
        ChapterBody(chapter_id="ch_a", content_html="<p>叶子在汐湾。</p>", content_json={}, rev=2),
        ConsistencyRun(
            project_id="proj_a", chapter_id="ch_a", body_rev=2, pipeline_version=PIPELINE_VERSION,
            status="completed", trigger="manual_scan", extract_state="succeeded",
            summary_state="succeeded", scan_state="succeeded",
        ),
    ])
    await db.flush()

    def claim(fp, name="叶子", **kw):
        return make_claim(project_id="proj_a", chapter_id="ch_a", subject_text=name,
                          fingerprint=fp, body_rev=kw.pop("body_rev", 2), **kw)

    matched = claim("both", object_type="location", object_value="汐湾")
    kept = claim("pinned", subject_entry_id="bay")
    untouched = [
        claim("past", body_rev=1), claim("old", status="superseded"),
        claim("denied", status="rejected"), claim("pending", "沈青"), claim("unknown", "季霜"),
    ]
    db.add_all([matched, kept, *untouched])
    await db.commit()
    path = "/consistency/projects/proj_a/codex/relink"
    denied = await app_client.post(path, headers=auth_headers("user_b"))
    assert denied.status_code == 403
    assert matched.subject_entry_id is None
    result = await app_client.post(path, headers=auth_headers("user_a"))
    assert result.status_code == 200
    assert result.json() == {
        "claims_examined": 3, "claims_changed": 1, "subjects_linked": 1,
        "objects_linked": 1, "chapters_changed": 1, "rescans_queued": 1,
    }
    assert matched.subject_entry_id == "pilot" and matched.object_entry_id == "bay"
    assert kept.subject_entry_id == "bay"
    assert all(item.subject_entry_id is None for item in untouched)
    repeat = await app_client.post(path, headers=auth_headers("user_a"))
    assert repeat.json()["claims_changed"] == repeat.json()["rescans_queued"] == 0
    events = list(await db.scalars(select(OutboxEvent)))
    assert len(events) == 1 and events[0].payload["rules_only"] is True
