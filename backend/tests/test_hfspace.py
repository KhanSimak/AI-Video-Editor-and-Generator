"""Hugging Face Space provider. Fake-client tests check the logic; the last tests run the REAL gradio_client
against a REAL local Gradio app (skipped if gradio is not installed), which proves the discovery/submit/poll/
download mechanics, though not any specific Hugging Face Space."""
import subprocess
import threading
import time

import pytest
from PIL import Image

from app.db import Database
from app.providers import HFSpaceProvider, ProviderError, VideoRequest, get_provider
from app.providers.base import DONE, FAILED, RUNNING
from app.providers.hfspace import _find_video
from app.storage import LocalStorage
from app.worker import Worker
from test_gemini import Clock, make_mp4, run

PARAMS = [  # what gradio_client reports for a typical LTX Space (an optional image shows up as "required")
    {"parameter_name": "input_image", "component": "Image", "parameter_has_default": False},
    {"parameter_name": "prompt", "component": "Textbox", "parameter_has_default": False},
    {"parameter_name": "duration", "component": "Slider", "parameter_has_default": True},
    {"parameter_name": "seed", "component": "Number", "parameter_has_default": True},
    {"parameter_name": "height", "component": "Number", "parameter_has_default": True},
    {"parameter_name": "width", "component": "Number", "parameter_has_default": True},
]


class FakeJob:
    def __init__(self, done=False, result=None, error=None):
        self._done, self._result, self._error = done, result, error

    def done(self):
        return self._done

    def result(self, timeout=None):
        if self._error:
            raise self._error
        return self._result


class FakeClient:
    def __init__(self, params=PARAMS, job=None, endpoints=None):
        self.params, self.job, self.submitted = params, job or FakeJob(), []
        self.endpoints = endpoints or {"/generate_video": {"parameters": params}, "/other": {"parameters": []}}

    def view_api(self, return_format="dict"):
        return {"named_endpoints": self.endpoints, "unnamed_endpoints": {}}

    def submit(self, *a, api_name=None, **kw):
        self.submitted.append((api_name, kw))
        return self.job


def provider(client, **kw):
    return HFSpaceProvider("TOKEN", client_factory=lambda: client, **kw)


def png(tmp_path):
    p = tmp_path / "a.png"
    Image.new("RGB", (64, 64), "red").save(p)
    return str(p)


def test_text_request_fills_prompt_size_and_leaves_the_optional_image_empty():
    c = FakeClient()
    provider(c).create(VideoRequest("a red sneaker", aspect_ratio="9:16"))
    api, kw = c.submitted[0]
    assert api == "/generate_video"
    assert kw == {"prompt": "a red sneaker", "width": 448, "height": 768, "input_image": None}


def test_image_request_sends_the_photo(tmp_path):
    pytest.importorskip("gradio_client")
    c = FakeClient()
    provider(c).create(VideoRequest("slow push in", mode="image", image_path=png(tmp_path), aspect_ratio="16:9"))
    kw = c.submitted[0][1]
    assert kw["width"] == 768 and kw["height"] == 448 and kw["input_image"] is not None


def test_your_fixed_inputs_win_and_unknown_ones_are_ignored():
    c = FakeClient()
    provider(c, extra={"duration": 6, "nonsense": 1}).create(VideoRequest("x"))
    kw = c.submitted[0][1]
    assert kw["duration"] == 6 and "nonsense" not in kw


def test_space_without_image_input_cannot_animate_photos(tmp_path):
    c = FakeClient(params=[p for p in PARAMS if p["parameter_name"] != "input_image"])
    with pytest.raises(ProviderError, match="no image input") as e:
        provider(c).create(VideoRequest("x", mode="image", image_path=png(tmp_path)))
    assert e.value.retryable is False and c.submitted == []


def test_missing_required_inputs_and_wrong_endpoint_are_explained():
    odd = PARAMS + [{"parameter_name": "style_code", "component": "Textbox", "parameter_has_default": False}]
    with pytest.raises(ProviderError, match="style_code"):
        provider(FakeClient(params=odd)).create(VideoRequest("x"))
    with pytest.raises(ProviderError, match="no endpoint '/nope'"):
        provider(FakeClient(), api_name="nope").create(VideoRequest("x"))
    with pytest.raises(ProviderError, match="smoke_hfspace.py --info"):
        provider(FakeClient(endpoints={"/x": {"parameters": [{"parameter_name": "n", "component": "Number"}]}})).create(VideoRequest("x"))


def test_status_quota_busy_and_lost_job_mapping(tmp_path):
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x" * 5000)
    c = FakeClient(job=FakeJob(done=False))
    p = provider(c)
    jid = p.create(VideoRequest("x"))
    assert p.status(jid).state == RUNNING
    c.job._done, c.job._result = True, (str(vid), 42)
    assert p.status(jid).state == DONE and p.fetch(jid) == b"x" * 5000

    q = provider(FakeClient(job=FakeJob(True, error=Exception("You have exceeded your GPU quota (60s requested vs. 30s left)"))))
    st = q.status(q.create(VideoRequest("x")))
    assert st.state == FAILED and st.retryable is False and "quota" in st.error and "24 hours" in st.error
    b = provider(FakeClient(job=FakeJob(True, error=Exception("The queue is full, try again"))))
    st = b.status(b.create(VideoRequest("x")))
    assert st.state == FAILED and st.retryable is True
    assert provider(FakeClient()).status("unknown").retryable is True


