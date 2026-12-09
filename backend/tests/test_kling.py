"""Kling adapter: all HTTP is faked, so these check the request/response handling written from Kling's docs,
not the live service."""
import subprocess
import urllib.error

import pytest
from PIL import Image

from app.db import Database
from app.providers import KlingProvider, ProviderError, VideoRequest, get_provider
from app.providers.base import DONE, FAILED, RUNNING
from app.providers.kling import DEFAULT_BASE_URL, DEFAULT_MODEL, _http_error, snap_duration
from app.storage import LocalStorage
from app.worker import Worker
from test_gemini import Clock, make_mp4, run


class FakeKling:
    """Records calls; `tasks` is the status the next GET /tasks returns."""
    def __init__(self, task_status="processing", outputs=None, message=None, create_body=None):
        self.calls, self.task_status, self.outputs, self.message = [], task_status, outputs or [], message
        self.create_body = create_body or {"code": 0, "message": "", "data": {"id": "task-1", "status": "submitted"}}

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, headers, payload))
        if method == "POST":
            return self.create_body
        return {"code": 0, "data": [{"id": "task-1", "status": self.task_status, "message": self.message, "outputs": self.outputs}]}


def png(tmp_path, name="a.png"):
    p = tmp_path / name
    Image.new("RGB", (640, 360), "red").save(p)
    return str(p)


def test_text_request_matches_the_documented_shape():
    fake = FakeKling()
    k = KlingProvider("KEY", http=fake)
    task = k.create(VideoRequest("a red sneaker", aspect_ratio="9:16", duration_s=5))
    method, url, headers, payload = fake.calls[0]
    assert task == "task-1" and method == "POST"
    assert url == f"{DEFAULT_BASE_URL}/text-to-video/{DEFAULT_MODEL}"
    assert headers["Authorization"] == "Bearer KEY"
    assert payload == {"prompt": "a red sneaker", "settings": {"duration": 5, "resolution": "720p", "audio": "off", "aspect_ratio": "9:16"}}


def test_image_request_uses_first_frame_and_no_aspect_ratio(tmp_path):
    fake = FakeKling()
    KlingProvider("KEY", http=fake).create(VideoRequest("slow push in", mode="image", image_path=png(tmp_path), duration_s=10))
    _, url, _, payload = fake.calls[0]
    assert url.endswith(f"/image-to-video/{DEFAULT_MODEL}")
    assert payload["contents"][0] == {"type": "prompt", "text": "slow push in"}
    assert payload["contents"][1]["type"] == "first_frame" and len(payload["contents"][1]["url"]) > 100
    assert payload["settings"]["duration"] == 10 and "aspect_ratio" not in payload["settings"]


def test_webp_and_missing_images_are_rejected_before_any_call(tmp_path):
    fake = FakeKling()
    webp = tmp_path / "a.webp"
    Image.new("RGB", (400, 400)).save(webp)
    with pytest.raises(ProviderError, match="JPG or PNG") as e:
        KlingProvider("KEY", http=fake).create(VideoRequest("x", mode="image", image_path=str(webp)))
    assert e.value.retryable is False and fake.calls == []
    with pytest.raises(ProviderError, match="needs an image"):
        KlingProvider("KEY", http=fake).create(VideoRequest("x", mode="image"))


def test_only_5_or_10_second_clips_and_the_cost_follows():
    assert [snap_duration(d) for d in (None, 5, 6, 7, 8, 10)] == [5, 5, 5, 5, 10, 10]
    k = KlingProvider("KEY", usd_per_sec=0.042, http=FakeKling())
    assert k.estimate_cost(VideoRequest("x")) == pytest.approx(0.21)
    assert k.estimate_cost(VideoRequest("x", duration_s=10)) == pytest.approx(0.42)
    assert k.estimate_cost(VideoRequest("x", duration_s=10), seconds=4.0) == pytest.approx(0.168)   # real length wins
    with pytest.raises(ProviderError, match="duration must be 5 to 10"):
        k.create(VideoRequest("x", duration_s=3))
    with pytest.raises(ProviderError, match="unsupported aspect ratio"):
        k.create(VideoRequest("x", aspect_ratio="4:5"))


