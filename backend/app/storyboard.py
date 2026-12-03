"""The storyboard: an editable list of scenes between the user's idea and the Timeline.

    brief --(writer)--> scenes --(user edits: reorder / remove / regenerate)--> timeline

This module is pure logic (no database, no FFmpeg): validating what a writer returns, and
turning scenes into a Timeline document that the render engine understands.
"""
from __future__ import annotations

import uuid

from .presets import Preset
from .timeline import TimelineError, parse_timeline

MAX_SCENES = 20
MIN_SCENE_S, MAX_SCENE_S = 1.5, 12.0
MAX_TOTAL_S = 175.0          # a little under the 180 s product limit, so transitions never push it over
MAX_CAPTION, MAX_PROMPT, MAX_TITLE = 90, 600, 60


class StoryboardError(ValueError):
    pass


def new_scene_id() -> str:
    return uuid.uuid4().hex[:8]


def clean_scene(raw: dict, photos: list[str], default_s: float) -> dict:
    """Validate one scene from a writer or from the user. `photos` are storage keys of the uploads."""
    if not isinstance(raw, dict):
        raise StoryboardError("a scene must be an object")
    caption = str(raw.get("caption") or "").strip()
    if not caption:
        raise StoryboardError("every scene needs a caption")
    try:
        dur = float(raw.get("duration_s") or default_s)
    except (TypeError, ValueError):
        dur = default_s
    idx = raw.get("photo_index")
    photo = raw.get("photo")                                  # already a storage key (edits)
    if photo is None and isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(photos):
        photo = photos[idx]
    return {
        "id": raw.get("id") or new_scene_id(),
        "title": str(raw.get("title") or "Scene").strip()[:MAX_TITLE],
        "caption": caption[:MAX_CAPTION],
        "visual_prompt": str(raw.get("visual_prompt") or caption).strip()[:MAX_PROMPT],
        "duration_s": round(min(MAX_SCENE_S, max(MIN_SCENE_S, dur)), 1),
        "photo": photo,
        "job_id": raw.get("job_id"),
    }


def clean_scenes(raw_scenes, photos: list[str], default_s: float) -> list[dict]:
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise StoryboardError("the storyboard has no scenes")
    scenes, total = [], 0.0
    for raw in raw_scenes[:MAX_SCENES]:
        scene = clean_scene(raw, photos, default_s)
        if scenes and total + scene["duration_s"] > MAX_TOTAL_S:
            break                                              # keep the whole video inside the 3 minute limit
        total += scene["duration_s"]
        scenes.append(scene)
    return scenes


def total_duration(scenes: list[dict]) -> float:
    return round(sum(s["duration_s"] for s in scenes), 1)


def storyboard_to_timeline(sb: dict, preset: Preset, clips: dict[str, dict] | None = None) -> dict:
    """Scenes -> Timeline JSON.

    Standard mode: every scene needs a photo (an image clip, with the preset's motion and transition).
    AI mode: `clips` maps scene id -> {"src", "duration_s"} for finished AI clips; the real length of
    each clip is used, never the scene's planned length when the AI made it shorter.
    """
    scenes = sb["scenes"]
    if not scenes:
        raise StoryboardError("the storyboard has no scenes")
    ai = sb.get("mode") == "ai"
    missing = []
    timeline_clips, spans = [], []                     # spans: (start, end) of each scene on the timeline
    end = 0.0
    for i, scene in enumerate(scenes):
        if ai:
            clip = (clips or {}).get(scene["id"])
            if not clip:
                missing.append(f"scene {i + 1} ({scene['title']}): AI clip not ready")
                continue
            length = min(scene["duration_s"], clip["duration_s"]) if clip.get("duration_s") else scene["duration_s"]
            entry = {"type": "video", "src": clip["src"], "duration_s": round(length, 2), "fit": preset.fit}
        else:
            if not scene.get("photo"):
                missing.append(f"scene {i + 1} ({scene['title']}): no photo; upload one or switch to AI mode")
                continue
            length = scene["duration_s"]
            entry = {"type": "image", "src": scene["photo"], "duration_s": length,
                     "motion": preset.motions[i % len(preset.motions)], "fit": preset.fit}
        first = not timeline_clips
        if not first:
            entry["transition_in"] = {"type": preset.transition, "duration_s": preset.transition_s}
        start = 0.0 if first else max(0.0, end - preset.transition_s)
        end = start + length
        spans.append((start, end))
        timeline_clips.append(entry)
    if missing:
        raise StoryboardError("cannot build the video yet: " + "; ".join(missing))

    captions, texts = [], []
    for i, (scene, (start, stop)) in enumerate(zip(scenes, spans)):
        s, e = round(start + 0.3, 2), round(stop - 0.2, 2)
        if e <= s:
            continue
        last = i == len(scenes) - 1 and len(scenes) > 1
        item = {"text": scene["caption"], "start_s": s, "end_s": e}
        if last:                                           # the call to action gets a bold centred card
            texts.append({**item, "position": "center", "size_pct": 8.0, "box": True})
        else:
            captions.append({**item, "position": preset.caption_position, "size_pct": preset.caption_size_pct})
    if sb.get("title") and spans:
        t_end = round(min(3.0, spans[0][1] - 0.3), 2)
        if t_end > 0.5:
            texts.insert(0, {"text": sb["title"], "start_s": 0.2, "end_s": t_end, "position": "top",
                             "size_pct": 6.5, "box": True})
    doc = {"version": 1, "aspect_ratio": sb["aspect_ratio"], "resolution": 720, "fps": 30,
           "clips": timeline_clips, "texts": texts, "captions": captions}
    try:
        parse_timeline(doc)
    except TimelineError as exc:
        raise StoryboardError(f"the storyboard does not make a valid video: {exc}") from None
    return doc
