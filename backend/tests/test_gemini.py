"""Phase 2 tests. The Gemini HTTP call is replaced by a fake, so nothing is billed."""
import base64
import subprocess

import pytest

from app.db import Database
from app.providers import GeminiOmniProvider, MockProvider, ProviderError, VideoRequest, get_provider
from app.providers.base import validate_request
from app.providers.gemini import ENDPOINT
from app.storage import LocalStorage
from app.worker import Worker


def make_mp4(tmp_path, seconds=6, size="360x640"):
    out = tmp_path / f"s{seconds}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc=size={size}:rate=24:duration={seconds}", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", str(out)], check=True)
    return out.read_bytes()


def ok_body(mp4: bytes) -> dict:
    return {"status": "completed",
            "steps": [{"content": [{"type": "text", "text": "done"},
                                   {"type": "video", "mime_type": "video/mp4",
                                    "data": base64.b64encode(mp4).decode()}]}]}


class FakeHttp:
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append((url, headers, payload))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def wait(provider, job_id):
    import time
    for _ in range(200):
        s = provider.status(job_id)
        if s.state != "running":
            return s
        time.sleep(0.01)
    raise AssertionError("provider never finished")


# -- request building ---------------------------------------------------------
def test_text_payload_and_headers(tmp_path):
    http = FakeHttp(ok_body(make_mp4(tmp_path)))
    p = GeminiOmniProvider("KEY", http_post=http)
    job = p.create(VideoRequest(prompt="a red sneaker", aspect_ratio="9:16"))
    assert wait(p, job).state == "done"
    url, headers, payload = http.calls[0]
    assert url == ENDPOINT and headers["x-goog-api-key"] == "KEY"
    assert payload == {"model": "gemini-omni-1.1-flash", "input": "a red sneaker",
                       "response_format": {"type": "video", "aspect_ratio": "9:16",
                                           "resolution": "720p"}}


def test_image_payload_is_base64_image_plus_text(tmp_path):
    img = tmp_path / "shoe.jpg"
    img.write_bytes(b"\xff\xd8\xffFAKEJPEG")
    http = FakeHttp(ok_body(make_mp4(tmp_path)))
    p = GeminiOmniProvider("KEY", http_post=http)
    job = p.create(VideoRequest(prompt="slow zoom", mode="image", image_path=str(img)))
    wait(p, job)
    items = http.calls[0][2]["input"]
    assert items[0] == {"type": "image", "data": base64.b64encode(img.read_bytes()).decode(),
                        "mime_type": "image/jpeg"}
    assert items[1] == {"type": "text", "text": "slow zoom"}


@pytest.mark.parametrize("name,size,msg", [("a.gif", 10, "JPEG, PNG or WebP"),
                                            ("a.png", 11 * 1024 * 1024, "larger than 10 MB")])
def test_bad_images_rejected_before_any_network_call(tmp_path, name, size, msg):
    f = tmp_path / name
    f.write_bytes(b"x" * size)
    http = FakeHttp({})
    p = GeminiOmniProvider("KEY", http_post=http)
    with pytest.raises(ProviderError, match=msg) as e:
        p.create(VideoRequest(prompt="x", mode="image", image_path=str(f)))
    assert e.value.retryable is False and http.calls == []


def test_duration_request_is_refused_because_gemini_cannot_honour_it():
    p = GeminiOmniProvider("KEY", http_post=FakeHttp({}))
    with pytest.raises(ProviderError, match="does not let you choose") as e:
        p.create(VideoRequest(prompt="x", duration_s=8))
    assert e.value.retryable is False