def test_fetch_finds_the_video_in_any_shape_and_rejects_empty(tmp_path):
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x" * 5000)
    assert _find_video(str(vid)) == str(vid)
    assert _find_video({"video": str(vid), "subtitles": None}) == str(vid)
    assert _find_video(("note", {"path": str(vid)}, 7)) == str(vid)
    assert _find_video(["nothing", 3]) is None
    tiny = tmp_path / "t.mp4"
    tiny.write_bytes(b"x")
    p = provider(FakeClient(job=FakeJob(True, result=str(tiny))))
    jid = p.create(VideoRequest("x"))
    assert p.status(jid).state == DONE
    with pytest.raises(ProviderError, match="empty or corrupt"):
        p.fetch(jid)
    with pytest.raises(ProviderError, match="not finished"):
        provider(FakeClient()).fetch("nope")


def test_configuration_from_the_environment(monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    with pytest.raises(ProviderError, match="HF_TOKEN") as e:
        get_provider("hfspace")
    assert "no card" in str(e.value) and e.value.retryable is False
    monkeypatch.setenv("HF_TOKEN", "hf_x")
    monkeypatch.setenv("CLIPFORGE_HF_SPACE", "me/my-space")
    monkeypatch.setenv("CLIPFORGE_HF_EXTRA", '{"duration": 4}')
    p = get_provider("hfspace")
    assert (p.name, p.model, p.extra, p.estimate_cost(VideoRequest("x"))) == ("hfspace", "me/my-space", {"duration": 4}, 0.0)
    monkeypatch.setenv("CLIPFORGE_HF_EXTRA", "not json")
    with pytest.raises(ProviderError, match="not valid JSON"):
        get_provider("hfspace")


# ---------------------------------------------------------------- real gradio_client against a real local app
@pytest.fixture(scope="module")
def local_space():
    gr = pytest.importorskip("gradio")
    pytest.importorskip("gradio_client")
    calls = []

    def generate_video(input_image, prompt: str, duration: float = 3.0, seed: int = 42, height: int = 512, width: int = 768):
        calls.append({"image": input_image, "prompt": prompt, "w": width, "h": height})
        import tempfile
        out = tempfile.mktemp(suffix=".mp4")
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r=24:d=1", "-pix_fmt", "yuv420p", out],
                       check=True, capture_output=True)
        return out, seed

    with gr.Blocks() as demo:
        img, prompt = gr.Image(type="filepath"), gr.Textbox()
        dur, seed = gr.Slider(1, 8, value=3), gr.Number(value=42, precision=0)
        h, w = gr.Number(value=512, precision=0), gr.Number(value=768, precision=0)
        vid, used = gr.Video(), gr.Number()
        gr.Button().click(generate_video, [img, prompt, dur, seed, h, w], [vid, used], api_name="generate_video")
    _, url, _ = demo.launch(server_name="127.0.0.1", server_port=7872, prevent_thread_lock=True, quiet=True)
    yield url, calls
    demo.close()


def _wait(p, jid, secs=60):
    end = time.time() + secs
    while (st := p.status(jid)).state == RUNNING and time.time() < end:
        time.sleep(0.3)
    return st


def test_real_client_text_to_video_end_to_end(local_space):
    url, calls = local_space
    p = HFSpaceProvider("tok", space=url)
    jid = p.create(VideoRequest("a red sneaker", aspect_ratio="9:16"))
    assert _wait(p, jid).state == DONE
    data = p.fetch(jid)
    assert len(data) > 1000 and calls[-1]["prompt"] == "a red sneaker" and (calls[-1]["w"], calls[-1]["h"]) == (448, 768)
    assert calls[-1]["image"] is None


def test_real_client_image_to_video_and_worker_run(local_space, tmp_path):
    url, calls = local_space
    p = HFSpaceProvider("tok", space=url)
    jid = p.create(VideoRequest("slow push in", mode="image", image_path=png(tmp_path)))
    assert _wait(p, jid).state == DONE and p.fetch(jid)[:4] != b""
    assert calls[-1]["image"]                                   # the photo reached the app as a file

    clock, db = Clock(), Database()
    worker = Worker(db, p, LocalStorage(str(tmp_path / "st")), clock=clock)
    job_id = db.create_job(provider="hfspace", model=p.model, mode="text", prompt="x", settings={"aspect_ratio": "16:9"}, now=clock())
    run(worker, db, job_id, clock)
    assert db.get_job(job_id)["status"] == "done"
    assert db.usage_for_job(job_id)[0]["est_cost_usd"] == 0.0


def test_real_client_wrong_endpoint_is_a_clear_error(local_space):
    url, _ = local_space
    with pytest.raises(ProviderError, match="no endpoint '/nope'"):
        HFSpaceProvider("tok", space=url, api_name="/nope").create(VideoRequest("x"))
