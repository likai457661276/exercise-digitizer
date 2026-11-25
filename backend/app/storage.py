import hashlib
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy.orm import Session

from .config import settings
from .errors import AppError
from .models import Resource

CHUNK_SIZE = 1024 * 1024
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
IMAGE_MIME = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
SOURCE_SUFFIX = {
    "image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"}, "application/pdf": {".pdf"}, DOCX_MIME: {".docx"},
}


@dataclass(frozen=True)
class StoredFile:
    key: str
    sha256: str
    size: int
    path: Path


def file_chunks(source: BinaryIO) -> Iterable[bytes]:
    while chunk := source.read(CHUNK_SIZE):
        yield chunk


def absolute_file(key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{64}", key) or key[:2] != key[3:5]:
        raise AppError("invalid_storage_key", "文件存储记录无效。", 500)
    return settings().storage_dir / "blobs" / key


def store_chunks(chunks: Iterable[bytes], max_bytes: int, validate=None) -> tuple[StoredFile, object]:
    temporary = settings().storage_dir / "tmp"
    temporary.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(dir=temporary, delete=False) as output:
        name = Path(output.name)
        try:
            for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise AppError("file_too_large", "文件超出配置的大小限制。", 413)
                digest.update(chunk)
                output.write(chunk)
            output.close()
            if size == 0:
                raise AppError("empty_file", "文件为空。")
            metadata = validate(name) if validate else None
            sha256 = digest.hexdigest()
            key = f"{sha256[:2]}/{sha256}"
            target = absolute_file(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(name, target)
            return StoredFile(key, sha256, size, target), metadata
        finally:
            name.unlink(missing_ok=True)


def image_mime(path: Path) -> str:
    try:
        with Image.open(path) as image:
            mime = IMAGE_MIME.get(image.format or "")
            image.verify()
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise AppError("invalid_image", "图像文件损坏或无法识别。") from exc
    if not mime:
        raise AppError("unsupported_image", "图像格式暂不支持。")
    return mime


def validate_docx(path: Path) -> None:
    try:
        with ZipFile(path) as document:
            entries = document.infolist()
            names = set(document.namelist())
            if (len(entries) > settings().result_max_entries or sum(item.file_size for item in entries) > settings().result_max_bytes
                    or any(item.flag_bits & 1 for item in entries)
                    or not {"[Content_Types].xml", "word/document.xml"} <= names
                    or any(name.lower().endswith("vbaproject.bin") for name in names)):
                raise AppError("invalid_docx", "DOCX 内容不完整、已加密或超过安全限制。")
            content_types = document.getinfo("[Content_Types].xml")
            if content_types.file_size > 1_000_000 or b"wordprocessingml.document.main+xml" not in document.read(content_types):
                raise AppError("invalid_docx", "DOCX 文件结构无效。")
    except (BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise AppError("invalid_docx", "DOCX 文件无法读取。") from exc


def source_metadata(path: Path, filename: str) -> tuple[str, int | None]:
    suffix = Path(filename).suffix.lower()
    if suffix not in {item for values in SOURCE_SUFFIX.values() for item in values}:
        raise AppError("unsupported_format", "请选择 PNG、JPEG、PDF 或 DOCX 文件。", 415)
    if suffix == ".docx":
        validate_docx(path)
        return DOCX_MIME, None
    with path.open("rb") as source:
        is_pdf = source.read(5) == b"%PDF-"
    if is_pdf:
        try:
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise AppError("encrypted_pdf", "请上传未加密的 PDF。")
            count = len(reader.pages)
        except (PdfReadError, ValueError, RecursionError) as exc:
            raise AppError("invalid_pdf", "PDF 无法读取。") from exc
        if not 1 <= count <= settings().pdf_max_pages:
            raise AppError("pdf_page_limit", f"PDF 须包含 1 至 {settings().pdf_max_pages} 页。")
        mime = "application/pdf"
    else:
        mime, count = image_mime(path), 1
    if suffix not in SOURCE_SUFFIX.get(mime, set()):
        raise AppError("file_format_mismatch", "文件后缀与实际类型不一致。", 415)
    return mime, count


def register(
    session: Session, stored: StoredFile, kind: str, name: str, mime: str, pages: int | None = None
) -> Resource:
    record = Resource(
        kind=kind, storage_key=stored.key, sha256=stored.sha256, size=stored.size,
        original_name=name, mime_type=mime, page_count=pages,
    )
    session.add(record)
    session.flush()
    return record


def resource_path(resource: Resource) -> Path:
    path = absolute_file(resource.storage_key)
    if not path.is_file():
        raise AppError("missing_asset", "文件存储中缺少所引用的资源。", 404)
    return path
