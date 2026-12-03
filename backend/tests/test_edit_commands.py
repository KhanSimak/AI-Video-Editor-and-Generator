"""Natural-language edit commands, end to end through the service (rule-based planner and the LLM path)."""
import json

import pytest

from app.db import Database
from app.edits import EditService
from app.llm import LLMError, LLMWriter, MockWriter
from app.routes import handle
from app.storyboards import ServiceError
from app.timeline import parse_timeline


def doc():
    return {"version": 1, "aspect_ratio": "16:9", "resolution": 720, "fps": 30,
            "clips": [{"type": "image", "src": "uploads/a.png", "duration_s": 4, "motion": "zoom_in", "fit": "cover"},
                      {"type": "image", "src": "uploads/b.png", "duration_s": 5, "motion": "none", "fit": "cover",
                       "transition_in": {"type": "fade", "duration_s": 0.5}},
                      {"type": "video", "src": "uploads/c.mp4", "duration_s": 6, "fit": "cover",
                       "transition_in": {"type": "fade", "duration_s": 0.5}},
                      {"type": "image", "src": "uploads/d.png", "duration_s": 4, "motion": "pan_left", "fit": "cover"}],
            "texts": [{"text": "Hello", "start_s": 0.2, "end_s": 3, "position": "top"}], "captions": [],
            "music": {"src": "uploads/m.wav", "volume": 0.4, "fade_out_s": 1.5}, "logo": {"src": "uploads/l.png", "position": "top_right", "width_pct": 15}}


@pytest.fixture()
def svc():
    db = Database()
    for name, kind, dur in [("a.png", "image", None), ("b.png", "image", None), ("c.mp4", "video", 8.0), ("d.png", "image", None)]:
        db.add_asset(kind="upload", storage_key=f"uploads/{name}", duration_s=dur, size_bytes=1, now=1.0,
                     meta={"name": name, "media": kind, "width": 100, "height": 100})
    return EditService(db, MockWriter())


def ask(svc, command, d=None):
    return svc.propose({"command": command, "timeline": d or doc()})


def only(out):
    assert out["changed"], out
    return out["timeline"]


def lens(t):
    return [c["duration_s"] for c in t["clips"]]


# -- lengths ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("command,expected", [
    ("make the intro shorter", [3.0, 5, 6, 4]),
    ("Make clip 2 shorter by 1 second", [4, 4, 6, 4]),
    ("make the last clip longer", [4, 5, 6, 5.5]),
    ("make clip 1 longer by 2 seconds", [6, 5, 6, 4]),
    ("set clip 2 to 8 seconds", [4, 8, 6, 4]),
    ("make the second clip 2.5 seconds", [4, 2.5, 6, 4]),
    ("make every clip 3 seconds", [3, 3, 3, 3]),
    ("make the video 20% shorter", [3.0, 4.0, 5.0, 3.0]),
    ("trim the ending", [4, 5, 6, 3.0]),
    ("make the video longer", [5.5, 7.0, 8.0, 5.5]),          # the 8 s video cannot play longer than its file
])
def test_length_commands(svc, command, expected):
    assert lens(only(ask(svc, command))) == expected


def test_the_video_cannot_be_made_longer_than_its_file(svc):
    out = ask(svc, "set clip 3 to 20 seconds")
    assert out["timeline"]["clips"][2]["duration_s"] == 8


# -- structure ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("command,order", [
    ("remove clip 3", ["a", "b", "d"]), ("delete the last clip", ["a", "b", "c"]), ("drop the intro", ["b", "c", "d"]),
    ("swap clips 1 and 2", ["b", "a", "c", "d"]), ("move clip 4 to the start", ["d", "a", "b", "c"]),
    ("move the first clip to the end", ["b", "c", "d", "a"]), ("move clip 1 to position 3", ["b", "c", "a", "d"]),
    ("duplicate the second clip", ["a", "b", "b", "c", "d"]),
])
def test_order_commands(svc, command, order):
    t = only(ask(svc, command))
    assert [c["src"].split("/")[1][0] for c in t["clips"]] == order
    assert "transition_in" not in t["clips"][0]
    parse_timeline(t)


# -- style ----------------------------------------------------------------------------------------------
def test_transitions(svc):
    t = only(ask(svc, "use dissolve transitions"))
    assert [c.get("transition_in", {}).get("type") for c in t["clips"]] == [None, "dissolve", "dissolve", "dissolve"]
    t = only(ask(svc, "no transitions"))
    assert all("transition_in" not in c for c in t["clips"])
    t = only(ask(svc, "use a wipe transition of 1 second on clip 3"))
    assert t["clips"][2]["transition_in"] == {"type": "wipeleft", "duration_s": 1.0} and t["clips"][1]["transition_in"]["type"] == "fade"
    assert only(ask(svc, "add a slide transition"))["clips"][3]["transition_in"]["type"] == "slideleft"


