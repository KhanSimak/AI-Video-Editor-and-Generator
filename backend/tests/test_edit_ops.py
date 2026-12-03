"""Edit operations: each one, each refusal, and 'all or nothing'."""
import copy

import pytest

from app.edit_ops import EditError, MAX_OPS, apply_operations, effective_total
from app.timeline import parse_timeline


def doc():
    return {"version": 1, "aspect_ratio": "9:16", "resolution": 720, "fps": 30,
            "clips": [{"type": "image", "src": "a.png", "duration_s": 4, "motion": "zoom_in", "fit": "cover"},
                      {"type": "image", "src": "b.png", "duration_s": 5, "motion": "none", "fit": "cover",
                       "transition_in": {"type": "fade", "duration_s": 0.5}},
                      {"type": "video", "src": "c.mp4", "fit": "cover", "transition_in": {"type": "dissolve", "duration_s": 0.5}}],
            "texts": [{"text": "Hello", "start_s": 0.2, "end_s": 3}], "captions": [{"text": "cap", "start_s": 1, "end_s": 3}],
            "music": {"src": "m.mp3", "volume": 0.25, "fade_out_s": 1.5}, "logo": {"src": "l.png", "position": "top_right", "width_pct": 15}}


def run(*ops, d=None, total=20.0):
    return apply_operations(d or doc(), list(ops), total)


def fails(*ops, match):
    d = doc()
    before = copy.deepcopy(d)
    with pytest.raises(EditError, match=match):
        apply_operations(d, list(ops), 20.0)
    assert d == before                                   # the input is never touched


def test_set_clip_fields_and_descriptions():
    new, notes = run({"op": "set_clip", "clip": 1, "fields": {"duration_s": 2.5, "fit": "blur"}})
    assert new["clips"][0]["duration_s"] == 2.5 and new["clips"][0]["fit"] == "blur"
    assert notes == ["Clip 1: duration 4 → 2.5s", "Clip 1: fit cover → blur"]
    new, _ = run({"op": "set_clip", "clip": 3, "fields": {"trim_start_s": 1.5, "keep_audio": False, "duration_s": 2}})
    assert new["clips"][2]["trim_start_s"] == 1.5 and new["clips"][2]["keep_audio"] is False
    new, _ = run({"op": "set_clip", "clip": 3, "fields": {"keep_audio": True, "trim_start_s": 0}}, d=new)
    assert "keep_audio" not in new["clips"][2] and "trim_start_s" not in new["clips"][2]


def test_all_skips_clips_the_field_does_not_apply_to_but_a_single_clip_refuses():
    new, notes = run({"op": "set_clip", "clip": "all", "fields": {"motion": "pan_left"}})
    assert [c.get("motion") for c in new["clips"]] == ["pan_left", "pan_left", None] and len(notes) == 2
    fails({"op": "set_clip", "clip": 3, "fields": {"motion": "zoom_in"}}, match="photos only, and clip 3 is a video")
    fails({"op": "set_clip", "clip": 1, "fields": {"keep_audio": False}}, match="videos only")


@pytest.mark.parametrize("op,match", [
    ({"op": "set_clip", "clip": 9, "fields": {"fit": "blur"}}, "there is no clip 9; the timeline has 3"),
    ({"op": "set_clip", "clip": 0, "fields": {"fit": "blur"}}, "no clip 0"),
    ({"op": "set_clip", "clip": "1", "fields": {"fit": "blur"}}, "whole number"),
    ({"op": "set_clip", "clip": True, "fields": {"fit": "blur"}}, "whole number"),
    ({"op": "set_clip", "clip": 1, "fields": {"src": "x.png"}}, "cannot change src"),
    ({"op": "set_clip", "clip": 1, "fields": {}}, "non-empty"),
    ({"op": "set_clip", "clip": 1, "fields": {"duration_s": "long"}}, "must be a number"),
    ({"op": "set_clip", "clip": 1, "fields": {"duration_s": 0.1}}, "be a valid video"),
    ({"op": "set_clip", "clip": 1, "fields": {"fit": "stretch"}}, "be a valid video"),
    ({"op": "teleport"}, "unknown operation 'teleport'"),
    ({"op": 5}, "'op' name"),
    ("remove everything", "must be an object"),
])
def test_refusals(op, match):
    fails(op, match=match)


