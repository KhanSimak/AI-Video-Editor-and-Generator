"""Storyboard logic: validating scenes and turning them into a valid Timeline (pure, no database)."""
import pytest

from app.llm import Brief, MockWriter, plan_scene_count
from app.presets import PRESETS, get_preset
from app.storyboard import (
    MAX_CAPTION, MAX_TOTAL_S, StoryboardError, clean_scene, clean_scenes, storyboard_to_timeline,
)
from app.timeline import parse_timeline

PHOTOS = [f"uploads/p{i}.png" for i in range(4)]


def scene(i, **kw):
    return {"id": f"s{i}", "title": f"Scene {i}", "caption": f"Caption {i}", "visual_prompt": "x",
            "duration_s": 4.0, "photo": PHOTOS[i % 4], "job_id": None, **kw}


def sb(n=3, preset="real_estate", mode="standard", **kw):
    return {"id": "sb", "title": "Villa tour", "preset": preset, "aspect_ratio": get_preset(preset).aspect_ratio,
            "mode": mode, "scenes": [scene(i) for i in range(n)], **kw}


def test_scene_cleaning_clamps_and_maps_photos():
    s = clean_scene({"caption": "x" * 500, "duration_s": 99, "photo_index": 1}, PHOTOS, 4)
    assert len(s["caption"]) == MAX_CAPTION and s["duration_s"] == 12.0 and s["photo"] == PHOTOS[1]
    assert clean_scene({"caption": "a", "duration_s": 0.1}, PHOTOS, 4)["duration_s"] == 1.5
    assert clean_scene({"caption": "a", "duration_s": "oops"}, PHOTOS, 4)["duration_s"] == 4
    for bad in (7, -1, True, "1", None):                        # nonsense photo numbers are ignored, never crash
        assert clean_scene({"caption": "a", "photo_index": bad}, PHOTOS, 4)["photo"] is None


@pytest.mark.parametrize("raw", [[], None, "text", {"a": 1}])
def test_no_scenes_is_an_error(raw):
    with pytest.raises(StoryboardError, match="no scenes"):
        clean_scenes(raw, PHOTOS, 4)


def test_scene_needs_a_caption_and_must_be_an_object():
    with pytest.raises(StoryboardError, match="caption"):
        clean_scene({"caption": "   "}, [], 4)
    with pytest.raises(StoryboardError, match="object"):
        clean_scene("scene", [], 4)


def test_too_many_scenes_are_trimmed_to_the_three_minute_limit():
    scenes = clean_scenes([{"caption": f"c{i}", "duration_s": 12} for i in range(30)], [], 5)
    assert sum(s["duration_s"] for s in scenes) <= MAX_TOTAL_S and len(scenes) <= 14


def test_standard_timeline_structure():
    p = get_preset("real_estate")
    doc = storyboard_to_timeline(sb(3), p)
    clips = doc["clips"]
    assert [c["type"] for c in clips] == ["image"] * 3 and doc["aspect_ratio"] == "16:9"
    assert [c["motion"] for c in clips] == list(p.motions[:3])
    assert "transition_in" not in clips[0]
    assert clips[1]["transition_in"] == {"type": "dissolve", "duration_s": 0.8}
    # captions sit inside their own scene; the last scene becomes a bold centred call-to-action card
    assert [c["text"] for c in doc["captions"]] == ["Caption 0", "Caption 1"]
    assert doc["captions"][0]["start_s"] == pytest.approx(0.3)
    assert doc["captions"][1]["start_s"] == pytest.approx(4 - 0.8 + 0.3)     # scene 2 starts after the overlap
    cta = [t for t in doc["texts"] if t["text"] == "Caption 2"][0]
    assert cta["position"] == "center" and cta["box"] is True
    assert doc["texts"][0]["text"] == "Villa tour" and doc["texts"][0]["position"] == "top"
    assert parse_timeline(doc).estimated_duration() == pytest.approx(4 * 3 - 0.8 * 2)


def test_single_scene_is_a_plain_caption_not_a_cta():
    doc = storyboard_to_timeline(sb(1), get_preset("marketing"))
    assert [c["text"] for c in doc["captions"]] == ["Caption 0"] and len(doc["clips"]) == 1


def test_standard_mode_names_the_scenes_that_lack_a_photo():
    storyboard = sb(3)
    storyboard["scenes"][1]["photo"] = None
    with pytest.raises(StoryboardError, match=r"scene 2 \(Scene 1\): no photo"):
        storyboard_to_timeline(storyboard, get_preset("real_estate"))


def test_ai_mode_uses_real_clip_lengths_and_reports_missing_clips():
    p = get_preset("social")
    storyboard = sb(3, preset="social", mode="ai")
    with pytest.raises(StoryboardError, match="AI clip not ready"):
        storyboard_to_timeline(storyboard, p, {"s0": {"src": "clips/a.mp4", "duration_s": 3}})
    clips = {"s0": {"src": "clips/a.mp4", "duration_s": 3.0},        # AI made it shorter than planned (4 s)
             "s1": {"src": "clips/b.mp4", "duration_s": 9.0},        # AI made it longer: planned length wins
             "s2": {"src": "clips/c.mp4", "duration_s": None}}
    doc = storyboard_to_timeline(storyboard, p, clips)
    assert [(c["type"], c["duration_s"]) for c in doc["clips"]] == [("video", 3.0), ("video", 4.0), ("video", 4.0)]


@pytest.mark.parametrize("key", list(PRESETS))
def test_every_preset_with_the_mock_writer_gives_a_valid_video(key):
    p = get_preset(key)
    for n_photos in (0, 2, 6):
        n = plan_scene_count(p, 30, n_photos)
        raw = MockWriter().write_storyboard(Brief("Sunset Villa with a pool", p, n, 30, n_photos))
        scenes = clean_scenes(raw["scenes"], PHOTOS[:n_photos] + ["uploads/x%d.png" % i for i in range(max(0, n_photos - 4))], 5)
        for s in scenes:                                          # make it renderable in standard mode
            s["photo"] = s["photo"] or PHOTOS[0]
        doc = storyboard_to_timeline({"title": raw["title"], "aspect_ratio": p.aspect_ratio, "mode": "standard",
                                      "scenes": scenes}, p)
        assert parse_timeline(doc).estimated_duration() <= 180 and len(doc["clips"]) == len(scenes)
