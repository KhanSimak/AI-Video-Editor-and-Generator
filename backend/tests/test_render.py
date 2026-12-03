"""Render engine tests. They render real (small, 480p) videos and inspect the result:
pixels in extracted frames, audio levels and durations - not just 'did ffmpeg exit 0'."""
import re
import subprocess

import pytest
from PIL import Image

from app.db import Database
from app.media import probe
from app.providers import MockProvider
from app.render import RenderError, build_ass, output_size, render_timeline
from app.storage import LocalStorage
from app.timeline import parse_timeline
from app.worker import Worker


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    root = tmp_path_factory.mktemp("storage")
    up = root / "uploads"
    up.mkdir()
    ff("-f", "lavfi", "-i", "color=c=red:s=1600x900", "-frames:v", "1", str(up / "land.png"))
    ff("-f", "lavfi", "-i", "color=c=blue:s=900x1600", "-frames:v", "1", str(up / "port.png"))
    ff("-f", "lavfi", "-i", "color=c=yellow:s=200x100", "-frames:v", "1", str(up / "logo.png"))
    # left half red, right half blue
    ff("-f", "lavfi", "-i", "color=c=red:s=800x900", "-f", "lavfi", "-i", "color=c=blue:s=800x900",
       "-filter_complex", "hstack", "-frames:v", "1", str(up / "split.png"))
    # detailed picture so zoom/pan produce visibly different frames
    ff("-f", "lavfi", "-i", "testsrc2=s=1600x900", "-frames:v", "1", str(up / "detail.png"))
    ff("-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=4",
       "-f", "lavfi", "-i", "sine=frequency=300:duration=4",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(up / "talk.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=4", "-c:v", "libx264",
       "-pix_fmt", "yuv420p", str(up / "mute.mp4"))
    ff("-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(up / "music.wav"))
    return LocalStorage(str(root))


def render(store, tmp_path, doc, name="out.mp4", **kw):
    doc = {"resolution": 480, "fps": 24, **doc}
    out = tmp_path / name
    result = render_timeline(parse_timeline(doc), store.path_of, out, **kw)
    return out, result


def frame(video, t, tmp_path, name="f"):
    png = tmp_path / f"{name}-{t}.png"
    ff("-ss", str(t), "-i", str(video), "-frames:v", "1", str(png))
    return Image.open(png).convert("RGB")


def mean_volume_db(video):
    out = subprocess.run(["ffmpeg", "-nostdin", "-i", str(video), "-af", "volumedetect", "-vn",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.search(r"mean_volume: (-?[\d.]+) dB", out)
    return float(m.group(1)) if m else -99.0


def img(src="uploads/land.png", **kw):
    return {"type": "image", "src": src, "duration_s": 2, **kw}


def is_red(px):
    return px[0] > 200 and px[1] < 60 and px[2] < 60


def is_dark(px):
    return max(px) < 40


# -- sizes and basics ----------------------------------------------------------
@pytest.mark.parametrize("aspect,res,size", [("9:16", 720, (720, 1280)), ("16:9", 720, (1280, 720)),
                                             ("1:1", 480, (480, 480)), ("4:5", 1080, (1080, 1350))])
def test_output_sizes(aspect, res, size):
    assert output_size(aspect, res) == size


def test_basic_render_has_right_size_length_codec_and_audio_track(store, tmp_path):
    out, res = render(store, tmp_path, {"aspect_ratio": "9:16", "clips": [
        img(duration_s=3), img("uploads/port.png", duration_s=3,
                               transition_in={"type": "fade", "duration_s": 0.5})]})
    info = probe(out)
    assert (info.width, info.height) == (480, 854) and info.has_audio
    assert info.duration == pytest.approx(5.5, abs=0.15)      # 3 + 3 - 0.5 overlap
    assert res.duration_s == pytest.approx(5.5, abs=0.15)
    codecs = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                             "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.split()
    assert set(codecs) == {"h264", "aac"}


def test_hard_cuts_add_up_exactly(store, tmp_path):
    out, _ = render(store, tmp_path, {"clips": [img(duration_s=2), img("uploads/port.png", duration_s=3)]})
    assert probe(out).duration == pytest.approx(5.0, abs=0.15)


def test_every_transition_type_renders(store, tmp_path):
    for name in ("fade", "dissolve", "wipeleft", "wiperight", "slideleft", "slideright", "circleopen"):
        out, _ = render(store, tmp_path, {"clips": [
            img(), img("uploads/port.png", transition_in={"type": name, "duration_s": 0.4})]})
        assert probe(out).duration == pytest.approx(3.6, abs=0.15), name


# -- fit modes, crop, aspect ratio -----------------------------------------------
def test_cover_fills_the_frame_with_no_bars(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "9:16", "clips": [img(fit="cover")]})
    f = frame(out, 1, tmp_path)
    assert all(is_red(f.getpixel(p)) for p in [(5, 5), (f.width - 5, 5), (5, f.height - 5), (240, 427)])


def test_contain_adds_black_bars(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "9:16", "clips": [img(fit="contain")]})
    f = frame(out, 1, tmp_path)
    assert is_dark(f.getpixel((240, 20))) and is_red(f.getpixel((240, 427)))


def test_blur_fills_the_bars_with_a_blurred_copy(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "9:16", "clips": [img(fit="blur")]})
    f = frame(out, 1, tmp_path)
    top = f.getpixel((240, 20))
    assert top[0] > 150 and top[1] < 80          # reddish, not black bars
    assert is_red(f.getpixel((240, 427)))


def test_crop_selects_part_of_the_picture(store, tmp_path):
    left = {"x": 0, "y": 0, "w": 0.5, "h": 1}
    right = {"x": 0.5, "y": 0, "w": 0.5, "h": 1}
    out, _ = render(store, tmp_path, {"aspect_ratio": "1:1", "clips": [
        img("uploads/split.png", crop=left), img("uploads/split.png", crop=right)]})
    a, b = frame(out, 1, tmp_path, "a"), frame(out, 3, tmp_path, "b")
    assert is_red(a.getpixel((240, 240))) and b.getpixel((240, 240))[2] > 200


def test_aspect_ratio_change_for_a_video(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "9:16", "clips": [
        {"type": "video", "src": "uploads/talk.mp4", "fit": "blur"}]})
    info = probe(out)
    assert (info.width, info.height) == (480, 854) and info.duration == pytest.approx(4, abs=0.15)