def test_missing_key_fails_fast(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        get_provider("gemini")


# -- responses and errors ------------------------------------------------------
def test_no_video_in_response_is_non_retryable():
    p = GeminiOmniProvider("KEY", http_post=FakeHttp({"status": "completed", "steps": []}))
    s = wait(p, p.create(VideoRequest(prompt="x")))
    assert s.state == "failed" and s.retryable is False and "blocked" in s.error


def test_http_errors_carry_retryable_flag():
    p = GeminiOmniProvider("KEY", http_post=FakeHttp(ProviderError("Gemini API error 429", True)))
    assert wait(p, p.create(VideoRequest(prompt="x"))).retryable is True
    p = GeminiOmniProvider("KEY", http_post=FakeHttp(ProviderError("Gemini API error 400", False)))
    assert wait(p, p.create(VideoRequest(prompt="x"))).retryable is False


def test_urllib_layer_classifies_status_codes(monkeypatch):
    import io
    import urllib.error
    from app.providers import gemini

    def raiser(code):
        def fake_urlopen(req, timeout):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b'{"error":"e"}'))
        return fake_urlopen

    for code, retryable in [(400, False), (403, False), (429, True), (503, True)]:
        monkeypatch.setattr(gemini.urllib.request, "urlopen", raiser(code))
        with pytest.raises(ProviderError) as e:
            gemini._urllib_post(ENDPOINT, {}, {}, 1)
        assert e.value.retryable is retryable, code


# -- cost uses the REAL clip length -------------------------------------------
def test_cost_is_computed_from_measured_length(tmp_path):
    p = GeminiOmniProvider("KEY", usd_per_sec=0.10)
    assert p.estimate_cost(VideoRequest(prompt="x"), seconds=6.0) == 0.6
    assert p.estimate_cost(VideoRequest(prompt="x")) == 0.8  # unknown length -> 8 s guess


# -- end to end through the Phase 1 worker -------------------------------------
class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def run(worker, db, job_id, clock, ticks=60):
    import time
    for _ in range(ticks):
        worker.tick()
        if db.get_job(job_id)["status"] in ("done", "failed"):
            return
        clock.t += 6
        time.sleep(0.01)


def test_worker_records_real_seconds_and_cost(tmp_path):
    clock, db = Clock(), Database()
    p = GeminiOmniProvider("KEY", usd_per_sec=0.10, http_post=FakeHttp(ok_body(make_mp4(tmp_path, 6))))
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock)
    job_id = db.create_job(provider="gemini", model=p.model, mode="text", prompt="x",
                           settings={"aspect_ratio": "9:16"}, now=clock())
    run(worker, db, job_id, clock)
    assert db.get_job(job_id)["status"] == "done"
    usage = db.usage_for_job(job_id)[0]
    assert usage["seconds"] == pytest.approx(6.0, abs=0.2)
    assert usage["est_cost_usd"] == pytest.approx(0.6, abs=0.03)


def test_non_retryable_failure_stops_after_one_attempt(tmp_path):
    clock, db = Clock(), Database()
    p = GeminiOmniProvider("KEY", http_post=FakeHttp({"status": "completed", "steps": []}))
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock)
    job_id = db.create_job(provider="gemini", model=p.model, mode="text", prompt="x",
                           settings={"aspect_ratio": "9:16"}, now=clock())
    run(worker, db, job_id, clock)
    job = db.get_job(job_id)
    assert job["status"] == "failed" and job["attempts"] == 1


def test_retryable_failure_uses_all_three_attempts(tmp_path):
    clock, db = Clock(), Database()
    p = GeminiOmniProvider("KEY", http_post=FakeHttp(ProviderError("Gemini API error 503", True)))
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock, backoff_base_s=1)
    job_id = db.create_job(provider="gemini", model=p.model, mode="text", prompt="x",
                           settings={"aspect_ratio": "9:16"}, now=clock())
    run(worker, db, job_id, clock, ticks=200)
    job = db.get_job(job_id)
    assert job["status"] == "failed" and job["attempts"] == 3


# -- capabilities / mock parity ------------------------------------------------
def test_capabilities_differ_by_provider():
    g, m = GeminiOmniProvider("K").capabilities, MockProvider().capabilities
    assert g.duration_control is False and m.duration_control is True
    validate_request(m, VideoRequest(prompt="x", duration_s=5))
    with pytest.raises(ProviderError):
        validate_request(m, VideoRequest(prompt="x", duration_s=30))
    with pytest.raises(ProviderError, match="image mode needs an image"):
        validate_request(g, VideoRequest(prompt="x", mode="image"))
