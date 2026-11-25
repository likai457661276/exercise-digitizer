from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from stat import S_ISLNK
from zipfile import BadZipFile, ZipFile

from sqlalchemy.orm import Session

from .config import settings
from .errors import AppError
from .models import Resource
from .storage import file_chunks, image_mime, register, resource_path, source_metadata, store_chunks

RESULT_TYPES = {".json": "application/json", ".md": "text/markdown"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


@contextmanager
def checked_archive(path: Path):
    try:
        with ZipFile(path) as archive:
            files = {}
            items = archive.infolist()
            if len(items) > settings().result_max_entries:
                raise AppError("archive_entry_limit", "结果包文件数量超限。")
            total = 0
            for item in items:
                name = item.filename
                parts = name.rstrip("/").split("/")
                if any(part in {"", ".", ".."} for part in parts) or "\\" in name or ":" in name:
                    raise AppError("unsafe_archive_path", "结果包包含不安全的路径。")
                if S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                    raise AppError("unsafe_archive_entry", "结果包含链接或加密条目。")
                if item.is_dir():
                    continue
                total += item.file_size
                if total > settings().result_max_bytes:
                    raise AppError("archive_size_limit", "结果包解压后超出限制。")
                if name in files:
                    raise AppError("archive_duplicate_entry", "结果包包含重复的文件名。")
                files[name] = item
            yield archive, files
    except (BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise AppError("invalid_result_zip", "MinerU 返回的 ZIP 文件无法读取。") from exc


def index_archive(session: Session, raw: Resource, *, docx_preview=False) -> dict:
    entries = {}
    with checked_archive(resource_path(raw)) as (archive, files):
        for name, entry in sorted(files.items()):
            path = PurePosixPath(name)
            suffix = path.suffix.lower()
            if suffix in IMAGE_SUFFIXES:
                kind, mime, validate = "asset", None, image_mime
            elif docx_preview and path.name.endswith("_origin.pdf"):
                kind, mime, validate = "preview", "application/pdf", lambda path: source_metadata(path, "preview.pdf")
            elif suffix in RESULT_TYPES:
                kind, mime, validate = "raw_member", RESULT_TYPES[suffix], None
            else:
                continue
            if entry.file_size == 0:
                continue
            with archive.open(entry) as source:
                try:
                    stored, detected = store_chunks(file_chunks(source), entry.file_size, validate)
                except AppError as exc:
                    if suffix in IMAGE_SUFFIXES and exc.code in {"invalid_image", "unsupported_image"}:
                        continue
                    raise
            record = register(session, stored, kind, path.name, mime or detected,
                              pages=detected[1] if kind == "preview" else None)
            entries[name] = {"id": str(record.id), "sha256": stored.sha256, "kind": kind}
    return entries
