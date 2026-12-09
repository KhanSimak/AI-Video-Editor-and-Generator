"""Self-check used by GET /health: is FFmpeg complete, can we write files, which AI is configured?

Most 'it does not work on my machine' problems are an incomplete FFmpeg, so this says exactly what is missing.
It never reveals secrets (only whether a key is set).
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from functools import lru_cache
from pathlib import Path

from .budget import spent_today
from .config import daily_budget_usd

STARTED = time.time()


def analyse_ffmpeg(version_text: str | None, probe_text: str | None, filters: str, encoders: str) -> dict:
    """Pure function (unit-tested): decide what is wrong from FFmpeg's own output."""
    problems = []
    version = None
    if not version_text:
        problems.append("ffmpeg was not found on PATH. Install FFmpeg (the full package) and reopen the terminal.")
    else:
        m = re.search(r"version\s+(\S+)", version_text)
        version = m.group(1) if m else "unknown"
        major = re.match(r"(\d+)\.", version)
        if major and int(major.group(1)) < 5:
            problems.append(f"FFmpeg {version} is too old; version 5 or newer is required.")
        if not re.search(r"(^|\s)libx264(\s|$)", encoders):
            problems.append("this FFmpeg has no libx264 encoder (needed for MP4 output). Install a full build.")
        if not re.search(r"(^|\s)ass\s", filters):
            problems.append("this FFmpeg has no 'ass' filter (libass), so titles and captions cannot be drawn. Install a full build.")
        if not re.search(r"(^|\s)xfade\s", filters):
            problems.append("this FFmpeg has no 'xfade' filter, so transitions cannot be made. Install a newer build.")
    if not probe_text:
        problems.append("ffprobe was not found on PATH (it is a separate program shipped with FFmpeg).")
    return {"ffmpeg": version, "ffprobe": bool(probe_text), "problems": problems}


def _run(*cmd: str) -> str | None:
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True, timeout=20)
        return (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=1)
def ffmpeg_report() -> dict:
    version = _run("ffmpeg", "-version")
    return analyse_ffmpeg(version, _run("ffprobe", "-version"),
                          _run("ffmpeg", "-hide_banner", "-filters") or "", _run("ffmpeg", "-hide_banner", "-encoders") or "")


def report(db, storage_root: str | os.PathLike, provider, writer, password_protected: bool | None = None) -> dict:
    problems = list(ffmpeg_report()["problems"])
    try:
        db.list_jobs(1)
        database = "ok"
    except Exception as exc:  # noqa: BLE001 - report any failure, never crash the health page
        database, problems = f"error: {exc}", problems + [f"database problem: {exc}"]
    try:
        root = Path(storage_root)
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root, delete=True):
            pass
        storage = "writable"
    except OSError as exc:
        storage, problems = f"error: {exc}", problems + [f"storage folder is not writable: {exc}"]
    key_needed = "gemini" in (provider.name, writer.name)
    if key_needed and not os.environ.get("GEMINI_API_KEY"):
        problems.append("GEMINI_API_KEY is not set but a Gemini provider/writer is selected.")
    budget = daily_budget_usd()
    return {
        "status": "ok" if not problems else "degraded",
        "problems": problems,
        "ffmpeg": ffmpeg_report()["ffmpeg"], "ffprobe": ffmpeg_report()["ffprobe"],
        "database": database, "storage": storage,
        "video_provider": {"name": provider.name, "model": provider.model},
        "script_writer": {"name": writer.name, "model": writer.model},
        "gemini_key_set": bool(os.environ.get("GEMINI_API_KEY")),
        "kling_key_set": bool(os.environ.get("KLING_API_KEY")),
        "password_protected": bool(os.environ.get("CLIPFORGE_BASIC_AUTH")) if password_protected is None else password_protected,
        "daily_ai_budget_usd": budget,
        "spent_today_usd": round(spent_today(db, time.time()), 4),
        "uptime_s": round(time.time() - STARTED),
    }