def test_transitions():
    new, notes = run({"op": "set_transition", "clip": "all", "type": "wipeleft", "duration_s": 0.8})
    assert new["clips"][1]["transition_in"] == {"type": "wipeleft", "duration_s": 0.8} and "transition_in" not in new["clips"][0]
    assert len(notes) == 2
    new, notes = run({"op": "set_transition", "clip": "all", "type": "cut"})
    assert all("transition_in" not in c for c in new["clips"]) and len(notes) == 2
    new, _ = run({"op": "set_transition", "clip": 2, "type": "slideleft"})
    assert new["clips"][1]["transition_in"] == {"type": "slideleft", "duration_s": 0.5}         # keeps the old length
    fails({"op": "set_transition", "clip": 1, "type": "fade"}, match="first clip has nothing")
    fails({"op": "set_transition", "clip": 2, "type": "swirl"}, match="be a valid video")
    fails({"op": "set_transition", "clip": 2, "type": "fade", "duration_s": 9}, match="be a valid video")


def test_ordering_ops_and_first_clip_never_keeps_a_transition():
    new, _ = run({"op": "move_clip", "clip": 2, "to": 1})
    assert [c["src"] for c in new["clips"]] == ["b.png", "a.png", "c.mp4"] and "transition_in" not in new["clips"][0]
    new, _ = run({"op": "swap_clips", "a": 1, "b": 3})
    assert [c["src"] for c in new["clips"]] == ["c.mp4", "b.png", "a.png"] and "transition_in" not in new["clips"][0]
    new, notes = run({"op": "remove_clip", "clip": 1})
    assert [c["src"] for c in new["clips"]] == ["b.png", "c.mp4"] and "transition_in" not in new["clips"][0] and notes == ["Removed clip 1"]
    new, _ = run({"op": "duplicate_clip", "clip": 2})
    assert [c["src"] for c in new["clips"]] == ["a.png", "b.png", "b.png", "c.mp4"] and "transition_in" not in new["clips"][2]
    new, notes = run({"op": "move_clip", "clip": 2, "to": 2})
    assert notes == [] and new == doc() | {"texts": new["texts"]}
    only = {"version": 1, "clips": [{"type": "image", "src": "a.png"}]}
    with pytest.raises(EditError, match="at least one clip"):
        apply_operations(only, [{"op": "remove_clip", "clip": 1}])


def test_operation_numbers_refer_to_the_state_after_earlier_operations():
    new, _ = run({"op": "remove_clip", "clip": 1}, {"op": "set_clip", "clip": 1, "fields": {"duration_s": 9}})
    assert new["clips"][0]["src"] == "b.png" and new["clips"][0]["duration_s"] == 9
    fails({"op": "remove_clip", "clip": 1}, {"op": "remove_clip", "clip": 1}, {"op": "set_clip", "clip": 3, "fields": {"fit": "blur"}},
          match=r"operation 3 \(set_clip\): .*no clip 3; the timeline has 1")


def test_add_text_at_start_end_or_exact_times():
    new, notes = run({"op": "add_text", "kind": "title", "text": "Summer Sale", "at": "start"})
    t = new["texts"][-1]
    assert (t["text"], t["start_s"], t["end_s"], t["position"], t["box"]) == ("Summer Sale", 0.2, 3.2, "top", True)
    assert notes == ["Added title “Summer Sale” (0.2s to 3.2s)"]
    new, _ = run({"op": "add_text", "kind": "caption", "text": "Call now", "at": "end"}, total=20)
    c = new["captions"][-1]
    assert (c["start_s"], c["end_s"], c["position"]) == (16.8, 19.8, "bottom")
    new, _ = run({"op": "add_text", "kind": "title", "text": "X", "start_s": 5, "end_s": 7, "color": "#FF0000", "size_pct": 9})
    assert new["texts"][-1]["color"] == "#FF0000" and new["texts"][-1]["start_s"] == 5
    fails({"op": "add_text", "kind": "banner", "text": "x", "at": "start"}, match="kind must be")
    fails({"op": "add_text", "kind": "title", "text": "  ", "at": "start"}, match="text is required")
    fails({"op": "add_text", "kind": "title", "text": "x", "at": "middle"}, match="'at' must be")
    fails({"op": "add_text", "kind": "title", "text": "x", "start_s": 4, "end_s": 2}, match="be a valid video")
    with pytest.raises(EditError, match="length is not known"):
        apply_operations(doc(), [{"op": "add_text", "kind": "title", "text": "x", "at": "end"}], None)


