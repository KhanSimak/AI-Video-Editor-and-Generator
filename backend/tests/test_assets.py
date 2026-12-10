import subprocess

import pytest

from app.assets import UploadError, save_upload
from app.db import Database
from app.storage import LocalStorage


def ff(*a):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *a], check=True)


@pytest.fixture
def env(tmp_path):
    return Database(), LocalStorage(str(tmp_path / "s")), tmp_path


def make(tmp_path, name, *args):
    p = tmp_path / name
    ff(*args, str(p))
    return p.read_bytes()


def test_image_video_audio_are_classified(env):
    db, st, tmp = env
    png = make(tmp, "a.png", "-f", "lavfi", "-i", "color=c=red:s=320x200", "-frames:v", "1")
    mp4 = make(tmp, "a.mp4", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24:duration=2",
               "-c:v", "libx264", "-pix_fmt", "yuv420p")
    wav = make(tmp, "a.wav", "-f", "lavfi", "-i", "sine=frequency=440:duration=1")
    a = save_upload(db, st, "My Photo.png", png)
    v = save_upload(db, st, "clip.mp4", mp4)
    m = save_upload(db, st, "song.wav", wav)
    assert (a["meta"]["media"], a["meta"]["width"], a["meta"]["height"]) == ("image", 320, 200)
    assert v["meta"]["media"] == "video" and v["duration_s"] == pytest.approx(2, abs=0.1)
    assert m["meta"]["media"] == "audio" and m["meta"]["width"] is None
    assert a["meta"]["name"] == "My Photo.png" and a["storage_key"].startswith("uploads/")
    assert st.exists(a["storage_key"])
    assert {x["id"] for x in db.list_assets("upload")} == {a["id"], v["id"], m["id"]}


def test_rejects_bad_uploads_and_leaves_nothing_behind(env):
    db, st, _ = env
    for name, data, msg in [("x.exe", b"abc", "not supported"), ("x.png", b"", "empty"),
                            ("x.png", b"not an image at all", "cannot read|not a valid"),
                            ("noext", b"abc", "not supported")]:
        with pytest.raises(UploadError, match=msg):
            save_upload(db, st, name, data)
    assert db.list_assets() == []
    assert not list((st.root / "uploads").glob("*")) if (st.root / "uploads").exists() else True


def test_filename_is_sanitised(env):
    db, st, tmp = env
    png = make(tmp, "a.png", "-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1")
    a = save_upload(db, st, "../../etc/pa<ss>wd.png", png)
    assert a["meta"]["name"] == "pa_ss_wd.png" and ".." not in a["storage_key"]


def test_old_databases_get_the_meta_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE assets (id TEXT PRIMARY KEY, kind TEXT NOT NULL, storage_key TEXT NOT NULL, "
              "duration_s REAL, size_bytes INTEGER, created_at REAL NOT NULL)")
    c.commit(); c.close()
    db = Database(path)
    assert db.get_asset(db.add_asset(kind="clip", storage_key="k", duration_s=1, size_bytes=1, now=1.0,
                                     meta={"a": 1}))["meta"] == {"a": 1}


def test_clip_length_falls_back_to_ffmpeg_when_ffprobe_is_missing(tmp_path, monkeypatch):
    from app.media import probe_duration
    mp4 = make(tmp_path, "d.mp4", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=24:duration=3",
               "-c:v", "libx264", "-pix_fmt", "yuv420p")
    real = subprocess.run

    def no_ffprobe(cmd, *a, **k):
        if cmd[0] == "ffprobe":
            raise FileNotFoundError("ffprobe")
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", no_ffprobe)
    assert probe_duration(mp4) == pytest.approx(3.0, abs=0.2)


@pytest.mark.skipif(not __import__("os").path.isdir("/proc/self/fd"), reason="needs /proc to list open files")
def test_clip_is_closed_before_ffprobe_reads_it(tmp_path, monkeypatch):
    """Windows cannot open a file another process still holds open, so Python must close it first."""
    import os
    from app.media import probe_duration
    mp4 = make(tmp_path, "c.mp4", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=24:duration=2",
               "-c:v", "libx264", "-pix_fmt", "yuv420p")
    real, held = subprocess.run, []

    def spy(cmd, *a, **k):
        path = cmd[-1]
        if cmd[0] == "ffprobe":
            held.extend(fd for fd in os.listdir("/proc/self/fd")
                        if os.path.exists(f"/proc/self/fd/{fd}") and os.path.realpath(f"/proc/self/fd/{fd}") == os.path.realpath(path))
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", spy)
    assert probe_duration(mp4) == pytest.approx(2.0, abs=0.2)
    assert held == [], "the temp file was still open while ffprobe ran"


@pytest.mark.parametrize("ext", [".m4v", ".avi", ".3gp", ".mts", ".mpg", ".wmv", ".flv", ".MOV", ".MP4"])
def test_phone_camera_and_older_video_formats_are_accepted(env, ext):
    db, st, tmp = env
    data = make(tmp, "src" + ext, "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=2",
                "-an", *(["-c:v", "libx264", "-pix_fmt", "yuv420p"] if ext == ".3gp" else []))
    # picture only: sample audio codecs vary by container and encoder build, and are not what is tested;
    # 3gp's default H.263 only allows a few sizes, so that sample uses H.264 (which is what phones record)
    a = save_upload(db, st, "holiday" + ext, data)
    assert a["meta"]["media"] == "video" and (a["meta"]["width"], a["meta"]["height"]) == (320, 240)
    assert a["duration_s"] == pytest.approx(2, abs=0.3)