def test_motion_and_fit_apply_to_photos_and_skip_the_video(svc):
    t = only(ask(svc, "add zoom to all photos"))
    assert [c.get("motion") for c in t["clips"]] == ["zoom_in", "zoom_in", None, "zoom_in"]
    t = only(ask(svc, "no motion"))
    assert [c.get("motion") for c in t["clips"]] == ["none", "none", None, "none"]
    assert only(ask(svc, "pan right on clip 2"))["clips"][1]["motion"] == "pan_right"
    assert [c["fit"] for c in only(ask(svc, "show the whole picture, no cropping"))["clips"]] == ["contain"] * 4
    assert only(ask(svc, "blur the background on clip 1"))["clips"][0]["fit"] == "blur"
    with pytest.raises(ServiceError, match="motion applies to photos only, and clip 3 is a video"):
        ask(svc, "add zoom to clip 3")


@pytest.mark.parametrize("command,fields", [
    ("make it vertical", {"aspect_ratio": "9:16"}), ("change to square", {"aspect_ratio": "1:1"}),
    ("make it landscape", {"aspect_ratio": "16:9", "x": 1}), ("make it square and 1080p", {"aspect_ratio": "1:1", "resolution": 1080}),
    ("export at 60 fps", {"fps": 60}), ("format for TikTok", {"aspect_ratio": "9:16"}),
])
def test_format_commands(svc, command, fields):
    d = doc()
    d["aspect_ratio"] = "9:16" if fields.get("aspect_ratio") == "16:9" else d["aspect_ratio"]
    out = ask(svc, command, d)
    t = out["timeline"]
    for k, v in fields.items():
        if k != "x":
            assert t[k] == v


# -- text, music, logo ------------------------------------------------------------------------------------
def test_add_titles_and_captions(svc):
    t = only(ask(svc, 'Add a title "Summer Sale" at the start'))
    assert t["texts"][-1]["text"] == "Summer Sale" and t["texts"][-1]["start_s"] == 0.2
    t = only(ask(svc, "add a caption 'Call us now' at the end"))
    assert t["captions"][-1]["text"] == "Call us now" and t["captions"][-1]["end_s"] > 15
    assert only(ask(svc, "add title Grand Opening"))["texts"][-1]["text"] == "Grand Opening"
    assert only(ask(svc, "add a title saying Big News at the bottom"))["texts"][-1]["position"] == "bottom"
    t = only(ask(svc, 'add a title "Buy now. Save more and win"'))
    assert t["texts"][-1]["text"] == "Buy now. Save more and win" and len(t["texts"]) == 2


def test_a_title_without_text_asks_what_it_should_say(svc):
    out = ask(svc, "add a title")
    assert out["changed"] is False and "What should the title say" in out["reply"]


def test_remove_text_music_logo_and_music_volume(svc):
    assert only(ask(svc, "remove the title"))["texts"] == []
    assert "music" not in only(ask(svc, "remove the music")) and "logo" not in only(ask(svc, "get rid of the logo"))
    assert only(ask(svc, "lower the music"))["music"]["volume"] == 0.2
    assert only(ask(svc, "make the music louder"))["music"]["volume"] == 0.6
    assert only(ask(svc, "mute the music"))["music"]["volume"] == 0


# -- several things at once, and failure modes ------------------------------------------------------------------
def test_several_commands_in_one_sentence(svc):
    t = only(ask(svc, 'make the intro shorter and add a title "Hi"; use fade transitions then remove the logo'))
    assert t["clips"][0]["duration_s"] == 3.0 and t["texts"][-1]["text"] == "Hi" and "logo" not in t
    assert [op["op"] for op in ask(svc, "swap clips 1 and 2 and make clip 3 shorter")["operations"]] == ["swap_clips", "set_clip"]


def test_what_cannot_be_understood_is_said_plainly(svc):
    out = ask(svc, "make it more cinematic")
    assert out["changed"] is False and out["operations"] == [] and "I didn't understand" in out["reply"] and "clip lengths" in out["reply"]
    out = ask(svc, 'add a title "X" and make it cinematic')
    assert out["changed"] and out["reply"].startswith("I made some of the changes") and "cinematic" in out["reply"]


@pytest.mark.parametrize("command,msg", [("remove clip 9", "no clip 9"), ("set clip 7 to 3 seconds", "no clip 7"),
                                         ("make the music louder", None)])