def test_set_and_remove_text():
    new, notes = run({"op": "set_text", "kind": "title", "index": 1, "fields": {"text": "Bye", "end_s": 2}})
    assert new["texts"][0]["text"] == "Bye" and new["texts"][0]["end_s"] == 2 and len(notes) == 2
    new, _ = run({"op": "remove_text", "kind": "caption", "index": "all"})
    assert new["captions"] == []
    new, notes = run({"op": "remove_text", "kind": "caption", "index": "all"}, d=new)
    assert notes == ["No captions to remove"]
    fails({"op": "set_text", "kind": "title", "index": 4, "fields": {"text": "x"}}, match="there is no title 4; the timeline has 1")
    fails({"op": "set_text", "kind": "title", "index": 1, "fields": {"font": "x"}}, match="cannot change font")
    fails({"op": "remove_text", "kind": "title", "index": "all"}, {"op": "set_text", "kind": "title", "index": 1, "fields": {"text": "x"}}, match="there is no title 1")


def test_project_music_logo():
    new, notes = run({"op": "set_project", "fields": {"aspect_ratio": "16:9", "resolution": 1080}})
    assert (new["aspect_ratio"], new["resolution"]) == ("16:9", 1080) and len(notes) == 2
    fails({"op": "set_project", "fields": {"aspect_ratio": "3:2"}}, match="be a valid video")
    fails({"op": "set_project", "fields": {"font": "x"}}, match="cannot change font")
    new, _ = run({"op": "set_music", "fields": {"volume": 0.1}})
    assert new["music"]["volume"] == 0.1
    fails({"op": "set_music", "fields": {"volume": 9}}, match="be a valid video")
    new, _ = run({"op": "remove_music"}, {"op": "remove_logo"})
    assert "music" not in new and "logo" not in new
    with pytest.raises(EditError, match="no background music"):
        apply_operations(new, [{"op": "set_music", "fields": {"volume": 0.5}}])
    with pytest.raises(EditError, match="no logo"):
        apply_operations(new, [{"op": "set_logo", "fields": {"width_pct": 20}}])
    _, notes = apply_operations(new, [{"op": "remove_music"}])
    assert notes == ["There was no music to remove"]


def test_all_or_nothing_and_limits():
    fails({"op": "remove_clip", "clip": 1}, {"op": "set_clip", "clip": 1, "fields": {"duration_s": 0.1}}, match="be a valid video")
    with pytest.raises(EditError, match="too many"):
        apply_operations(doc(), [{"op": "remove_music"}] * (MAX_OPS + 1))
    with pytest.raises(EditError, match="must be a list"):
        apply_operations(doc(), {"op": "remove_music"})
    new, notes = run()
    assert new["clips"] == doc()["clips"] and notes == []


def test_the_result_always_passes_the_real_validator():
    new, _ = run({"op": "set_clip", "clip": "all", "fields": {"duration_s": 3}}, {"op": "set_transition", "clip": "all", "type": "fade"},
                 {"op": "add_text", "kind": "title", "text": "T", "at": "start"})
    assert parse_timeline(new).estimated_duration() == pytest.approx(3 * 3 - 0.5 * 2)


def test_effective_total_uses_real_video_lengths():
    d = doc()
    assert effective_total(d) is None                                           # video of unknown length
    assert effective_total(d, lambda src: 6.0) == pytest.approx(4 + 5 + 6 - 1.0)
    d["clips"][2]["trim_start_s"] = 2
    assert effective_total(d, lambda src: 6.0) == pytest.approx(4 + 5 + 4 - 1.0)
    d["clips"][2]["duration_s"] = 1
    assert effective_total(d) == pytest.approx(4 + 5 + 1 - 1.0)
