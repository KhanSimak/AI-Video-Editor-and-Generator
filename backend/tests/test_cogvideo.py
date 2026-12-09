"""CogVideoX-Flash (Zhipu BigModel) adapter: all HTTP is faked, so these check the request/response
handling written from Zhipu's docs, not the live service."""
import io
import urllib.error

import pytest
from PIL import Image

from app.db import Database
from app.providers import CogVideoProvider, ProviderError, VideoRequest, get_provider
from app.providers.base import DONE, FAILED, RUNNING
from app.providers.cogvideo import DEFAULT_BASE_URL, DEFAULT_MODEL, _http_error
from app.storage import LocalStorage
from app.worker import Worker
from test_gemini import Clock, make_mp4, run


class FakeBigModel:
    def __init__(self, task_status="PROCESSING", urls=None, create_body=None):
        self.calls, self.task_status, self.urls = [], task_status, urls or []
        self.create_body = ({"id": "task-1", "request_id": "r1", "task_status": "PROCESSING"}
                            if create_body is None else create_body)

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, headers, payload))
        if method == "POST":
            return self.create_body
        return {"model": DEFAULT_MODEL, "task_status": self.task_status, "request_id": "r1",
                "video_result": [{"url": u, "cover_image_url": "c"} for u in self.urls]}


def png(tmp_path, name="a.png"):
    p = tmp_path / name
    Image.new("RGB", (640, 360), "red").save(p)
    return str(p)


def test_text_request_matches_the_documented_shape():
    fake = FakeBigModel()
    task = CogVideoProvider("KEY", http=fake).create(VideoRequest("a red sneaker", aspect_ratio="9:16"))
    method, url, headers, payload = fake.calls[0]
    assert task == "task-1" and method == "POST"
    assert url == f"{DEFAULT_BASE_URL}/paas/v4/videos/generations"
    assert headers["Authorization"] == "Bearer KEY"
    assert payload == {"model": DEFAULT_MODEL, "prompt": "a red sneaker", "quality": "speed",
                       "with_audio": False, "fps": 30, "size": "1080x1920"}
    CogVideoProvider("KEY", http=fake).create(VideoRequest("x", aspect_ratio="16:9"))
    assert fake.calls[1][3]["size"] == "1920x1080"


def test_image_request_sends_a_data_uri_and_no_size(tmp_path):
    fake = FakeBigModel()
    CogVideoProvider("KEY", http=fake).create(VideoRequest("slow push in", mode="image", image_path=png(tmp_path)))
    payload = fake.calls[0][3]
    assert payload["image_url"].startswith("data:image/png;base64,") and "size" not in payload
    assert payload["prompt"] == "slow push in"


def test_bad_images_and_unsupported_options_are_rejected_before_any_call(tmp_path):
    fake = FakeBigModel()
    webp = tmp_path / "a.webp"
    Image.new("RGB", (400, 400)).save(webp)
    with pytest.raises(ProviderError, match="JPG or PNG") as e:
        CogVideoProvider("KEY", http=fake).create(VideoRequest("x", mode="image", image_path=str(webp)))
    assert e.value.retryable is False
    with pytest.raises(ProviderError, match="needs an image"):
        CogVideoProvider("KEY", http=fake).create(VideoRequest("x", mode="image"))
    with pytest.raises(ProviderError, match="does not let you choose clip duration"):
        CogVideoProvider("KEY", http=fake).create(VideoRequest("x", duration_s=5))
    with pytest.raises(ProviderError, match="unsupported aspect ratio"):
        CogVideoProvider("KEY", http=fake).create(VideoRequest("x", aspect_ratio="1:1"))
    assert fake.calls == []


def test_free_model_costs_nothing_unless_a_price_is_set():
    assert CogVideoProvider("KEY", http=FakeBigModel()).estimate_cost(VideoRequest("x")) == 0.0
    paid = CogVideoProvider("KEY", usd_per_sec=0.04, http=FakeBigModel())
    assert paid.estimate_cost(VideoRequest("x")) == pytest.approx(0.2)
    assert paid.estimate_cost(VideoRequest("x"), seconds=10.0) == pytest.approx(0.4)


