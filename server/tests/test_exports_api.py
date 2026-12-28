"""Real manuscript export formats and non-destructive backup restore."""

import io
import json
import zipfile
from xml.etree import ElementTree

import pytest
from sqlalchemy import func, select

from db.models_codex import CodexAlias, CodexEntry
from db.models_core import Chapter, ChapterBody, ChapterVersion, Project, ProjectNote, Volume


async def _seed_export_project(db, make_user, make_project, make_chapter):
    db.add_all([make_user("export_owner"), make_user("export_outsider")])
    await db.flush()
    db.add(make_project("export_project", owner_id="export_owner", title="山河账本"))
    await db.flush()
    volume = Volume(id="export_volume", project_id="export_project", title="第一卷", idx=1024)
    db.add(volume)
    await db.flush()
    first = make_chapter("export_ch1", project_id="export_project", volume_id=volume.id, idx=1024, title="第一章 开田", words=7, outline=["进山", "立契"])
    second = make_chapter("export_ch2", project_id="export_project", volume_id=volume.id, idx=2048, title="第二章 赶集", words=4, outline=["卖货"])
    db.add_all([first, second])
    await db.flush()
    db.add_all([
        ChapterBody(chapter_id=first.id, content_html="<p>春雨落在新田。</p><p>她写下契书。</p>", content_json={"type": "doc"}, rev=3),
        ChapterBody(chapter_id=second.id, content_html="<p>天未亮便出门。</p>", content_json={"type": "doc"}, rev=1),
    ])
    entry = CodexEntry(id="export_entry", project_id="export_project", kind="character", name="沈青禾", description="穿越后主持农事。", attrs={"age": 19}, resident=True, status="confirmed", ref_chapters=[first.id], conflicts=[])
    db.add(entry)
    await db.flush()
    db.add(CodexAlias(entry_id=entry.id, alias="青禾"))
    db.add_all(
        [
            ProjectNote(
                id="export_owner_note",
                project_id="export_project",
                user_id="export_owner",
                chapter_id=first.id,
                content="让青禾在雨夜想起旧宅。",
            ),
            ProjectNote(
                id="export_outsider_note",
                project_id="export_project",
                user_id="export_outsider",
                chapter_id=second.id,
                content="不应进入所有者备份。",
            ),
        ]
    )
    await db.commit()


