"""Small FFmpeg/ffprobe helpers shared by the worker and (later) the render engine."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass


log = logging.getLogger("clipforge.media")


class MediaError(Exception):
    """A media file could not be read."""


@dataclass(frozen=True)
class MediaInfo:
    duration: float | None
    width: int | None
    height: int | None
    has_video: bool
    has_audio: bool


def probe(path) -> MediaInfo:
    """Read basic facts about an image, video or audio file with ffprobe."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60, check=True).stdout
        data = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise MediaError(f"cannot read media file {path}: {exc}") from None
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = None
    for raw in (data.get("format", {}).get("duration"), (video or {}).get("duration")):
        try:
            duration = float(raw)
            break
        except (TypeError, ValueError):
            continue
    return MediaInfo(duration=duration, width=(video or {}).get("width"),
                     height=(video or {}).get("height"),
                     has_video=video is not None, has_audio=audio is not None)


def _duration_from_ffmpeg(path: str) -> float | None:
    """Fallback when ffprobe is missing: `ffmpeg -i file` prints 'Duration: HH:MM:SS.xx' on stderr."""
    try:
        err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", path], capture_output=True,
                             text=True, timeout=30).stderr
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def probe_duration(data: bytes) -> float | None:
    """Real length in seconds of an MP4 given as bytes, or None if it cannot be read.

    Uses ffprobe; if ffprobe is not installed (some packages ship only `ffmpeg`) it falls back to
    reading the length from ffmpeg. A failure is logged, because a missing length means wrong billing.
    """
    # The file must be CLOSED before another program reads it: Windows refuses to let ffprobe open a
    # file that Python still holds open (NamedTemporaryFile does exactly that).
    with tempfile.TemporaryDirectory(prefix="clipforge-probe-") as folder:
        path = os.path.join(folder, "clip.mp4")
        with open(path, "wb") as f:
            f.write(data)
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", path],
                capture_output=True, text=True, timeout=30, check=True).stdout.strip()
            return float(out)
        except FileNotFoundError:
            log.warning("ffprobe was not found on PATH; install the full FFmpeg package. Using ffmpeg instead.")
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            log.warning("ffprobe could not read the clip length (%s); trying ffmpeg", exc)
        seconds = _duration_from_ffmpeg(path)
    if seconds is None:
        log.error("could not measure the clip length: usage and cost will be recorded as 0")
    return seconds


def missing_tools() -> list[str]:
    """Names of required FFmpeg programs that are not on PATH (empty list = all good)."""
    import shutil
    return [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
