"""Edit operations: the ONLY ways an AI command may change a timeline.

The AI never rewrites the Timeline JSON. It proposes a short list of operations from the fixed
vocabulary below; this module checks each one, applies them to a COPY, validates the result with
the normal timeline validator, and returns the new document plus plain-language descriptions of
what changed. If anything is wrong, nothing is applied (all or nothing).

Numbering is 1-based, as a person would say it ("clip 2"), and refers to the timeline as it is
after the operations before it in the list.
"""
from __future__ import annotations

import copy

from .timeline import TimelineError, parse_timeline

MAX_OPS = 30


class EditError(ValueError):
    pass


# Human-readable vocabulary, also shown to the LLM in its prompt (keep in sync with the code below).
VOCABULARY = """\
{"op":"set_clip","clip":N|"all","fields":{...}}        fields: duration_s (seconds), motion (photos only: none|zoom_in|zoom_out|pan_left|pan_right), fit (cover|contain|blur), trim_start_s (videos only), keep_audio (videos only, true|false), volume (videos only, 0-4)
{"op":"set_transition","clip":N|"all","type":"cut|fade|dissolve|wipeleft|wiperight|slideleft|slideright|circleopen","duration_s":0.1-3}   (transition INTO clip N; clip 1 has none; "cut" removes it)
{"op":"move_clip","clip":N,"to":M}
{"op":"swap_clips","a":N,"b":M}
{"op":"remove_clip","clip":N}
{"op":"duplicate_clip","clip":N}
{"op":"add_text","kind":"title|caption","text":"...","at":"start|end"  OR  "start_s":x,"end_s":y, optional "position":"top|center|bottom","size_pct":1.5-20,"color":"#RRGGBB","box":true|false}
{"op":"set_text","kind":"title|caption","index":N,"fields":{text,start_s,end_s,position,size_pct,color,box}}
{"op":"remove_text","kind":"title|caption","index":N|"all"}
{"op":"set_project","fields":{"aspect_ratio":"16:9|9:16|1:1|4:5","resolution":480|720|1080,"fps":24|25|30|60}}
{"op":"set_music","fields":{"volume":0-2,"fade_in_s":0-30,"fade_out_s":0-30}}   (only if the timeline already has music)
{"op":"remove_music"}
{"op":"set_logo","fields":{"position":"top_left|top_right|bottom_left|bottom_right","width_pct":3-50,"opacity":0.05-1}}   (only if there is a logo)
{"op":"remove_logo"}"""

CLIP_FIELDS = {"duration_s", "motion", "fit", "trim_start_s", "keep_audio", "volume"}
IMAGE_ONLY = {"motion"}
VIDEO_ONLY = {"trim_start_s", "keep_audio", "volume"}
TEXT_FIELDS = {"text", "start_s", "end_s", "position", "size_pct", "color", "box"}
PROJECT_FIELDS = {"aspect_ratio", "resolution", "fps"}
MUSIC_FIELDS = {"volume", "fade_in_s", "fade_out_s"}
LOGO_FIELDS = {"position", "width_pct", "opacity"}
KIND_LIST = {"title": "texts", "caption": "captions"}


def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise EditError(f"{what} must be a number")
    return v


def _fmt(v):
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _clip_numbers(doc: dict, ref, what: str, allow_all: bool = False) -> list[int]:
    """-> list of 0-based clip indexes for a 1-based reference (or 'all')."""
    n = len(doc["clips"])
    if ref == "all":
        if not allow_all:
            raise EditError(f"{what}: 'all' is not allowed here")
        return list(range(n))
    if isinstance(ref, bool) or not isinstance(ref, int):
        raise EditError(f"{what}: clip must be a whole number (1 to {n}) or \"all\"")
    if not 1 <= ref <= n:
        raise EditError(f"{what}: there is no clip {ref}; the timeline has {n} clip{'s' if n != 1 else ''}")
    return [ref - 1]


def _only(fields, allowed, what):
    if not isinstance(fields, dict) or not fields:
        raise EditError(f"{what}: 'fields' must be a non-empty object")
    bad = sorted(set(fields) - allowed)
    if bad:
        raise EditError(f"{what}: cannot change {', '.join(bad)}; allowed: {', '.join(sorted(allowed))}")


def effective_total(doc: dict, asset_len=None) -> float | None:
    """Length of the video in seconds, using real file lengths (asset_len(src)) for videos without a set length."""
    total, end = 0.0, 0.0
    for i, c in enumerate(doc.get("clips", [])):
        length = c.get("duration_s")
        if length is None and c.get("type") == "video" and asset_len:
            full = asset_len(c["src"])
            length = max(0.5, full - (c.get("trim_start_s") or 0)) if full else None
        if length is None:
            return None
        tin = (c.get("transition_in") or {}).get("duration_s", 0) if i else 0
        start = max(0.0, end - tin) if i else 0.0
        end = start + length
        total = end
    return round(total, 2)


