"""Manuscript downloads and non-destructive project backup restoration."""

import asyncio
import zipfile
import zlib
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import ProjectPermission, get_current_user, verify_project_permission
from api.projects import ProjectOut, _project_out
from db.models_core import User
from db.session import get_db
from services.backup_bundle import MAX_BACKUP_BYTES, BackupChanged, BackupLimit, BundleReader, BundleWriter, spool
from services.exporting import (
    MissingChapterBody,
    backup_json,
    collect_manuscript,
    collect_project_archive,
    render_chapter_zip,
    render_docx,
    render_epub,
    render_txt_or_markdown,
    restore_project_backup,
)

router = APIRouter()


def _download(content: bytes, media_type: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{project_id}/export")
async def export_project(
    project_id: str,
    format: str = Query(default="txt", pattern="^(txt|markdown|docx|epub)$"),
    split: str = Query(default="single", pattern="^(single|zip)$"),
    include_outline: bool = False,
    include_codex: bool = False,
    include_empty: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    project = await verify_project_permission(project_id, ProjectPermission.EXPORT, user, db)
    if split == "zip" and format not in {"txt", "markdown"}:
        raise HTTPException(status_code=422, detail={"code": "SPLIT_NOT_SUPPORTED"})
    try:
        archive = await collect_manuscript(
            db, project, include_outline=include_outline, include_codex=include_codex, include_empty=include_empty,
        )
    except MissingChapterBody as error:
        raise HTTPException(status_code=409, detail={"code": "MISSING_CHAPTER_BODY", "chapter_id": str(error)}) from error
    if not archive["chapters"] and not (include_outline or include_codex):
        raise HTTPException(status_code=422, detail={"code": "EMPTY_MANUSCRIPT"})
    if split == "zip" and format in {"txt", "markdown"}:
        content = render_chapter_zip(archive, markdown=format == "markdown", include_outline=include_outline, include_codex=include_codex)
        return _download(content, "application/zip", f"{project.title}-分章.zip")
    if format in {"txt", "markdown"}:
        content = render_txt_or_markdown(archive, markdown=format == "markdown", include_outline=include_outline, include_codex=include_codex)
        suffix = "md" if format == "markdown" else "txt"
        media_type = "text/markdown; charset=utf-8" if format == "markdown" else "text/plain; charset=utf-8"
        return _download(content, media_type, f"{project.title}.{suffix}")
    if format == "docx":
        return _download(
            render_docx(archive, include_outline=include_outline, include_codex=include_codex),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document", f"{project.title}.docx",
        )
    return _download(
        render_epub(archive, include_outline=include_outline, include_codex=include_codex),
        "application/epub+zip", f"{project.title}.epub",
    )


@router.get("/{project_id}/backup")
async def backup_project(
    project_id: str,
    format: str = Query(default="json", pattern="^(json|zip)$"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    project = await verify_project_permission(project_id, ProjectPermission.EXPORT, user, db)
    file = spool() if format == "zip" else None
    try:
        writer = BundleWriter(file) if file else None
        try:
            archive = await collect_project_archive(db, project, note_owner_id=user.id, writer=writer)
            if not writer:
                return _download(await asyncio.to_thread(backup_json, archive),
                                 "application/json; charset=utf-8", f"{project.title}-墨枢备份.json")
            length = await asyncio.to_thread(writer.finish, archive)
        finally:
            if writer:
                writer.archive.close()
    except (BackupLimit, BackupChanged) as exc:
        if file:
            file.close()
        if isinstance(exc, BackupChanged):
            raise HTTPException(409, detail={"code": "BACKUP_CHANGED"}) from exc
        raise HTTPException(413, detail={"code": "BACKUP_TOO_LARGE"}) from exc
    except BaseException:
        if file:
            file.close()
        raise

    def chunks():
        with file:
            while part := file.read(256 * 1024):
                yield part

    name = quote(f"{project.title}-墨枢备份.zip", safe="")
    return StreamingResponse(chunks(), media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
        "Content-Length": str(length),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/restore-bundle", response_model=ProjectOut, status_code=201)
async def restore_bundle(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectOut:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/zip":
        raise HTTPException(415, detail={"code": "EXPECTED_BACKUP_BUNDLE"})
    with spool() as file:
        size = 0
        async for block in request.stream():
            size += len(block)
            if size > MAX_BACKUP_BYTES:
                raise HTTPException(413, detail={"code": "BACKUP_TOO_LARGE"})
            await asyncio.to_thread(file.write, block)
        try:
            with zipfile.ZipFile(file, "r") as archive:
                bundle = await asyncio.to_thread(BundleReader, archive)
                project = await restore_project_backup(db, bundle.manifest, user.id, bundle=bundle)
        except BackupLimit as exc:
            await db.rollback()
            raise HTTPException(413, detail={"code": "BACKUP_TOO_LARGE"}) from exc
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, KeyError,
                AttributeError, RecursionError, OverflowError, TypeError, ValueError, DataError, IntegrityError) as exc:
            await db.rollback()
            raise HTTPException(422, detail={"code": "INVALID_BACKUP"}) from exc
    return await _project_out(db, project, frozenset(ProjectPermission))


@router.post("/restore-backup", response_model=ProjectOut, status_code=201)
async def restore_backup(
    payload: dict = Body(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectOut:
    try:
        project = await restore_project_backup(db, payload, user.id)
    except (TypeError, ValueError, KeyError, OverflowError, AttributeError, DataError, IntegrityError) as error:
        await db.rollback()
        raise HTTPException(status_code=422, detail={"code": "INVALID_BACKUP"}) from error
    return await _project_out(db, project, frozenset(ProjectPermission))