# -- motion --------------------------------------------------------------------
def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a.tobytes(), b.tobytes())) / (3 * a.width * a.height)


@pytest.mark.parametrize("motion", ["zoom_in", "zoom_out", "pan_left", "pan_right"])
def test_motion_changes_the_picture_over_time(store, tmp_path, motion):
    out, _ = render(store, tmp_path, {"aspect_ratio": "16:9", "clips": [
        img("uploads/detail.png", duration_s=4, motion=motion)]})
    assert diff(frame(out, 0.1, tmp_path, "s"), frame(out, 3.8, tmp_path, "e")) > 5


def test_no_motion_means_a_still_picture(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "16:9", "clips": [
        img("uploads/detail.png", duration_s=4, motion="none")]})
    assert diff(frame(out, 0.1, tmp_path, "s"), frame(out, 3.8, tmp_path, "e")) < 1.5


# -- text, captions, logo --------------------------------------------------------
def test_text_appears_only_during_its_time_window(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "16:9", "clips": [img(duration_s=4)],
                                      "texts": [{"text": "SALE", "start_s": 1, "end_s": 3}]})

    def whiteish(f):
        return sum(1 for px in zip(*[iter(f.tobytes())] * 3) if min(px) > 200)

    assert whiteish(frame(out, 0.3, tmp_path, "a")) == 0
    assert whiteish(frame(out, 2.0, tmp_path, "b")) > 150
    assert whiteish(frame(out, 3.7, tmp_path, "c")) == 0


