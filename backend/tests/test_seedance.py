"""Seedance (BytePlus) adapter: all HTTP is faked, so these check the request/response handling written
from BytePlus's docs, not the live service."""
import io
import urllib.error

import pytest
from PIL import Image

from app.db import Database
from app.providers import ProviderError, SeedanceProvider, VideoRequest, get_provider
from app.providers.base import DONE, FAILED, RUNNING
from app.providers.seedance import DEFAULT_BASE_URL, DEFAULT_MODEL, _http_error, clamp_duration
from app.storage import LocalStorage
from app.worker import Worker
from test_gemini import Clock, make_mp4, run


class FakeArk:
    def __init__(self, status="running", video_url=None, error=None, create_body=None):
        self.calls, self.status, self.video_url, self.error = [], status, video_url, error
        self.create_body = {"id": "cgt-1"} if create_body is None else create_body

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, headers, payload))
        if method == "POST":
            return self.create_body
        task = {"id": "cgt-1", "status": self.status}
        if self.video_url:
            task["content"] = {"video_url": self.video_url}
        if self.error:
            task["error"] = self.error
        return task


def png(tmp_path, name="a.png"):
    p = tmp_path / name
    Image.new("RGB", (640, 360), "red").save(p)
    return str(p)


def test_text_request_matches_the_documented_shape():
    fake = FakeArk()
    task = SeedanceProvider("KEY", http=fake).create(VideoRequest("a red sneaker", aspect_ratio="9:16", duration_s=6))
    method, url, headers, payload = fake.calls[0]
    assert task == "cgt-1" and method == "POST"
    assert url == f"{DEFAULT_BASE_URL}/contents/generations/tasks"
    assert headers["Authorization"] == "Bearer KEY"
    assert payload == {"model": DEFAULT_MODEL, "content": [{"type": "text", "text": "a red sneaker"}],
                       "resolution": "720p", "ratio": "9:16", "duration": 6, "watermark": False}


