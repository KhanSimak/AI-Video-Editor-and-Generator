"""Timeline validation: bad documents must be rejected with a message that names the field."""
import copy

import pytest

from app.timeline import TimelineError, parse_timeline

BASE = {"aspect_ratio": "9:16", "clips": [{"type": "image", "src": "uploads/a.jpg", "duration_s": 4}]}


def make(**changes):
    doc = copy.deepcopy(BASE)
    doc.update(changes)
    return doc


def bad(doc, match):
    with pytest.raises(TimelineError, match=match):
        parse_timeline(doc)


def test_minimal_timeline_gets_sensible_defaults():
    tl = parse_timeline(BASE)
    assert (tl.aspect_ratio, tl.resolution, tl.fps) == ("9:16", 720, 30)
    assert tl.clips[0].fit == "cover" and tl.clips[0].motion == "none"
    assert tl.estimated_duration() == 4


def test_unknown_fields_are_rejected_to_catch_typos():
    bad(make(clips=[{"type": "image", "src": "a.jpg", "duraton_s": 4}]), r"unknown field.*duraton_s")
    bad(make(colour="red"), r"unknown field")


@pytest.mark.parametrize("doc,match", [
    (make(aspect_ratio="3:2"), "aspect_ratio"),
    (make(resolution=999), "resolution"),
    (make(fps=17), "fps"),
    (make(clips=[]), "at least one clip"),
    (make(font="bad;font"), "font"),
    (make(version=2), "version"),
])
def test_top_level_validation(doc, match):
    bad(doc, match)


@pytest.mark.parametrize("src", ["/etc/passwd", "../secret.mp4", "a/../../b.jpg", "C:\\x.png", "", None])
def test_source_must_be_a_safe_relative_storage_key(src):
    bad(make(clips=[{"type": "image", "src": src}]), r"clips\[0\]\.src")


def test_transition_rules():
    two = [{"type": "image", "src": "a.jpg", "duration_s": 2},
           {"type": "image", "src": "b.jpg", "duration_s": 2, "transition_in": {"type": "fade", "duration_s": 0.5}}]
    assert parse_timeline(make(clips=two)).clips[1].transition.name == "fade"
    first = copy.deepcopy(two)
    first[0]["transition_in"] = "fade"
    bad(make(clips=first), "first clip")
    too_long = copy.deepcopy(two)
    too_long[1]["transition_in"]["duration_s"] = 2.0
    bad(make(clips=too_long), "transitions take")
    bad(make(clips=[two[0], {**two[1], "transition_in": "swirl"}]), "transition_in.type")


def test_shorthand_transition_uses_default_length():
    clips = [{"type": "image", "src": "a.jpg"}, {"type": "image", "src": "b.jpg", "transition_in": "dissolve"}]
    assert parse_timeline(make(clips=clips)).clips[1].transition.duration_s == 0.5


def test_image_and_video_only_options():
    bad(make(clips=[{"type": "image", "src": "a.jpg", "trim_start_s": 1}]), "videos only")
    bad(make(clips=[{"type": "video", "src": "a.mp4", "motion": "zoom_in"}]), "images only")
    assert parse_timeline(make(clips=[{"type": "video", "src": "a.mp4"}])).clips[0].duration_s is None


def test_three_minute_limit_for_known_durations():
    clips = [{"type": "image", "src": f"{i}.jpg", "duration_s": 30} for i in range(7)]  # 210 s
    bad(make(clips=clips), "limit is 180s")
    ok = [{"type": "image", "src": f"{i}.jpg", "duration_s": 30} for i in range(6)]      # exactly 180 s
    assert parse_timeline(make(clips=ok)).estimated_duration() == 180


def test_crop_must_stay_inside_the_picture():
    clip = {"type": "image", "src": "a.jpg", "crop": {"x": 0.6, "y": 0, "w": 0.6, "h": 1}}
    bad(make(clips=[clip]), "leaves the picture")


def test_text_and_caption_validation():
    ok = {"text": "Hi", "start_s": 0, "end_s": 2}
    tl = parse_timeline(make(texts=[ok], captions=[ok]))
    assert tl.texts[0].position == "center" and tl.captions[0].position == "bottom"
    bad(make(texts=[{"text": "Hi", "start_s": 3, "end_s": 2}]), "end_s must be after")
    bad(make(texts=[{"text": "  ", "start_s": 0, "end_s": 1}]), "text: required")
    bad(make(texts=[{**ok, "color": "red"}]), "#RRGGBB")
    bad(make(captions=[{**ok, "position": "left"}]), "position")


def test_music_and_logo_validation():
    assert parse_timeline(make(music={"src": "m.mp3"}, logo={"src": "l.png"})).music.volume == 0.25
    bad(make(music={"src": "m.mp3", "volume": 9}), "music.volume")
    bad(make(logo={"src": "l.png", "position": "middle"}), "logo.position")