def test_captions_sit_at_the_bottom_and_text_boxes_are_darker(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "16:9", "clips": [img(duration_s=4)],
                                      "captions": [{"text": "Caption here", "start_s": 0.5, "end_s": 3.5}]})
    f = frame(out, 2, tmp_path)
    top_white = sum(1 for y in range(0, f.height // 2) for x in range(f.width) if min(f.getpixel((x, y))) > 200)
    bottom_white = sum(1 for y in range(f.height // 2, f.height) for x in range(f.width) if min(f.getpixel((x, y))) > 200)
    assert top_white == 0 and bottom_white > 100


def test_special_characters_in_text_do_not_break_rendering(store, tmp_path):
    out, _ = render(store, tmp_path, {"clips": [img()], "texts": [
        {"text": "50% off {now}: it's \"great\", really\\!\nSecond line", "start_s": 0, "end_s": 2}]})
    assert probe(out).duration == pytest.approx(2, abs=0.15)


def test_logo_is_placed_in_the_chosen_corner(store, tmp_path):
    out, _ = render(store, tmp_path, {"aspect_ratio": "16:9", "clips": [img(duration_s=2)],
                                      "logo": {"src": "uploads/logo.png", "position": "bottom_left",
                                               "width_pct": 20}})
    f = frame(out, 1, tmp_path)
    px = f.getpixel((70, f.height - 40))
    assert px[0] > 200 and px[1] > 200 and px[2] < 60          # yellow logo
    assert is_red(f.getpixel((f.width - 40, 40)))               # other corners untouched


# -- audio -----------------------------------------------------------------------
def test_images_alone_are_silent(store, tmp_path):
    out, _ = render(store, tmp_path, {"clips": [img()]})
    assert mean_volume_db(out) < -80


def test_music_is_mixed_in_looped_and_faded_out(store, tmp_path):
    out, _ = render(store, tmp_path, {"clips": [img(duration_s=6)],      # music file is only 3 s long
                                      "music": {"src": "uploads/music.wav", "volume": 0.5, "fade_out_s": 1}})
    assert probe(out).duration == pytest.approx(6, abs=0.15)
    assert mean_volume_db(out) > -35

    def tail_db(start):
        o = subprocess.run(["ffmpeg", "-nostdin", "-ss", str(start), "-i", str(out), "-af", "volumedetect",
                            "-vn", "-f", "null", "-"], capture_output=True, text=True).stderr
        return float(re.search(r"mean_volume: (-?[\d.]+)", o).group(1))

    assert tail_db(5.4) < tail_db(1.0) - 6                           # fade-out is audible


def test_video_audio_is_kept_or_muted_on_request(store, tmp_path):
    kept, _ = render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4", "duration_s": 2}]}, name="kept.mp4")
    muted, _ = render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4",
                                                   "duration_s": 2, "keep_audio": False}]}, name="muted.mp4")
    assert mean_volume_db(kept) > -35 and mean_volume_db(muted) < -80


def test_video_without_an_audio_track_still_renders(store, tmp_path):
    out, _ = render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/mute.mp4", "duration_s": 2},
                                                img(transition_in="fade")]})
    assert probe(out).has_audio and probe(out).duration == pytest.approx(3.5, abs=0.15)


def test_video_trim(store, tmp_path):
    out, _ = render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4",
                                                 "trim_start_s": 1.5, "duration_s": 1.5}]})
    assert probe(out).duration == pytest.approx(1.5, abs=0.15)
    out, _ = render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4", "trim_start_s": 3}]})
    assert probe(out).duration == pytest.approx(1.0, abs=0.2)     # rest of the 4 s file


# -- errors and limits -------------------------------------------------------------
def test_missing_source_is_a_clear_non_retryable_error(store, tmp_path):
    with pytest.raises(RenderError, match="not found in storage") as e:
        render(store, tmp_path, {"clips": [img("uploads/nope.png")]})
    assert e.value.retryable is False


def test_unreadable_file_is_reported(store, tmp_path):
    (store.root / "uploads" / "broken.png").write_bytes(b"this is not an image")
    with pytest.raises(RenderError, match="cannot read media"):
        render(store, tmp_path, {"clips": [img("uploads/broken.png")]})


def test_video_clip_longer_than_the_file_is_rejected(store, tmp_path):
    with pytest.raises(RenderError, match="only"):
        render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4", "duration_s": 9}]})
    with pytest.raises(RenderError, match="past the end"):
        render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4", "trim_start_s": 10}]})


