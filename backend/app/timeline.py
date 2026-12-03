"""The timeline document: the single source of truth for one video project.

Everything that makes a video (a preset, the storyboard, the browser editor, and
later the AI edit commands) creates or changes this JSON. One render engine
(render.py) turns it into an MP4. This module only *parses and validates*; it
never touches FFmpeg or the disk.

Example:
{
  "version": 1, "aspect_ratio": "9:16", "resolution": 720, "fps": 30,
  "clips": [
    {"type": "image", "src": "uploads/a.jpg", "duration_s": 5, "motion": "zoom_in"},
    {"type": "video", "src": "clips/x.mp4", "trim_start_s": 1, "duration_s": 6,
     "fit": "blur", "transition_in": {"type": "fade", "duration_s": 0.5}}
  ],
  "texts":    [{"text": "Summer sale", "start_s": 0.5, "end_s": 4}],
  "captions": [{"text": "Hello there", "start_s": 5, "end_s": 8}],
  "music": {"src": "audio/song.mp3", "volume": 0.25},
  "logo":  {"src": "brand/logo.png", "position": "top_right"}
}
`src` values are storage keys (relative paths), never absolute paths.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_TOTAL_S = 180.0       # product limit: 3-minute assembled videos
MAX_CLIPS = 60
MAX_TEXTS = 200
MIN_VISIBLE_S = 0.1       # every clip must stay on screen at least this long

ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}
RESOLUTIONS = (480, 720, 1080)          # length of the SHORT side in pixels
FPS_CHOICES = (24, 25, 30, 60)
MOTIONS = ("none", "zoom_in", "zoom_out", "pan_left", "pan_right")   # images only
FITS = ("cover", "contain", "blur")
TRANSITIONS = ("cut", "fade", "dissolve", "wipeleft", "wiperight", "slideleft",
               "slideright", "circleopen")
POSITIONS = ("top", "center", "bottom")
LOGO_POSITIONS = ("top_left", "top_right", "bottom_left", "bottom_right")
DEFAULT_FONT = "DejaVu Sans"


class TimelineError(ValueError):
    """The timeline is invalid. The message says which field and why."""


# -- data ---------------------------------------------------------------------
@dataclass(frozen=True)
class Transition:
    name: str = "cut"
    duration_s: float = 0.0


@dataclass(frozen=True)
class Crop:
    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True)
class Clip:
    kind: str                       # "image" | "video"
    src: str
    duration_s: float | None        # video: None = rest of the file after trim_start_s
    trim_start_s: float = 0.0
    motion: str = "none"
    fit: str = "cover"
    crop: Crop | None = None
    keep_audio: bool = True
    volume: float = 1.0
    transition: Transition = field(default_factory=Transition)   # from the previous clip into this one


@dataclass(frozen=True)
class TextItem:
    text: str
    start_s: float
    end_s: float
    position: str
    size_pct: float                 # font size as % of video height
    color: str
    box: bool
    caption: bool                   # captions get an outline, overlays may get a box


@dataclass(frozen=True)
class Music:
    src: str
    volume: float = 0.25
    fade_in_s: float = 0.0
    fade_out_s: float = 1.5
    loop: bool = True


@dataclass(frozen=True)
class Logo:
    src: str
    position: str = "top_right"
    width_pct: float = 15.0
    opacity: float = 1.0
    margin_pct: float = 3.0


@dataclass(frozen=True)
class Timeline:
    aspect_ratio: str
    resolution: int
    fps: int
    font: str
    clips: tuple[Clip, ...]
    texts: tuple[TextItem, ...] = ()
    captions: tuple[TextItem, ...] = ()
    music: Music | None = None
    logo: Logo | None = None

    def estimated_duration(self) -> float | None:
        """Length if every clip duration is known (None while a video's length is unknown)."""
        return estimate_duration(self.clips, [c.duration_s for c in self.clips])


def estimate_duration(clips, durations) -> float | None:
    if any(d is None for d in durations):
        return None
    return sum(durations) - sum(c.transition.duration_s for c in clips[1:])


def check_transitions(clips, durations) -> None:
    """Each clip must stay visible after the transitions in and out of it overlap it.
    `durations` may contain None (unknown video length): those clips are skipped."""
    for i, d in enumerate(durations):
        if d is None:
            continue
        t_in = clips[i].transition.duration_s if i > 0 else 0.0
        t_out = clips[i + 1].transition.duration_s if i + 1 < len(clips) else 0.0
        if t_in + t_out > d - MIN_VISIBLE_S + 1e-9:
            raise TimelineError(
                f"clips[{i}] is {d:.2f}s long but its transitions take {t_in + t_out:.2f}s; "
                "shorten the transitions or lengthen the clip")


# -- parsing helpers ----------------------------------------------------------
def _obj(d, where):
    if not isinstance(d, dict):
        raise TimelineError(f"{where}: expected an object")
    return d


def _keys(d, allowed, where):
    extra = sorted(set(d) - set(allowed))
    if extra:
        raise TimelineError(f"{where}: unknown field(s) {extra}; allowed: {sorted(allowed)}")


def _num(d, key, default, lo, hi, where):
    v = d.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TimelineError(f"{where}.{key}: must be a number")
    if not lo <= v <= hi:
        raise TimelineError(f"{where}.{key}: must be between {lo} and {hi} (got {v})")
    return float(v)


def _choice(d, key, default, choices, where):
    v = d.get(key, default)
    if v is None:
        raise TimelineError(f"{where}.{key}: required (one of {list(choices)})")
    if v not in choices:
        raise TimelineError(f"{where}.{key}: must be one of {list(choices)} (got {v!r})")
    return v


def _src(d, where):
    v = d.get("src")
    if not isinstance(v, str) or not v.strip():
        raise TimelineError(f"{where}.src: required storage key such as 'uploads/a.jpg'")
    if v.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", v) or ".." in re.split(r"[\\/]", v):
        raise TimelineError(f"{where}.src: must be a relative storage key without '..' (got {v!r})")
    return v


def _color(d, default, where):
    v = d.get("color", default)
    if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        raise TimelineError(f"{where}.color: must look like '#RRGGBB' (got {v!r})")
    return v.upper()


# -- parsing ------------------------------------------------------------------
CLIP_KEYS = {"type", "src", "duration_s", "trim_start_s", "motion", "fit", "crop",
             "keep_audio", "volume", "transition_in"}
TEXT_KEYS = {"text", "start_s", "end_s", "position", "size_pct", "color", "box"}
TOP_KEYS = {"version", "aspect_ratio", "resolution", "fps", "font", "clips", "texts",
            "captions", "music", "logo"}


def _transition(raw, where, first: bool) -> Transition:
    if raw is None:
        return Transition()
    if isinstance(raw, str):
        raw = {"type": raw}
    raw = _obj(raw, where)
    _keys(raw, {"type", "duration_s"}, where)
    name = _choice(raw, "type", None, TRANSITIONS, where)
    if name == "cut":
        return Transition()
    if first:
        raise TimelineError(f"{where}: the first clip has no previous clip to transition from")
    return Transition(name, _num(raw, "duration_s", 0.5, 0.1, 3.0, where))


def _crop(raw, where) -> Crop | None:
    if raw is None:
        return None
    raw = _obj(raw, where)
    _keys(raw, {"x", "y", "w", "h"}, where)
    x, y = _num(raw, "x", 0.0, 0.0, 0.95, where), _num(raw, "y", 0.0, 0.0, 0.95, where)
    w, h = _num(raw, "w", 1.0, 0.05, 1.0, where), _num(raw, "h", 1.0, 0.05, 1.0, where)
    if x + w > 1.0001 or y + h > 1.0001:
        raise TimelineError(f"{where}: the crop box leaves the picture (x+w and y+h must be <= 1)")
    return Crop(x, y, w, h)


def _clip(raw, i) -> Clip:
    where = f"clips[{i}]"
    raw = _obj(raw, where)
    _keys(raw, CLIP_KEYS, where)
    kind = _choice(raw, "type", None, ("image", "video"), where)
    src = _src(raw, where)
    if kind == "image":
        duration = _num(raw, "duration_s", 4.0, 0.5, 60.0, where)
        if raw.get("trim_start_s") or raw.get("keep_audio") is not None or "volume" in raw:
            raise TimelineError(f"{where}: trim_start_s, keep_audio and volume apply to videos only")
        motion = _choice(raw, "motion", "none", MOTIONS, where)
        trim = 0.0
    else:
        duration = _num(raw, "duration_s", None, 0.5, 600.0, where)
        if raw.get("motion", "none") != "none":
            raise TimelineError(f"{where}.motion: zoom and pan apply to images only")
        motion = "none"
        trim = _num(raw, "trim_start_s", 0.0, 0.0, 86400.0, where)
    keep = raw.get("keep_audio", True)
    if not isinstance(keep, bool):
        raise TimelineError(f"{where}.keep_audio: must be true or false")
    return Clip(
        kind=kind, src=src, duration_s=duration, trim_start_s=trim, motion=motion,
        fit=_choice(raw, "fit", "cover", FITS, where), crop=_crop(raw.get("crop"), f"{where}.crop"),
        keep_audio=keep, volume=_num(raw, "volume", 1.0, 0.0, 4.0, where),
        transition=_transition(raw.get("transition_in"), f"{where}.transition_in", i == 0))


def _text(raw, where, caption: bool) -> TextItem:
    raw = _obj(raw, where)
    _keys(raw, TEXT_KEYS, where)
    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        raise TimelineError(f"{where}.text: required")
    if len(text) > 300:
        raise TimelineError(f"{where}.text: at most 300 characters")
    start = _num(raw, "start_s", None, 0.0, 86400.0, where)
    end = _num(raw, "end_s", None, 0.0, 86400.0, where)
    if start is None or end is None:
        raise TimelineError(f"{where}: start_s and end_s are required")
    if end <= start:
        raise TimelineError(f"{where}: end_s must be after start_s")
    box = raw.get("box", False)
    if not isinstance(box, bool):
        raise TimelineError(f"{where}.box: must be true or false")
    return TextItem(
        text=text.strip(), start_s=start, end_s=end,
        position=_choice(raw, "position", "bottom" if caption else "center", POSITIONS, where),
        size_pct=_num(raw, "size_pct", 4.2 if caption else 7.0, 1.5, 20.0, where),
        color=_color(raw, "#FFFFFF", where), box=box, caption=caption)


def _list(raw, key, limit):
    v = raw.get(key, [])
    if not isinstance(v, list):
        raise TimelineError(f"{key}: expected a list")
    if len(v) > limit:
        raise TimelineError(f"{key}: at most {limit} items (got {len(v)})")
    return v


def parse_timeline(raw: dict, max_total_s: float = MAX_TOTAL_S) -> Timeline:
    raw = _obj(raw, "timeline")
    _keys(raw, TOP_KEYS, "timeline")
    if raw.get("version", 1) != 1:
        raise TimelineError("version: only version 1 is supported")
    resolution = int(_num(raw, "resolution", 720, 1, 100000, "timeline"))
    if resolution not in RESOLUTIONS:
        raise TimelineError(f"resolution: must be one of {list(RESOLUTIONS)}")
    fps = int(_num(raw, "fps", 30, 1, 1000, "timeline"))
    if fps not in FPS_CHOICES:
        raise TimelineError(f"fps: must be one of {list(FPS_CHOICES)}")
    font = raw.get("font", DEFAULT_FONT)
    if not isinstance(font, str) or not re.fullmatch(r"[A-Za-z0-9 _.-]{1,60}", font):
        raise TimelineError("font: a font family name (letters, digits, spaces)")

    clips_raw = _list(raw, "clips", MAX_CLIPS)
    if not clips_raw:
        raise TimelineError("clips: add at least one clip")
    clips = tuple(_clip(c, i) for i, c in enumerate(clips_raw))
    texts = tuple(_text(t, f"texts[{i}]", False) for i, t in enumerate(_list(raw, "texts", MAX_TEXTS)))
    captions = tuple(_text(t, f"captions[{i}]", True)
                     for i, t in enumerate(_list(raw, "captions", MAX_TEXTS * 3)))

    music = logo = None
    if raw.get("music") is not None:
        m = _obj(raw["music"], "music")
        _keys(m, {"src", "volume", "fade_in_s", "fade_out_s", "loop"}, "music")
        loop = m.get("loop", True)
        if not isinstance(loop, bool):
            raise TimelineError("music.loop: must be true or false")
        music = Music(_src(m, "music"), _num(m, "volume", 0.25, 0.0, 2.0, "music"),
                      _num(m, "fade_in_s", 0.0, 0.0, 30.0, "music"),
                      _num(m, "fade_out_s", 1.5, 0.0, 30.0, "music"), loop)
    if raw.get("logo") is not None:
        g = _obj(raw["logo"], "logo")
        _keys(g, {"src", "position", "width_pct", "opacity", "margin_pct"}, "logo")
        logo = Logo(_src(g, "logo"), _choice(g, "position", "top_right", LOGO_POSITIONS, "logo"),
                    _num(g, "width_pct", 15.0, 3.0, 50.0, "logo"),
                    _num(g, "opacity", 1.0, 0.05, 1.0, "logo"),
                    _num(g, "margin_pct", 3.0, 0.0, 20.0, "logo"))

    tl = Timeline(aspect_ratio=_choice(raw, "aspect_ratio", "9:16", tuple(ASPECTS), "timeline"),
                  resolution=resolution, fps=fps, font=font, clips=clips, texts=texts,
                  captions=captions, music=music, logo=logo)

    check_transitions(clips, [c.duration_s for c in clips])
    total = tl.estimated_duration()
    if total is not None and total > max_total_s + 1e-6:
        raise TimelineError(f"the video would be {total:.0f}s long; the limit is {max_total_s:.0f}s")
    return tl
