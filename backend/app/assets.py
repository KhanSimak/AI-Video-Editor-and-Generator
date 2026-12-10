"""User uploads for the editor: validate, store, describe. Framework-free so it is unit-tested
without FastAPI; the HTTP layer just calls these functions."""
from __future__ import annotations

import os
import re
import time
import uuid

from .db import Database
from .media import MediaError, probe
from .storage import LocalStorage

MAX_UPLOAD_BYTES = 200 * 1024 * 1024
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
# Phone, camera, screen-recorder and older formats too; FFmpeg decodes all of these.
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi", ".3gp", ".mts", ".m2ts", ".ts",
             ".mpg", ".mpeg", ".wmv", ".flv", ".ogv"}
ALLOWED_EXT = IMAGE_EXT | VIDEO_EXT | {".mp3", ".wav", ".m4a", ".aac", ".ogg"}


class UploadError(Exception):
    pass


def _safe_name(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/"))
    return re.sub(r"[^\w.\- ]+", "_", name).strip()[:100] or "upload"


def save_upload(db: Database, storage: LocalStorage, filename: str, data: bytes,
                now: float | None = None) -> dict:
    """Store an uploaded picture, video or audio file and return its asset record."""
    name = _safe_name(filename)
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXT:
        raise UploadError(f"file type {ext or '(none)'} is not supported; allowed: "
                          + ", ".join(sorted(ALLOWED_EXT)))
    if not data:
        raise UploadError("the file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError(f"the file is larger than {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
    key = f"uploads/{uuid.uuid4().hex}{ext}"
    storage.save(key, data)
    try:
        info = probe(storage.path_of(key))
    except MediaError as exc:
        storage.path_of(key).unlink(missing_ok=True)
        raise UploadError(f"cannot read this file: {exc}") from None
    if info.has_video and info.width and info.height:
        media = "image" if ext in IMAGE_EXT else "video"
    elif info.has_audio:
        media = "audio"
    else:
        storage.path_of(key).unlink(missing_ok=True)
        raise UploadError("this file is not a valid picture, video or audio file")
    meta = {"name": name, "media": media, "width": info.width if media != "audio" else None,
            "height": info.height if media != "audio" else None}
    asset_id = db.add_asset(kind="upload", storage_key=key,
                            duration_s=info.duration if media != "image" else None,
                            size_bytes=len(data), now=now if now is not None else time.time(), meta=meta)
    return db.get_asset(asset_id)