def test_impossible_requests_become_clear_errors(svc, command, msg):
    d = doc()
    if msg is None:
        d.pop("music")
        msg = "no background music"
    with pytest.raises(ServiceError, match=msg):
        ask(svc, command, d)


def test_input_validation(svc):
    for bad, msg in [("", "type what you want"), ("   ", "type what you want"), ("x" * 501, "too long")]:
        with pytest.raises(ServiceError, match=msg):
            ask(svc, bad)
    with pytest.raises(ServiceError, match="fix the timeline first"):
        svc.propose({"command": "make it vertical", "timeline": {"clips": []}})
    with pytest.raises(ServiceError, match="fix the timeline first"):
        svc.propose({"command": "make it vertical", "timeline": "nope"})


def test_the_service_never_returns_an_invalid_timeline(svc):
    for command in ["make every clip 60 seconds", "make the music louder", "use circle transitions of 3 seconds", "make it vertical",
                    "make every clip 0.5 seconds"]:
        try:
            out = ask(svc, command)
        except ServiceError:
            continue
        parse_timeline(out["timeline"])


def test_changes_are_described_in_plain_words(svc):
    out = ask(svc, "make the intro shorter")
    assert out["changes"] == ["Clip 1: duration 4 → 3s"] and out["operations"][0]["op"] == "set_clip"


# -- the LLM path --------------------------------------------------------------------------------------------------
class Scripted:
    name, model = "fake", "fake-1"

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def complete_json(self, system, user):
        self.calls.append((system, user))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def llm_svc(*answers):
    client = Scripted(*answers)
    db = Database()
    db.add_asset(kind="upload", storage_key="uploads/a.png", duration_s=None, size_bytes=1, now=1.0, meta={"name": "kitchen.png", "media": "image"})
    return EditService(db, LLMWriter(client)), client


GOOD = {"reply": "Shortened the intro.", "operations": [{"op": "set_clip", "clip": 1, "fields": {"duration_s": 2}}]}


def test_llm_prompt_contains_the_vocabulary_the_timeline_and_the_command():
    svc, client = llm_svc(GOOD)
    out = ask(svc, "tighten up the beginning")
    system, user = client.calls[0]
    assert '"op":"set_clip"' in system and "swap_clips" in system and "smallest change" in system
    assert 'kitchen.png' in user and "motion zoom_in" in user and "transition fade 0.5s" in user and "tighten up the beginning" in user
    assert out["reply"] == "Shortened the intro." and out["timeline"]["clips"][0]["duration_s"] == 2


def test_llm_plan_that_fails_validation_is_sent_back_once_with_the_reason():
    svc, client = llm_svc({"reply": "ok", "operations": [{"op": "remove_clip", "clip": 12}]}, GOOD)
    out = ask(svc, "shorter intro")
    assert out["timeline"]["clips"][0]["duration_s"] == 2 and len(client.calls) == 2
    assert "rejected" in client.calls[1][1] and "no clip 12" in client.calls[1][1]


def test_llm_that_keeps_failing_gives_a_clear_error():
    bad = {"reply": "x", "operations": [{"op": "remove_clip", "clip": 12}]}
    svc, client = llm_svc(bad, bad)
    with pytest.raises(ServiceError, match="could not apply that: operation 1 .*no clip 12"):
        ask(svc, "x")
    assert len(client.calls) == 2


def test_llm_garbage_and_outages():
    svc, _ = llm_svc({"operations": "none"}, {"reply": "still wrong"})
    with pytest.raises(ServiceError, match="AI assistant failed"):
        ask(svc, "x")
    svc, _ = llm_svc(LLMError("quota", retryable=True), LLMError("quota", retryable=True))
    with pytest.raises(ServiceError, match="quota") as e:
        ask(svc, "x")
    assert e.value.status == 502
    svc, _ = llm_svc({"reply": "I cannot add video effects.", "operations": []})
    out = ask(svc, "add a glitch effect")
    assert out["changed"] is False and out["reply"] == "I cannot add video effects."


# -- the route ------------------------------------------------------------------------------------------------------
def test_edits_route(svc):
    status, out = handle(None, "POST", "/edits", {"command": "make it vertical", "timeline": doc()}, edits=svc)
    assert status == 200 and out["timeline"]["aspect_ratio"] == "9:16"
    assert handle(None, "POST", "/edits", {"command": "", "timeline": doc()}, edits=svc)[0] == 422
    assert handle(None, "POST", "/edits", {"command": "x", "timeline": doc()}) is None       # not wired: not our route
    json.dumps(out)                                                                          # the answer is plain JSON