async def test_bundle_roundtrip_limits_history_before_loading_and_preserves_current_body(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers, monkeypatch,
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    for rev in range(1, 53):
        async_db_session.add(ChapterVersion(
            chapter_id="export_ch1", rev=rev, trigger="manual", content_html=f"<p>第{rev}版</p>",
            content_json={"type": "doc", "content": [{"text": "旧稿" + str(rev)}]},
        ))
    await async_db_session.commit()
    headers = auth_headers("export_owner")
    path = "/projects/export_project/backup"
    monkeypatch.setattr("services.backup_bundle.MAX_JSON_BYTES", 16)
    rejected = await app_client.get(path, headers=headers)
    assert rejected.status_code == 413
    reply = await app_client.get(path + "?format=zip", headers=headers)
    assert reply.status_code == 200 and reply.headers["cache-control"] == "private, no-store"
    assert int(reply.headers["content-length"]) == len(reply.content)
    with zipfile.ZipFile(io.BytesIO(reply.content)) as z:
        assert z.testzip() is None
        manifest = json.loads(z.read("manifest.json"))
        assert len(manifest["project_notes"]) == 1
        assert "不应进入" not in str(manifest)
        assert "_version_id" not in str(manifest)
        assert "content_json" not in str(manifest)
        assert [v["rev"] for v in manifest["chapters"][0]["versions"]] == list(range(3, 53))
        assert json.loads(z.read("chapters/1/versions/0.json"))["content_html"] == "<p>第3版</p>"
        assert json.loads(z.read("chapters/2/body.json"))["content_json"] == {"type": "doc"}
    restored = await app_client.post("/projects/restore-bundle", content=reply.content,
                                     headers={**headers, "Content-Type": "application/zip"})
    assert restored.status_code == 201
    chapter = await async_db_session.scalar(
        select(Chapter).where(Chapter.project_id == restored.json()["id"]).order_by(Chapter.idx)
    )
    body = await async_db_session.get(ChapterBody, chapter.id)
    assert body.rev == 3 and "契书" in body.content_html
    versions = (await async_db_session.scalars(
        select(ChapterVersion).where(ChapterVersion.chapter_id == chapter.id).order_by(ChapterVersion.rev)
    )).all()
    assert len(versions) == 50 and versions[-1].content_json["content"][0]["text"] == "旧稿52"
    assert chapter.id != "export_ch1"


async def test_bundle_validates_manifest_and_rolls_back_incomplete_contents(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers,
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    headers = auth_headers("export_owner")
    path = "/projects/export_project/backup?format=zip"
    denied = await app_client.get(path, headers=auth_headers("export_outsider"))
    assert denied.status_code == 403
    reply = await app_client.get(path, headers=headers)
    with zipfile.ZipFile(io.BytesIO(reply.content)) as source:
        entries = {name: source.read(name) for name in source.namelist()}
    for data in [dict(entries, extra=b"unexpected"), {"manifest.json": entries["manifest.json"]},
                 {**entries, "chapters/2/body.json": b"{}"}]:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as invalid:
            for name, value in data.items():
                invalid.writestr(name, value)
        response = await app_client.post("/projects/restore-bundle", content=buffer.getvalue(),
            headers={**auth_headers("export_owner"), "Content-Type": "application/zip"})
        assert response.status_code == 422
        assert (await async_db_session.scalar(select(func.count(Project.id)))) == 1


async def test_large_revisions_share_blocks_and_verify_every_restored_byte(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers, monkeypatch,
):
    from services import backup_bundle

    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    common = "旧稿。\n" * 70000
    for rev in (1, 2):
        async_db_session.add(ChapterVersion(
            chapter_id="export_ch1", rev=rev, trigger="manual", content_html=f"<p>{common}{rev}</p>",
            content_json={"type": "doc", "content": [{"text": common + str(rev)}]},
        ))
    await async_db_session.commit()
    headers = auth_headers("export_owner")
    response = await app_client.get("/projects/export_project/backup?format=zip", headers=headers)
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    manifest = json.loads(parts["manifest.json"])
    assert manifest["archive_format"] == backup_bundle.BLOCK_FORMAT
    a, b = manifest["chapters"][0]["versions"]
    assert a["blocks"] != b["blocks"] and len(set(a["blocks"]) & set(b["blocks"])) > 1
    assert "chapters/1/body.json" in parts

    async def upload(data):
        return await app_client.post("/projects/restore-bundle", content=data,
            headers={**auth_headers("export_owner"), "Content-Type": "application/zip"})

    # Physical data fits this cap, but expanding the shared blocks twice does not.
    with monkeypatch.context() as limit:
        limit.setattr(backup_bundle, "MAX_EXPANDED_BYTES", sum(map(len, parts.values())) + 1)
        assert (await upload(response.content)).status_code == 413
    block = "blocks/" + a["blocks"][0]
    for damaged in (None, b"damaged"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in parts.items():
                if name != block:
                    z.writestr(name, data)
                elif damaged:
                    z.writestr(name, damaged)
        assert (await upload(buf.getvalue())).status_code == 422
        assert (await async_db_session.scalar(select(func.count(Project.id)))) == 1

    restored = await upload(response.content)
    assert restored.status_code == 201
    versions = (await async_db_session.scalars(
        select(ChapterVersion).join(Chapter).where(Chapter.project_id == restored.json()["id"])
        .order_by(ChapterVersion.rev)
    )).all()
    assert len(versions) == 2
    for version in versions:
        assert version.content_html == f"<p>{common}{version.rev}</p>"
        assert version.content_json["content"][0]["text"] == common + str(version.rev)


async def test_txt_export_reads_every_body_from_database(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)

    response = await app_client.get(
        "/projects/export_project/export?format=txt&include_outline=false&include_codex=false",
        headers=auth_headers("export_owner"),
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    text = response.content.decode("utf-8")
    assert text.index("第一章 开田") < text.index("第二章 赶集")
    assert "春雨落在新田。" in text
    assert "天未亮便出门。" in text
    assert "正文未加载" not in text


async def test_export_reorders_generated_numbers_without_modifying_authored_titles_or_originals(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    db = async_db_session
    chapter = await db.get(Chapter, "export_ch2")
    chapter.title = "第 2 章 · 赶集"
    db.add(make_chapter("inserted", project_id="export_project", idx=1536, title="第一章鱼市场"))
    await db.commit()
    result = await app_client.get(
        "/projects/export_project/export?format=markdown&split=zip&include_outline=true",
        headers=auth_headers("export_owner"),
    )
    assert result.status_code == 200
    with zipfile.ZipFile(io.BytesIO(result.content)) as bundle:
        assert "003-第 3 章 · 赶集.md" in bundle.namelist()
        assert "第 3 章 · 赶集" in bundle.read("003-第 3 章 · 赶集.md").decode()
        outline = bundle.read("000-大纲.md").decode()
        assert "第一章 开田" in outline and "第一章鱼市场" in outline
        assert "第 3 章 · 赶集" in outline and "第 2 章 · 赶集" not in outline
    await db.refresh(chapter)
    assert chapter.title == "第 2 章 · 赶集"


async def test_split_zip_docx_and_epub_are_valid_archives(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    headers = auth_headers("export_owner")

    split = await app_client.get(
        "/projects/export_project/export?format=markdown&split=zip&include_outline=true&include_codex=true", headers=headers
    )
    docx = await app_client.get(
        "/projects/export_project/export?format=docx", headers=headers
    )
    epub = await app_client.get(
        "/projects/export_project/export?format=epub", headers=headers
    )

    assert split.status_code == docx.status_code == epub.status_code == 200
    with zipfile.ZipFile(io.BytesIO(split.content)) as bundle:
        names = bundle.namelist()
        assert "000-大纲.md" in names
        assert "000-设定库.md" in names
        assert len([name for name in names if name.endswith(".md")]) == 4
    with zipfile.ZipFile(io.BytesIO(docx.content)) as bundle:
        assert "word/document.xml" in bundle.namelist()
        assert "春雨落在新田。" in bundle.read("word/document.xml").decode("utf-8")
    with zipfile.ZipFile(io.BytesIO(epub.content)) as bundle:
        assert bundle.read("mimetype") == b"application/epub+zip"
        assert "OEBPS/content.opf" in bundle.namelist()


@pytest.mark.parametrize("fmt", ["txt", "markdown", "docx", "epub", "zip"])
async def test_export_keeps_private_material_and_empty_chapters_opt_in(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers, fmt,
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    db = async_db_session
    db.add(make_chapter("planned", project_id="export_project", idx=1536, title="未写转折", outline=["线索"]))
    await db.flush()
    db.add(ChapterBody(chapter_id="planned", content_html="<p> &nbsp; </p>", content_json={}, rev=2))
    # 遗留稿件的字数可能不准确，实际存在的正文仍然要导出。
    (await db.get(Chapter, "export_ch2")).words = 0
    await db.commit()
    headers = auth_headers("export_owner")

    async def export(extra=""):
        query = "format=txt&split=zip" if fmt == "zip" else "format=" + fmt
        response = await app_client.get("/projects/export_project/export?" + query + extra, headers=headers)
        assert response.status_code == 200
        if fmt in {"txt", "markdown"}:
            return response.content.decode()
        with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
            if fmt == "zip":
                if not extra:
                    assert [name[:3] for name in bundle.namelist()] == ["001", "003"]
                return "\n".join(bundle.read(name).decode() for name in bundle.namelist())
            if fmt == "epub":
                ElementTree.fromstring(bundle.read("OEBPS/content.opf"))
            xml = bundle.read("word/document.xml" if fmt == "docx" else "OEBPS/content.xhtml")
            return "\n".join(ElementTree.fromstring(xml).itertext())

    plain = await export()
    assert plain.index("春雨落在新田。") < plain.index("天未亮便出门。")
    assert all(token not in plain for token in ["未写转折", "线索", "沈青禾", "进山"])
    plans = await export("&include_outline=true")
    assert "线索" in plans and "沈青禾" not in plans
    cards = await export("&include_codex=true")
    assert "沈青禾" in cards and "线索" not in cards and "未写转折" not in cards
    empty_titles = await export("&include_empty=true")
    assert "未写转折" in empty_titles and "线索" not in empty_titles


async def test_export_reports_empty_or_incomplete_body_instead_of_silent_success(
    app_client, async_db_session, seed_project, auth_headers,
):
    (chapter,) = await seed_project()
    headers = auth_headers("user_a")
    url = "/projects/proj_a/export"
    response = await app_client.get(url, headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "EMPTY_MANUSCRIPT"
    chapter.words = 16
    await async_db_session.commit()
    response = await app_client.get(url, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "MISSING_CHAPTER_BODY", "chapter_id": chapter.id}


async def test_backup_restores_a_new_owned_project_with_revisions_and_codex(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    headers = auth_headers("export_owner")

    backup = await app_client.get("/projects/export_project/backup", headers=headers)
    assert backup.status_code == 200
    payload = json.loads(backup.content)
    assert payload["schema_version"] == 1
    assert payload["chapters"][0]["body"]["rev"] == 3
    assert "embedding" not in payload["codex_entries"][0]
    assert payload["project_notes"] == [
        {"chapter_id": "export_ch1", "content": "让青禾在雨夜想起旧宅。"}
    ]

    restored = await app_client.post(
        "/projects/restore-backup", json=payload, headers=headers
    )

    assert restored.status_code == 201
    assert "manage_project" in restored.json()["permissions"]
    restored_id = restored.json()["id"]
    assert restored_id != "export_project"
    assert restored.json()["title"] == "山河账本（恢复）"
    assert await async_db_session.scalar(
        select(func.count(Chapter.id)).where(Chapter.project_id == restored_id)
    ) == 2
    restored_chapter = await async_db_session.scalar(
        select(Chapter).where(Chapter.project_id == restored_id).order_by(Chapter.idx)
    )
    restored_body = await async_db_session.get(ChapterBody, restored_chapter.id)
    assert restored_body is not None
    assert restored_body.rev == 3
    assert await async_db_session.scalar(
        select(func.count(CodexEntry.id)).where(CodexEntry.project_id == restored_id)
    ) == 1
    restored_note = await async_db_session.scalar(
        select(ProjectNote).where(ProjectNote.project_id == restored_id)
    )
    assert restored_note is not None
    assert restored_note.user_id == "export_owner"
    assert restored_note.chapter_id == restored_chapter.id
    assert restored_note.content == "让青禾在雨夜想起旧宅。"
    assert (await async_db_session.get(Project, "export_project")).title == "山河账本"


@pytest.mark.parametrize("format_name", ["json", "zip", "outdated"])
async def test_backup_restores_only_current_outline_decisions(
    format_name, app_client, async_db_session, make_user, make_project, make_chapter, auth_headers,
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)
    headers = auth_headers("export_owner")
    review = "/generate/chapters/export_ch1/manuscript-review"
    basis = (await app_client.get(review, headers=headers)).json()["decisions"]["basis"]
    saved = await app_client.patch(review + "/outline", headers=headers, json={
        "basis": basis, "order": 2, "decision": "fulfilled", "baseVersion": 0,
    })
    assert saved.status_code == 200
    backup = "/projects/export_project/backup"
    if format_name == "zip":
        archive = await app_client.get(backup + "?format=zip", headers=headers)
        restored = await app_client.post("/projects/restore-bundle", content=archive.content,
                                         headers={**headers, "Content-Type": "application/zip"})
    else:
        archive = (await app_client.get(backup, headers=headers)).json()
        if format_name == "outdated":
            archive["chapters"][0]["outline"] = ["改纲", "新的结局"]
        restored = await app_client.post("/projects/restore-backup", json=archive, headers=headers)
    assert restored.status_code == 201
    new_id = await async_db_session.scalar(
        select(Chapter.id).where(Chapter.project_id == restored.json()["id"]).order_by(Chapter.idx)
    )
    result = await app_client.get(f"/generate/chapters/{new_id}/manuscript-review", headers=headers)
    assert result.json()["decisions"]["items"] == ({} if format_name == "outdated" else {"2": "fulfilled"})


async def test_export_rejects_cross_tenant_access_and_invalid_backup(
    app_client, async_db_session, make_user, make_project, make_chapter, auth_headers
):
    await _seed_export_project(async_db_session, make_user, make_project, make_chapter)

    forbidden = await app_client.get(
        "/projects/export_project/export", headers=auth_headers("export_outsider")
    )
    invalid = await app_client.post(
        "/projects/restore-backup",
        json={"schema_version": 99},
        headers=auth_headers("export_owner"),
    )

    assert forbidden.status_code == 403
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_BACKUP"


@pytest.mark.parametrize("volume_count", [0, 1, 100])
async def test_legacy_restore_keeps_every_chapter_in_a_navigable_volume(
    volume_count, app_client, async_db_session, make_user, auth_headers,
):
    db = async_db_session
    db.add(make_user("restorer"))
    await db.commit()
    data = {
        "schema_version": 1, "project": {"title": "渡口"}, "codex_entries": [],
        "volumes": [{"id": f"old-{i}", "title": f"卷{i}"} for i in range(volume_count)],
        "chapters": [
            {"id": "a", "title": "归航", "volume_id": "old-0"},
            {"id": "b", "title": "启程", "volume_id": "missing"},
            {"id": "c", "title": "重逢"},
        ],
    }
    headers = auth_headers("restorer")
    restored = await app_client.post("/projects/restore-backup", json=data, headers=headers)
    assert restored.status_code == 201
    project = restored.json()
    volumes = project["volumes"]
    assert len(volumes) == min(100, volume_count + 1)
    chapters = (await db.scalars(
        select(Chapter).where(Chapter.project_id == project["id"]).order_by(Chapter.idx)
    )).all()
    assert [row.title for row in chapters] == ["归航", "启程", "重逢"]
    assert [row.volume_id for row in chapters] == [volumes[i]["id"] for i in (0, -1, -1)]
    assert all(row.volume_id and not row.volume_id.startswith("old-") for row in chapters)