def test_status_mapping():
    assert CogVideoProvider("KEY", http=FakeBigModel("PROCESSING")).status("task-1").state == RUNNING
    assert CogVideoProvider("KEY", http=FakeBigModel("SUCCESS")).status("task-1").state == DONE
    st = CogVideoProvider("KEY", http=FakeBigModel("FAIL")).status("task-1")
    assert st.state == FAILED and st.retryable is False


def test_fetch_downloads_the_video_url_and_checks_it():
    got = []
    p = CogVideoProvider("KEY", http=FakeBigModel("SUCCESS", ["https://cdn.example/v.mp4"]),
                         http_get=lambda url, h, t: (got.append(url), b"x" * 5000)[1])
    assert p.fetch("task-1") == b"x" * 5000 and got == ["https://cdn.example/v.mp4"]
    with pytest.raises(ProviderError, match="empty or corrupt"):
        CogVideoProvider("KEY", http=FakeBigModel("SUCCESS", ["https://c/v.mp4"]), http_get=lambda *a: b"tiny").fetch("task-1")
    with pytest.raises(ProviderError, match="no video"):
        CogVideoProvider("KEY", http=FakeBigModel("SUCCESS", []), http_get=lambda *a: b"").fetch("task-1")
    with pytest.raises(ProviderError, match="not finished"):
        CogVideoProvider("KEY", http=FakeBigModel("PROCESSING", ["https://c/v.mp4"])).fetch("task-1")


def test_api_level_errors_and_http_errors():
    bad = FakeBigModel(create_body={"error": {"code": "1305", "message": "too many requests"}})
    with pytest.raises(ProviderError, match="too many requests") as e:
        CogVideoProvider("KEY", http=bad).create(VideoRequest("x"))
    assert e.value.retryable is False
    with pytest.raises(ProviderError, match="did not return a task id"):
        CogVideoProvider("KEY", http=FakeBigModel(create_body={})).create(VideoRequest("x"))
    with pytest.raises(ProviderError, match="task_status FAIL"):
        CogVideoProvider("KEY", http=FakeBigModel(create_body={"id": "t", "task_status": "FAIL"})).create(VideoRequest("x"))

    def http_error(code):
        return urllib.error.HTTPError("u", code, "m", {}, io.BytesIO(b"body"))
    assert _http_error(http_error(401)).retryable is False and "API key" in str(_http_error(http_error(401)))
    assert _http_error(http_error(429)).retryable is True and _http_error(http_error(503)).retryable is True
    assert _http_error(http_error(400)).retryable is False


def test_configuration_from_the_environment(monkeypatch):
    monkeypatch.delenv("BIGMODEL_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="BIGMODEL_API_KEY"):
        get_provider("cogvideo")
    monkeypatch.setenv("BIGMODEL_API_KEY", "K")
    monkeypatch.setenv("CLIPFORGE_COGVIDEO_MODEL", "cogvideox-2")
    monkeypatch.setenv("CLIPFORGE_COGVIDEO_QUALITY", "quality")
    monkeypatch.setenv("CLIPFORGE_COGVIDEO_BASE_URL", "https://example.test/")
    p = get_provider("cogvideo")
    assert (p.name, p.model, p.quality, p.base_url, p.usd_per_sec) == ("cogvideo", "cogvideox-2", "quality", "https://example.test", 0.0)


def test_worker_runs_a_cogvideo_job_end_to_end_with_zero_cost(tmp_path):
    mp4 = make_mp4(tmp_path, 5)
    p = CogVideoProvider("KEY", http=FakeBigModel("SUCCESS", ["https://cdn.example/v.mp4"]), http_get=lambda *a: mp4)
    clock, db = Clock(), Database()
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock)
    job_id = db.create_job(provider="cogvideo", model=p.model, mode="text", prompt="x",
                           settings={"aspect_ratio": "9:16"}, now=clock())
    run(worker, db, job_id, clock)
    assert db.get_job(job_id)["status"] == "done"
    usage = db.usage_for_job(job_id)[0]
    assert usage["seconds"] == pytest.approx(5.0, abs=0.2) and usage["est_cost_usd"] == 0.0
