"""Bounded, chapter-at-a-time storage for large project backups."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import tempfile
import zipfile
from typing import Any, BinaryIO

from sqlalchemy import Text, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_core import ChapterBody, ChapterVersion

MAX_BACKUP_BYTES = 100 * 1024 * 1024
MAX_MEMBER_BYTES = 48 * 1024 * 1024
MAX_EXPANDED_BYTES = 1024 * 1024 * 1024
MAX_JSON_BYTES = 24 * 1024 * 1024
FORMAT = "moshu-project-1"
BLOCK_FORMAT = "moshu-project-2"
BLOCK_BYTES = 128 * 1024
MAX_MEMBERS = 102_001


class BackupLimit(ValueError):
    """No partial archive should be offered when the restore limits would be exceeded."""


class BackupChanged(ValueError):
    """A chapter changed while we were reading its history."""


def spool() -> BinaryIO:
    return tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode="w+b")


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


class BundleWriter:
    """Only metadata and one snapshot are ever held in Python memory together."""

    def __init__(self, file: BinaryIO):
        self.file = file
        self.archive = zipfile.ZipFile(file, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3)
        self.expanded = 0
        self.blocks: set[str] = set()

    def add(self, name: str, data: bytes) -> None:
        self.expanded += len(data)
        if len(data) > MAX_MEMBER_BYTES or self.expanded > MAX_EXPANDED_BYTES:
            raise BackupLimit()
        self._write(name, data)

    def _write(self, name: str, data: bytes) -> None:
        if len(self.archive.filelist) >= MAX_MEMBERS:
            raise BackupLimit()
        self.archive.writestr(name, data)
        if self.file.tell() > MAX_BACKUP_BYTES:
            raise BackupLimit()

    def snapshot(self, name: str, record: dict, markup: str, raw: str, *, historical: bool) -> None:
        # Anchor each representation separately. Appending a paragraph to HTML
        # must not shift every editor JSON block in all subsequent revisions.
        parts = (b'{"content_html":' + _json(markup), b',"content_json":' + raw.encode() + b'}')
        size = sum(map(len, parts))
        if not historical or size <= 4 * BLOCK_BYTES:
            self.add(name, b"".join(parts))
            return
        self.expanded += size
        if size > MAX_MEMBER_BYTES or self.expanded > MAX_EXPANDED_BYTES:
            raise BackupLimit()
        refs = []
        for part in parts:
            for offset in range(0, len(part), BLOCK_BYTES):
                data = part[offset:offset + BLOCK_BYTES]
                digest = hashlib.sha256(data).hexdigest()
                if digest not in self.blocks:
                    self._write(f"blocks/{digest}", data)
                    self.blocks.add(digest)
                refs.append(digest)
        record["blocks"] = refs

    def finish(self, manifest: dict) -> int:
        version = BLOCK_FORMAT if self.blocks else FORMAT
        self.add("manifest.json", _json({**manifest, "archive_format": version}))
        self.archive.close()
        length = self.file.tell()
        if length > MAX_BACKUP_BYTES:
            raise BackupLimit()
        self.file.seek(0)
        return length


async def collect_snapshots(db: AsyncSession, chapters: list[dict], writer: BundleWriter | None) -> None:
    """Read JSONB as text so large historic documents are not all materialized as trees."""
    total = 0

    async def read_one(model, chapter_id, record, name):
        nonlocal total
        query = select(model.content_html, cast(model.content_json, Text)).where(
            model.chapter_id == chapter_id, model.rev == record["rev"],
        )
        if model is ChapterVersion:
            query = query.where(model.id == record.pop("_version_id"))
        row = (await db.execute(query)).one_or_none()
        if row is None:
            raise BackupChanged()
        markup, raw = row
        if writer:
            await asyncio.to_thread(
                writer.snapshot, name, record, markup, raw, historical=model is ChapterVersion,
            )
        else:
            total += len(markup.encode()) + len(raw.encode())
            if total > MAX_JSON_BYTES:
                raise BackupLimit()
            record.update(content_html=markup, content_json=json.loads(raw))

    for number, chapter in enumerate(chapters, 1):
        if chapter["body"] is not None:
            await read_one(ChapterBody, chapter["id"], chapter["body"], f"chapters/{number}/body.json")
        elif chapter["words"]:
            raise BackupChanged()
        for position, version in enumerate(chapter["versions"]):
            await read_one(ChapterVersion, chapter["id"], version, f"chapters/{number}/versions/{position}.json")


class BundleReader:
    """Resolve only manifest-defined ordinal names. Never extract an archive to disk."""

    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        files = archive.infolist()
        if len(files) > MAX_MEMBERS or sum(i.file_size for i in files) > MAX_EXPANDED_BYTES:
            raise BackupLimit()
        if any(i.file_size > MAX_MEMBER_BYTES for i in files):
            raise BackupLimit()
        if any(i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or i.flag_bits & 1 for i in files):
            raise ValueError("invalid_member")
        self.names = {i.filename for i in files}
        self.block_map: dict[str, list[str]] = {}
        if len(self.names) != len(files) or "manifest.json" not in self.names:
            raise ValueError("invalid_archive")
        self.manifest = self._read("manifest.json")
        if self.manifest.get("archive_format") not in (FORMAT, BLOCK_FORMAT):
            raise ValueError("invalid_manifest")

    def _read(self, name: str) -> dict:
        if name in self.block_map:
            data = bytearray()
            for digest in self.block_map[name]:
                block = self.archive.read(f"blocks/{digest}")
                if hashlib.sha256(block).hexdigest() != digest:
                    raise ValueError("damaged_backup_block")
                data.extend(block)
        elif name not in self.names:
            raise ValueError("missing_backup_part")
        else:
            with self.archive.open(name) as entry:
                data = entry.read(MAX_MEMBER_BYTES + 1)
        if len(data) > MAX_MEMBER_BYTES:
            raise BackupLimit()
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("invalid_member")
        return value

    def verify(self) -> None:
        expected = {"manifest.json"}
        # Bound *logical* expansion as well as the physical ZIP. The same block
        # referenced by fifty revisions counts fifty times towards the limit.
        logical = sum(i.file_size for i in self.archive.infolist() if not i.filename.startswith("blocks/"))
        block_map: dict[str, list[str]] = {}
        for number, chapter in enumerate(self.manifest["chapters"], 1):
            if not isinstance(chapter, dict) or not isinstance(chapter.get("versions"), list):
                raise ValueError("invalid_chapter")
            if len(chapter["versions"]) > 50:
                raise BackupLimit()
            if chapter.get("body") is not None:
                if not isinstance(chapter["body"], dict):
                    raise ValueError("invalid_body")
                expected.add(f"chapters/{number}/body.json")
            elif chapter.get("words"):
                raise ValueError("missing_body")
            for position, version in enumerate(chapter["versions"]):
                if not isinstance(version, dict):
                    raise ValueError("invalid_version")
                name = f"chapters/{number}/versions/{position}.json"
                if "blocks" not in version:
                    expected.add(name)
                    continue
                refs = version["blocks"]
                if self.manifest["archive_format"] != BLOCK_FORMAT or not isinstance(refs, list) or not refs:
                    raise ValueError("invalid_block_list")
                if len(refs) > MAX_MEMBER_BYTES // BLOCK_BYTES + 1:
                    raise BackupLimit()
                size = 0
                for digest in refs:
                    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                        raise ValueError("invalid_block_name")
                    key = f"blocks/{digest}"
                    if key not in self.names:
                        raise ValueError("missing_backup_block")
                    count = self.archive.getinfo(key).file_size
                    size += count
                    logical += count
                    if not 0 < count <= BLOCK_BYTES or size > MAX_MEMBER_BYTES or logical > MAX_EXPANDED_BYTES:
                        raise BackupLimit()
                    expected.add(key)
                block_map[name] = refs
        if self.names != expected:
            raise ValueError("unexpected_archive_parts")
        self.block_map = block_map

    def snapshot(self, chapter: int, position: int | None = None) -> dict:
        suffix = "body" if position is None else f"versions/{position}"
        item = self._read(f"chapters/{chapter}/{suffix}.json")
        if set(item) != {"content_json", "content_html"} or not isinstance(item["content_html"], str):
            raise ValueError("invalid_snapshot")
        if not isinstance(item["content_json"], dict):
            raise ValueError("invalid_document")
        return item
