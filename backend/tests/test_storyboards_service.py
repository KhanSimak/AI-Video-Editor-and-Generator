"""Storyboard service end to end: create, edit, regenerate, AI clips through the worker, build the
timeline and render it with the real FFmpeg engine. Plus the shared route table."""
import subprocess

import pytest

from app.assets import save_upload
from app.db import Database
from app.llm import LLMError, MockWriter
from app.media import probe
from app.providers import MockProvider
from app.render import render_timeline
from app.routes import handle
from app.storage import LocalStorage
from app.storyboards import ServiceError, StoryboardService
from app.worker import Worker


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def ff(*a):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *a], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("m")
    for i, color in enumerate(["red", "green", "blue"]):
        ff("-f", "lavfi", "-i", f"color=c={color}:s=1280x720", "-frames:v", "1", str(d / f"p{i}.png"))
    ff("-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(d / "song.wav"))
    return d


class Env:
    def __init__(self, tmp_path, media, writer=None):
        self.clock = Clock()
        self.db, self.storage = Database(), LocalStorage(str(tmp_path / "storage"))
        self.provider = MockProvider(delay_s=4, clock=self.clock, sample_dir=str(tmp_path / "samples"))
        self.worker = Worker(self.db, self.provider, self.storage, clock=self.clock, backoff_base_s=1)
        self.svc = StoryboardService(self.db, self.storage, writer or MockWriter(), self.provider, clock=self.clock)
        self.photos = [save_upload(self.db, self.storage, f"p{i}.png", (media / f"p{i}.png").read_bytes())["id"] for i in range(3)]
        self.song = save_upload(self.db, self.storage, "song.wav", (media / "song.wav").read_bytes())["id"]

    def run_worker(self, ticks=60):
        for _ in range(ticks):
            self.worker.tick()
            self.clock.advance(2)


@pytest.fixture()
def env(tmp_path, media):
    return Env(tmp_path, media)


def make(env, **kw):
    return env.svc.create({"description": "Sunny 3-bedroom villa with a pool in Goa", "preset": "real_estate",
                           "photo_asset_ids": env.photos, **kw})


# -- creating ------------------------------------------------------------------
def test_create_from_photos_gives_one_scene_per_photo(env):
    sb = make(env)
    assert len(sb["scenes"]) == 3 and sb["aspect_ratio"] == "16:9" and sb["preset_label"] == "Real estate"
    assert [s["photo"] for s in sb["scenes"]] == sb["photos"] and sb["total_s"] == 15.0
    assert sb["writer"] == {"name": "mock", "model": "mock-writer-1"}
    assert env.svc.get(sb["id"])["id"] == sb["id"] and env.svc.list()[0]["scenes"] == 3


def test_create_without_photos_plans_scenes_from_the_target_length(env):
    sb = env.svc.create({"description": "Launch of our new app", "preset": "social", "target_s": 15})
    assert len(sb["scenes"]) == 6 and all(s["photo"] is None for s in sb["scenes"]) and sb["aspect_ratio"] == "9:16"


@pytest.mark.parametrize("body,msg,status", [
    ({"description": "  "}, "description is required", 422),
    ({"description": "x" * 2001}, "too long", 422),
    ({"description": "x", "preset": "nope"}, "unknown preset", 422),
    ({"description": "x", "aspect_ratio": "3:2"}, "aspect_ratio", 422),
    ({"description": "x", "target_s": "soon"}, "target_s", 422),
    ({"description": "x", "mode": "magic"}, "mode", 422),
    ({"description": "x", "photo_asset_ids": ["deadbeef"]}, "not found in your uploads", 404),
])
def test_create_validation(env, body, msg, status):
    with pytest.raises(ServiceError, match=msg) as e:
        env.svc.create(body)
    assert e.value.status == status


def test_a_song_is_not_a_photo(env):
    with pytest.raises(ServiceError, match="song.wav is not a picture"):
        env.svc.create({"description": "x", "photo_asset_ids": [env.song]})


def test_writer_failures_become_clear_errors(tmp_path, media):
    class Broken:
        name, model = "broken", "b"

        def write_storyboard(self, brief):
            raise LLMError("quota exceeded", retryable=True)
    e = Env(tmp_path, media, Broken())
    with pytest.raises(ServiceError, match="script writer failed: quota exceeded") as err:
        make(e)
    assert err.value.status == 502
    assert e.db.list_storyboards() == []                 # nothing half-saved

    class Junk(Broken):
        def write_storyboard(self, brief):
            return {"scenes": [{"caption": ""}]}
    with pytest.raises(ServiceError, match="caption"):
        make(Env(tmp_path / "b", media, Junk()))


# -- editing ---------------------------------------------------------------------
def test_edit_reorder_remove_add_and_patch(env):
    sb = make(env)
    ids = [s["id"] for s in sb["scenes"]]
    sb = env.svc.move_scene(sb["id"], ids[2], {"to_index": 0})
    assert [s["id"] for s in sb["scenes"]] == [ids[2], ids[0], ids[1]]
    sb = env.svc.patch_scene(sb["id"], ids[0], {"caption": "Pool at sunset", "duration_s": 6, "title": "Pool"})
    s0 = sb["scenes"][1]
    assert (s0["caption"], s0["duration_s"], s0["title"]) == ("Pool at sunset", 6.0, "Pool") and sb["total_s"] == 16.0
    sb = env.svc.add_scene(sb["id"], {"after_id": ids[2]})
    assert len(sb["scenes"]) == 4 and sb["scenes"][1]["caption"] == "New scene" and sb["scenes"][1]["photo"] is None
    sb = env.svc.delete_scene(sb["id"], ids[1])
    assert [s["id"] for s in sb["scenes"]][0] == ids[2] and len(sb["scenes"]) == 3
    sb = env.svc.patch(sb["id"], {"title": "Goa villa", "aspect_ratio": "9:16"})
    assert sb["title"] == "Goa villa" and sb["aspect_ratio"] == "9:16"


def test_edit_errors(env):
    sb = make(env)
    sid = sb["scenes"][0]["id"]
    for bad, msg in [(lambda: env.svc.move_scene(sb["id"], sid, {"to_index": 9}), "to_index"),
                     (lambda: env.svc.move_scene(sb["id"], sid, {"to_index": True}), "to_index"),
                     (lambda: env.svc.patch_scene(sb["id"], sid, {"caption": ""}), "caption"),
                     (lambda: env.svc.patch_scene(sb["id"], "nope", {}), "scene not found"),
                     (lambda: env.svc.patch(sb["id"], {"aspect_ratio": "2:1"}), "aspect_ratio"),
                     (lambda: env.svc.patch("missing", {}), "storyboard not found")]:
        with pytest.raises(ServiceError, match=msg):
            bad()
    for s in sb["scenes"][1:]:
        env.svc.delete_scene(sb["id"], s["id"])
    with pytest.raises(ServiceError, match="at least one scene"):
        env.svc.delete_scene(sb["id"], sid)


def test_a_scene_can_get_a_different_photo(env):
    sb = env.svc.create({"description": "Launch", "preset": "social", "target_s": 10})
    sid = sb["scenes"][0]["id"]
    sb = env.svc.patch_scene(sb["id"], sid, {"photo_asset_id": env.photos[2]})
    assert sb["scenes"][0]["photo"] == env.db.get_asset(env.photos[2])["storage_key"]
    sb = env.svc.patch_scene(sb["id"], sid, {"photo_asset_id": None})
    assert sb["scenes"][0]["photo"] is None


def test_regenerate_keeps_identity_photo_and_length(env):
    sb = make(env)
    s = sb["scenes"][1]
    new = env.svc.regenerate_scene(sb["id"], s["id"], {"instruction": "focus on the garden"})["scenes"][1]
    assert new["id"] == s["id"] and new["photo"] == s["photo"] and new["duration_s"] == s["duration_s"]
    assert new["caption"] != s["caption"] and "focus on the garden" in new["visual_prompt"]
    other = env.svc.get(sb["id"])["scenes"]
    assert other[0] == sb["scenes"][0] | {"clip": None} and other[2] == sb["scenes"][2] | {"clip": None}


# -- standard mode: build + render -------------------------------------------------
def test_standard_timeline_renders_with_the_real_engine(env, tmp_path):
    sb = make(env)
    doc = env.svc.build_timeline(sb["id"])["timeline"]
    assert doc["aspect_ratio"] == "16:9" and len(doc["clips"]) == 3
    out = tmp_path / "out.mp4"
    res = render_timeline(__import__("app.timeline", fromlist=["x"]).parse_timeline({**doc, "resolution": 480, "fps": 24}),
                          env.storage.path_of, out)
    assert probe(out).duration == pytest.approx(5 * 3 - 0.8 * 2, abs=0.2) and res.width == 854


def test_standard_mode_needs_photos(env):
    sb = env.svc.create({"description": "Launch", "preset": "social", "target_s": 10})
    with pytest.raises(ServiceError, match="no photo; upload one or switch to AI mode"):
        env.svc.build_timeline(sb["id"])


# -- AI mode -------------------------------------------------------------------------
def test_ai_clips_flow_through_the_worker_into_a_renderable_timeline(env, tmp_path):
    sb = env.svc.create({"description": "Launch of our app", "preset": "social", "target_s": 8, "mode": "ai"})
    assert sb["ai"]["estimate_usd"] >= 0 and sb["ai"]["error"] is None and sb["ai"]["provider"] == "mock"
    with pytest.raises(ServiceError, match="AI clip not ready"):
        env.svc.build_timeline(sb["id"])
    queued = env.svc.generate_clips(sb["id"])
    n = len(sb["scenes"])
    assert queued["queued"] == n and all(s["clip"]["state"] == "queued" for s in queued["scenes"])
    job = env.db.get_job(queued["scenes"][0]["job_id"])
    assert job["mode"] == "text" and job["settings"]["aspect_ratio"] == "9:16"
    assert job["settings"]["duration_s"] == 3                       # 2.5 s scene -> the provider's 3 s minimum
    assert env.svc.generate_clips(sb["id"])["queued"] == 0          # clicking twice must not pay twice
    assert len(env.db.list_jobs()) == n
    env.run_worker()
    done = env.svc.get(sb["id"])
    assert all(s["clip"]["state"] == "done" and s["clip"]["seconds"] for s in done["scenes"])
    doc = env.svc.build_timeline(sb["id"])["timeline"]
    assert all(c["type"] == "video" and c["src"].startswith("clips/") for c in doc["clips"])
    out = tmp_path / "ai.mp4"
    from app.timeline import parse_timeline
    render_timeline(parse_timeline({**doc, "resolution": 480, "fps": 24}), env.storage.path_of, out)
    assert probe(out).duration > 5


def test_photo_scenes_use_image_to_video(env):
    sb = make(env, mode="ai")
    out = env.svc.generate_clips(sb["id"])
    jobs = [env.db.get_job(s["job_id"]) for s in out["scenes"]]
    assert {j["mode"] for j in jobs} == {"image"}
    assert all(j["settings"]["image_path"].endswith(".png") for j in jobs)


def test_unsupported_aspect_ratio_is_refused_before_anything_is_queued(env):
    sb = env.svc.create({"description": "Shoes", "preset": "ecommerce", "mode": "ai"})      # 4:5
    assert "aspect" in sb["ai"]["error"].lower()
    with pytest.raises(ServiceError, match="aspect"):
        env.svc.generate_clips(sb["id"])
    assert env.db.list_jobs() == []


def test_failed_clip_is_visible_and_can_be_retried_without_repaying_the_rest(env):
    sb = env.svc.create({"description": "Launch", "preset": "social", "target_s": 8, "mode": "ai"})
    bad = sb["scenes"][1]["id"]
    env.svc.patch_scene(sb["id"], bad, {"visual_prompt": "[fail] impossible shot"})
    env.svc.generate_clips(sb["id"])
    env.run_worker(120)
    view = env.svc.get(sb["id"])
    states = [s["clip"]["state"] for s in view["scenes"]]
    assert states.count("failed") == 1 and states[1] == "failed" and "simulated" in view["scenes"][1]["clip"]["error"]
    with pytest.raises(ServiceError, match="AI clip not ready"):
        env.svc.build_timeline(sb["id"])
    env.svc.patch_scene(sb["id"], bad, {"visual_prompt": "a calmer shot"})        # fix the prompt
    before = len(env.db.list_jobs())
    assert env.svc.generate_clips(sb["id"])["queued"] == 1 and len(env.db.list_jobs()) == before + 1
    env.run_worker()
    assert len(env.svc.build_timeline(sb["id"])["timeline"]["clips"]) == len(view["scenes"])


def test_editing_a_scene_discards_its_old_clip(env):
    sb = env.svc.create({"description": "Launch", "preset": "social", "target_s": 8, "mode": "ai"})
    env.svc.generate_clips(sb["id"])
    sid = sb["scenes"][0]["id"]
    after = env.svc.patch_scene(sb["id"], sid, {"visual_prompt": "something else"})
    assert after["scenes"][0]["clip"] is None and after["scenes"][1]["clip"]["state"] == "queued"
    sid1 = sb["scenes"][1]["id"]
    job_before = env.svc.get(sb["id"])["scenes"][1]["job_id"]
    after = env.svc.patch_scene(sb["id"], sid1, {"caption": "only the words changed"})   # words only: the clip is still good
    assert after["scenes"][1]["job_id"] == job_before and after["scenes"][1]["clip"]["state"] == "queued"


# -- the shared route table --------------------------------------------------------------
def test_routes_full_flow_and_error_mapping(env):
    assert handle(env.svc, "GET", "/presets", None)[1][0]["key"] == "real_estate"
    status, sb = handle(env.svc, "POST", "/storyboards", {"description": "Tea shop opening", "preset": "marketing"})
    assert status == 201
    sid = sb["scenes"][0]["id"]
    base = f"/storyboards/{sb['id']}"
    assert handle(env.svc, "GET", base, None)[0] == 200
    assert handle(env.svc, "PATCH", f"{base}/scenes/{sid}", {"caption": "Hi"})[1]["scenes"][0]["caption"] == "Hi"
    assert handle(env.svc, "POST", f"{base}/scenes/{sid}/move", {"to_index": 1})[0] == 200
    assert handle(env.svc, "POST", f"{base}/scenes/{sid}/regenerate", {})[0] == 200
    assert handle(env.svc, "POST", f"{base}/scenes", {})[0] == 201
    assert handle(env.svc, "DELETE", f"{base}/scenes/{sid}", None)[0] == 200
    assert handle(env.svc, "POST", f"{base}/timeline", {})[0] == 422             # no photos in standard mode
    assert handle(env.svc, "POST", f"{base}/clips", {})[0] in (202, 422)
    assert handle(env.svc, "GET", "/storyboards/missing", None) == (404, {"detail": "storyboard not found"})
    assert handle(env.svc, "POST", "/storyboards", {"description": ""})[0] == 422
    assert handle(env.svc, "GET", "/assets", None) is None and handle(env.svc, "PUT", "/storyboards", {}) is None
    assert handle(env.svc, "POST", "/storyboards", "not a dict")[0] == 422