def apply_operations(doc: dict, ops: list, total_s: float | None = None) -> tuple[dict, list[str]]:
    """-> (new timeline, descriptions of the changes). Raises EditError; never half-applies."""
    if not isinstance(ops, list):
        raise EditError("operations must be a list")
    if len(ops) > MAX_OPS:
        raise EditError(f"too many operations at once (at most {MAX_OPS})")
    new = copy.deepcopy(doc)
    new.setdefault("texts", [])
    new.setdefault("captions", [])
    notes: list[str] = []
    for i, op in enumerate(ops, 1):
        if not isinstance(op, dict) or not isinstance(op.get("op"), str):
            raise EditError(f"operation {i}: must be an object with an 'op' name")
        handler = _HANDLERS.get(op["op"])
        if not handler:
            raise EditError(f"operation {i}: unknown operation {op['op']!r}")
        try:
            handler(new, op, notes, total_s)
        except EditError as exc:
            raise EditError(f"operation {i} ({op['op']}): {exc}") from None
    if new["clips"]:
        new["clips"][0].pop("transition_in", None)       # the first clip never has a transition
    try:
        parse_timeline(new)
    except TimelineError as exc:
        raise EditError(f"the result would not be a valid video: {exc}") from None
    return new, notes


# ---------------------------------------------------------------- handlers
def _set_clip(doc, op, notes, _t):
    fields = op.get("fields")
    _only(fields, CLIP_FIELDS, "set_clip")
    explicit = op.get("clip") != "all"
    for idx in _clip_numbers(doc, op.get("clip"), "set_clip", allow_all=True):
        clip = doc["clips"][idx]
        for key, value in fields.items():
            if key in IMAGE_ONLY and clip["type"] != "image" or key in VIDEO_ONLY and clip["type"] != "video":
                if explicit:
                    kind = "photos" if key in IMAGE_ONLY else "videos"
                    raise EditError(f"{key} applies to {kind} only, and clip {idx + 1} is a {clip['type']}")
                continue                                      # "all": quietly skip clips it does not apply to
            if key in ("duration_s", "trim_start_s", "volume"):
                _num(value, key)
            before = clip.get(key)
            if value is None or (key == "trim_start_s" and value == 0) or (key == "keep_audio" and value is True):
                clip.pop(key, None)
            else:
                clip[key] = value
            if before != clip.get(key):
                notes.append(f"Clip {idx + 1}: {key.replace('_s', '').replace('_', ' ')} "
                             f"{_fmt(before) if before is not None else 'default'} → {_fmt(clip.get(key, 'default'))}"
                             + ("s" if key in ("duration_s", "trim_start_s") else ""))


def _set_transition(doc, op, notes, _t):
    name = op.get("type")
    dur = op.get("duration_s")
    if dur is not None:
        _num(dur, "duration_s")
    for idx in _clip_numbers(doc, op.get("clip"), "set_transition", allow_all=True):
        if idx == 0:
            if op.get("clip") != "all":
                raise EditError("the first clip has nothing to transition from")
            continue
        clip = doc["clips"][idx]
        if name == "cut":
            if clip.pop("transition_in", None):
                notes.append(f"Clip {idx + 1}: removed the transition")
            continue
        old = clip.get("transition_in")
        clip["transition_in"] = {"type": name, "duration_s": dur if dur is not None else (old or {}).get("duration_s", 0.5)}
        if old != clip["transition_in"]:
            notes.append(f"Clip {idx + 1}: transition → {name} ({_fmt(clip['transition_in']['duration_s'])}s)")


def _move(doc, op, notes, _t):
    (src,) = _clip_numbers(doc, op.get("clip"), "move_clip")
    (dst,) = _clip_numbers(doc, op.get("to"), "move_clip")
    if src != dst:
        doc["clips"].insert(dst, doc["clips"].pop(src))
        notes.append(f"Moved clip {src + 1} to position {dst + 1}")


def _swap(doc, op, notes, _t):
    (a,) = _clip_numbers(doc, op.get("a"), "swap_clips")
    (b,) = _clip_numbers(doc, op.get("b"), "swap_clips")
    if a != b:
        doc["clips"][a], doc["clips"][b] = doc["clips"][b], doc["clips"][a]
        notes.append(f"Swapped clips {a + 1} and {b + 1}")


def _remove(doc, op, notes, _t):
    (i,) = _clip_numbers(doc, op.get("clip"), "remove_clip")
    if len(doc["clips"]) == 1:
        raise EditError("a video needs at least one clip")
    del doc["clips"][i]
    notes.append(f"Removed clip {i + 1}")


def _duplicate(doc, op, notes, _t):
    (i,) = _clip_numbers(doc, op.get("clip"), "duplicate_clip")
    copy_ = copy.deepcopy(doc["clips"][i])
    copy_.pop("transition_in", None)
    doc["clips"].insert(i + 1, copy_)
    notes.append(f"Duplicated clip {i + 1}")