def test_image_request_sends_a_data_uri_and_adaptive_ratio(tmp_path):
    fake = FakeArk()
    SeedanceProvider("KEY", http=fake).create(VideoRequest("slow push in", mode="image", image_path=png(tmp_path)))
    payload = fake.calls[0][3]
    assert payload["content"][0] == {"type": "text", "text": "slow push in"}
    assert payload["content"][1]["type"] == "image_url"
    assert payload["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert payload["ratio"] == "adaptive" and payload["duration"] == 5


def test_bad_images_are_rejected_before_any_call(tmp_path):
    fake = FakeArk()
    gif = tmp_path / "a.gif"
    Image.new("RGB", (50, 50)).save(gif)
    with pytest.raises(ProviderError, match="JPG, PNG or WebP") as e:
        SeedanceProvider("KEY", http=fake).create(VideoRequest("x", mode="image", image_path=str(gif)))
    assert e.value.retryable is False and fake.calls == []
    with pytest.raises(ProviderError, match="needs an image"):
        SeedanceProvider("KEY", http=fake).create(VideoRequest("x", mode="image"))


def test_duration_range_and_cost_estimate():
    assert [clamp_duration(d) for d in (None, 1, 2, 5, 12, 30)] == [5, 2, 2, 5, 12, 12]
    p = SeedanceProvider("KEY", http=FakeArk())
    assert p.estimate_cost(VideoRequest("x")) == 0.0          # free quota by default
    paid = SeedanceProvider("KEY", usd_per_sec=0.1, http=FakeArk())
    assert paid.estimate_cost(VideoRequest("x", duration_s=8)) == pytest.approx(0.8)
    assert paid.estimate_cost(VideoRequest("x"), seconds=4.0) == pytest.approx(0.4)   # real length wins
    with pytest.raises(ProviderError, match="duration must be 2 to 12"):
        p.create(VideoRequest("x", duration_s=20))
    with pytest.raises(ProviderError, match="unsupported aspect ratio"):
        p.create(VideoRequest("x", aspect_ratio="4:5"))


def test_status_mapping_and_failure_reason():
    for s in ("queued", "running"):
        assert SeedanceProvider("KEY", http=FakeArk(s)).status("cgt-1").state == RUNNING
    assert SeedanceProvider("KEY", http=FakeArk("succeeded")).status("cgt-1").state == DONE
    st = SeedanceProvider("KEY", http=FakeArk("failed", error={"code": "x", "message": "content policy"})).status("cgt-1")
    assert st.state == FAILED and "content policy" in st.error and st.retryable is False
    st = SeedanceProvider("KEY", http=FakeArk("expired")).status("cgt-1")
    assert st.state == FAILED and st.retryable is True


def test_fetch_downloads_the_video_url_and_checks_it():
    got = []
    p = SeedanceProvider("KEY", http=FakeArk("succeeded", "https://cdn.example/v.mp4"),
                         http_get=lambda url, h, t: (got.append(url), b"x" * 5000)[1])
    assert p.fetch("cgt-1") == b"x" * 5000 and got == ["https://cdn.example/v.mp4"]
    with pytest.raises(ProviderError, match="empty or corrupt"):
        SeedanceProvider("KEY", http=FakeArk("succeeded", "https://c/v.mp4"), http_get=lambda *a: b"tiny").fetch("cgt-1")
    with pytest.raises(ProviderError, match="no video"):
        SeedanceProvider("KEY", http=FakeArk("succeeded"), http_get=lambda *a: b"").fetch("cgt-1")
    with pytest.raises(ProviderError, match="not finished"):
        SeedanceProvider("KEY", http=FakeArk("running", "https://c/v.mp4")).fetch("cgt-1")


def test_api_level_errors_and_http_errors():
    bad = FakeArk(create_body={"error": {"code": "QuotaExceeded", "message": "free quota used up"}})
    with pytest.raises(ProviderError, match="free quota used up") as e:
        SeedanceProvider("KEY", http=bad).create(VideoRequest("x"))
    assert e.value.retryable is False
    with pytest.raises(ProviderError, match="did not return a task id"):
        SeedanceProvider("KEY", http=FakeArk(create_body={})).create(VideoRequest("x"))

    def http_error(code):
        return urllib.error.HTTPError("u", code, "m", {}, io.BytesIO(b"body"))
    assert _http_error(http_error(401)).retryable is False and "API key" in str(_http_error(http_error(401)))
    assert _http_error(http_error(429)).retryable is True and _http_error(http_error(503)).retryable is True
    assert _http_error(http_error(400)).retryable is False


def test_configuration_from_the_environment(monkeypatch):
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="ARK_API_KEY"):
        get_provider("seedance")
    monkeypatch.setenv("ARK_API_KEY", "K")
    monkeypatch.setenv("CLIPFORGE_SEEDANCE_MODEL", "seedance-1-0-pro-fast-251015")
    monkeypatch.setenv("CLIPFORGE_SEEDANCE_RESOLUTION", "480p")
    monkeypatch.setenv("CLIPFORGE_SEEDANCE_USD_PER_SEC", "0.05")
    monkeypatch.setenv("CLIPFORGE_SEEDANCE_BASE_URL", "https://example.test/")
    p = get_provider("seedance")
    assert (p.name, p.model, p.resolution, p.usd_per_sec, p.base_url) == (
        "seedance", "seedance-1-0-pro-fast-251015", "480p", 0.05, "https://example.test")


def test_worker_runs_a_seedance_job_end_to_end_with_zero_cost(tmp_path):
    mp4 = make_mp4(tmp_path, 5)
    p = SeedanceProvider("KEY", http=FakeArk("succeeded", "https://cdn.example/v.mp4"), http_get=lambda *a: mp4)
    clock, db = Clock(), Database()
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock)
    job_id = db.create_job(provider="seedance", model=p.model, mode="text", prompt="x",
                           settings={"aspect_ratio": "9:16", "duration_s": 5}, now=clock())
    run(worker, db, job_id, clock)
    assert db.get_job(job_id)["status"] == "done"
    usage = db.usage_for_job(job_id)[0]
    assert usage["seconds"] == pytest.approx(5.0, abs=0.2) and usage["est_cost_usd"] == 0.0