def test_length_limit_is_enforced_with_real_video_lengths(store, tmp_path):
    with pytest.raises(RenderError, match="limit is 5s"):
        render(store, tmp_path, {"clips": [{"type": "video", "src": "uploads/talk.mp4"},
                                           {"type": "video", "src": "uploads/mute.mp4"}]}, max_total_s=5)


def test_transition_too_long_for_a_real_video_is_rejected(store, tmp_path):
    with pytest.raises(RenderError, match="transitions take"):
        render(store, tmp_path, {"clips": [img(duration_s=3), {"type": "video", "src": "uploads/talk.mp4",
               "trim_start_s": 3.4, "transition_in": {"type": "fade", "duration_s": 0.6}}]})


def test_temp_files_are_cleaned_up(store, tmp_path, monkeypatch):
    import tempfile
    made = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(tempfile, "mkdtemp", lambda **kw: made.append(real(**kw)) or made[-1])
    render(store, tmp_path, {"clips": [img()]})
    with pytest.raises(RenderError):
        render(store, tmp_path, {"clips": [img("uploads/nope.png")]})
    import os
    assert made and not any(os.path.exists(p) for p in made)


def test_ass_file_clamps_to_video_length_and_escapes_text():
    tl = parse_timeline({"clips": [{"type": "image", "src": "a.jpg"}], "texts": [
        {"text": "a {b}\\c\nd", "start_s": 1, "end_s": 99}, {"text": "late", "start_s": 50, "end_s": 60}]})
    ass = build_ass(tl, 480, 854, 4.0)
    assert "0:00:04.00" in ass and "late" not in ass
    assert "a (b)/c\\Nd" in ass


# -- through the worker (the real product path) --------------------------------------
class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def new_worker(store):
    clock, db = Clock(), Database()
    return clock, db, Worker(db, MockProvider(), store, clock=clock)


def test_render_job_through_the_worker(store):
    clock, db, worker = new_worker(store)
    doc = {"resolution": 480, "fps": 24, "clips": [img(duration_s=2), img("uploads/port.png", duration_s=2)],
           "texts": [{"text": "Hi", "start_s": 0, "end_s": 1}]}
    job_id = db.create_job(provider="ffmpeg", model="render-1", mode="render", prompt="",
                           settings={"timeline": doc}, now=clock())
    assert worker.tick() == 1
    job = db.get_job(job_id)
    assert job["status"] == "done" and job["attempts"] == 0
    asset = db.get_asset(job["asset_id"])
    assert asset["kind"] == "final" and asset["storage_key"] == f"renders/{job_id}.mp4"
    assert probe(store.path_of(asset["storage_key"])).duration == pytest.approx(4, abs=0.15)
    usage = db.usage_for_job(job_id)[0]
    assert usage["provider"] == "ffmpeg" and usage["est_cost_usd"] == 0.0
    assert usage["seconds"] == pytest.approx(4, abs=0.15)


def test_invalid_timeline_job_fails_at_once_without_retries(store):
    clock, db, worker = new_worker(store)
    job_id = db.create_job(provider="ffmpeg", model="render-1", mode="render", prompt="",
                           settings={"timeline": {"clips": []}}, now=clock())
    worker.tick()
    job = db.get_job(job_id)
    assert job["status"] == "failed" and job["attempts"] == 1 and "invalid timeline" in job["error"]


def test_missing_file_job_fails_at_once_with_the_reason(store):
    clock, db, worker = new_worker(store)
    job_id = db.create_job(provider="ffmpeg", model="render-1", mode="render", prompt="",
                           settings={"timeline": {"clips": [img("uploads/nope.png")]}}, now=clock())
    worker.tick()
    job = db.get_job(job_id)
    assert job["status"] == "failed" and job["attempts"] == 1 and "nope.png" in job["error"]


def test_a_render_job_found_running_after_a_crash_is_rendered_again(store):
    clock, db, worker = new_worker(store)
    job_id = db.create_job(provider="ffmpeg", model="render-1", mode="render", prompt="",
                           settings={"timeline": {"resolution": 480, "clips": [img()]}}, now=clock())
    db.update_job(job_id, clock(), status="running")           # as if the worker died mid-render
    worker.tick()
    assert db.get_job(job_id)["status"] == "done"