def test_status_mapping_and_failure_reason():
    k = KlingProvider("KEY", http=FakeKling("submitted"))
    assert k.status("task-1").state == RUNNING
    assert KlingProvider("KEY", http=FakeKling("processing")).status("task-1").state == RUNNING
    assert KlingProvider("KEY", http=FakeKling("succeeded")).status("task-1").state == DONE
    st = KlingProvider("KEY", http=FakeKling("failed", message="content policy")).status("task-1")
    assert st.state == FAILED and "content policy" in st.error and st.retryable is False


def test_fetch_downloads_the_video_url_and_checks_it():
    out = [{"type": "video", "url": "https://cdn.example/v.mp4", "duration": "5"}]
    got = []
    k = KlingProvider("KEY", http=FakeKling("succeeded", out), http_get=lambda url, h, t: (got.append(url), b"x" * 5000)[1])
    assert k.fetch("task-1") == b"x" * 5000 and got == ["https://cdn.example/v.mp4"]
    with pytest.raises(ProviderError, match="empty or corrupt"):
        KlingProvider("KEY", http=FakeKling("succeeded", out), http_get=lambda *a: b"tiny").fetch("task-1")
    with pytest.raises(ProviderError, match="no video"):
        KlingProvider("KEY", http=FakeKling("succeeded", []), http_get=lambda *a: b"").fetch("task-1")
    with pytest.raises(ProviderError, match="not finished"):
        KlingProvider("KEY", http=FakeKling("processing", out)).fetch("task-1")


def test_api_level_errors_and_http_errors():
    bad = FakeKling(create_body={"code": 1102, "message": "balance not enough"})
    with pytest.raises(ProviderError, match="balance not enough") as e:
        KlingProvider("KEY", http=bad).create(VideoRequest("x"))
    assert e.value.retryable is False
    with pytest.raises(ProviderError, match="did not return a task id"):
        KlingProvider("KEY", http=FakeKling(create_body={"code": 0, "data": {}})).create(VideoRequest("x"))

    def http_error(code):
        return urllib.error.HTTPError("u", code, "m", {}, __import__("io").BytesIO(b"body"))
    assert _http_error(http_error(401)).retryable is False and "API key" in str(_http_error(http_error(401)))
    assert _http_error(http_error(429)).retryable is True and _http_error(http_error(503)).retryable is True
    assert _http_error(http_error(400)).retryable is False


def test_configuration_from_the_environment(monkeypatch):
    monkeypatch.delenv("KLING_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="KLING_API_KEY"):
        get_provider("kling")
    monkeypatch.setenv("KLING_API_KEY", "K")
    monkeypatch.setenv("CLIPFORGE_KLING_MODEL", "kling-2.5-turbo")
    monkeypatch.setenv("CLIPFORGE_KLING_RESOLUTION", "1080p")
    monkeypatch.setenv("CLIPFORGE_KLING_USD_PER_SEC", "0.07")
    monkeypatch.setenv("CLIPFORGE_KLING_BASE_URL", "https://example.test/")
    p = get_provider("kling")
    assert (p.name, p.model, p.resolution, p.usd_per_sec, p.base_url) == ("kling", "kling-2.5-turbo", "1080p", 0.07, "https://example.test")


def test_worker_runs_a_kling_job_end_to_end_and_records_cost(tmp_path):
    mp4 = make_mp4(tmp_path, 5)
    out = [{"type": "video", "url": "https://cdn.example/v.mp4"}]
    p = KlingProvider("KEY", usd_per_sec=0.042, http=FakeKling("succeeded", out), http_get=lambda *a: mp4)
    clock, db = Clock(), Database()
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock)
    job_id = db.create_job(provider="kling", model=p.model, mode="text", prompt="x", settings={"aspect_ratio": "9:16", "duration_s": 5}, now=clock())
    run(worker, db, job_id, clock)
    assert db.get_job(job_id)["status"] == "done"
    usage = db.usage_for_job(job_id)[0]
    assert usage["seconds"] == pytest.approx(5.0, abs=0.2) and usage["est_cost_usd"] == pytest.approx(0.21, abs=0.02)