def _kind(op):
    kind = op.get("kind")
    if kind not in KIND_LIST:
        raise EditError("kind must be \"title\" or \"caption\"")
    return kind, KIND_LIST[kind]


def _add_text(doc, op, notes, total):
    kind, listname = _kind(op)
    text = op.get("text")
    if not isinstance(text, str) or not text.strip():
        raise EditError("text is required")
    if "start_s" in op or "end_s" in op:
        start, end = _num(op.get("start_s", 0), "start_s"), _num(op.get("end_s", 3), "end_s")
    else:
        if not total:
            raise EditError("the video length is not known, so use start_s and end_s instead of 'at'")
        where = op.get("at", "start")
        span = min(3.0, max(0.5, total - 0.5))
        if where == "start":
            start, end = 0.2, round(0.2 + span, 2)
        elif where == "end":
            start, end = round(max(0.0, total - span - 0.2), 2), round(total - 0.2, 2)
        else:
            raise EditError("'at' must be \"start\" or \"end\"")
    item = {"text": text.strip(), "start_s": start, "end_s": end}
    default_pos = "top" if kind == "title" else "bottom"
    item["position"] = op.get("position", default_pos)
    if kind == "title":
        item["box"] = op.get("box", True)
    for key in ("size_pct", "color", "box"):
        if key in op:
            item[key] = op[key]
    doc[listname].append(item)
    notes.append(f"Added {kind} “{item['text']}” ({_fmt(start)}s to {_fmt(end)}s)")


def _text_index(doc, op, listname, kind, allow_all=False):
    items = doc[listname]
    ref = op.get("index")
    if ref == "all" and allow_all:
        return list(range(len(items)))
    if isinstance(ref, bool) or not isinstance(ref, int) or not 1 <= ref <= len(items):
        raise EditError(f"there is no {kind} {ref}; the timeline has {len(items)}")
    return [ref - 1]


def _set_text(doc, op, notes, _t):
    kind, listname = _kind(op)
    fields = op.get("fields")
    _only(fields, TEXT_FIELDS, "set_text")
    (i,) = _text_index(doc, op, listname, kind)
    item = doc[listname][i]
    for key, value in fields.items():
        before = item.get(key)
        item[key] = value
        if before != value:
            notes.append(f"{kind.capitalize()} {i + 1}: {key.replace('_s', '').replace('_', ' ')} → {_fmt(value)}")


def _remove_text(doc, op, notes, _t):
    kind, listname = _kind(op)
    if not doc[listname]:
        notes.append(f"No {kind}s to remove")
        return
    for i in sorted(_text_index(doc, op, listname, kind, allow_all=True), reverse=True):
        del doc[listname][i]
    notes.append(f"Removed {'all ' + kind + 's' if op.get('index') == 'all' else kind + ' ' + str(op.get('index'))}")


def _set_project(doc, op, notes, _t):
    fields = op.get("fields")
    _only(fields, PROJECT_FIELDS, "set_project")
    for key, value in fields.items():
        if doc.get(key) != value:
            notes.append(f"Project {key.replace('_', ' ')}: {_fmt(doc.get(key, 'default'))} → {_fmt(value)}")
        doc[key] = value


def _set_music(doc, op, notes, _t):
    if not doc.get("music"):
        raise EditError("there is no background music; add a track from the library first")
    fields = op.get("fields")
    _only(fields, MUSIC_FIELDS, "set_music")
    for key, value in fields.items():
        _num(value, key)
        before = doc["music"].get(key)
        doc["music"][key] = value
        if before != value:
            notes.append(f"Music {key.replace('_s', '').replace('_', ' ')}: {_fmt(before) if before is not None else 'default'} → {_fmt(value)}")


def _remove_music(doc, op, notes, _t):
    if doc.pop("music", None):
        notes.append("Removed the background music")
    else:
        notes.append("There was no music to remove")


def _set_logo(doc, op, notes, _t):
    if not doc.get("logo"):
        raise EditError("there is no logo; pick one in the editor first")
    fields = op.get("fields")
    _only(fields, LOGO_FIELDS, "set_logo")
    for key, value in fields.items():
        before = doc["logo"].get(key)
        doc["logo"][key] = value
        if before != value:
            notes.append(f"Logo {key.replace('_', ' ')}: {_fmt(before) if before is not None else 'default'} → {_fmt(value)}")


def _remove_logo(doc, op, notes, _t):
    if doc.pop("logo", None):
        notes.append("Removed the logo")
    else:
        notes.append("There was no logo to remove")


_HANDLERS = {"set_clip": _set_clip, "set_transition": _set_transition, "move_clip": _move, "swap_clips": _swap,
             "remove_clip": _remove, "duplicate_clip": _duplicate, "add_text": _add_text, "set_text": _set_text,
             "remove_text": _remove_text, "set_project": _set_project, "set_music": _set_music,
             "remove_music": _remove_music, "set_logo": _set_logo, "remove_logo": _remove_logo}
