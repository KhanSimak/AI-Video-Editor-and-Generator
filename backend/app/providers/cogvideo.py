"""CogVideoX-Flash adapter (Zhipu AI, through the BigModel API). Replaces the Kling video slot.

NOTE (2026-12-10): signing up with Zhipu asked for a payment card, so this is NOT the no-card route. Use hfspace.py for that.

Why this one: CogVideoX-Flash is listed by Zhipu as a free video-generation model (text-to-video and
image-to-video) on the same API key as their paid models; the flagship cogvideox-3 is the paid one.
No card needed to sign up.

Written from Zhipu's published API reference (docs.bigmodel.cn, checked 2026-12-03), NOT yet run
against the live API:
  * base URL  https://open.bigmodel.cn/api               (override: CLIPFORGE_COGVIDEO_BASE_URL)
  * auth      Authorization: Bearer <key>                 (env BIGMODEL_API_KEY)
  * create    POST /paas/v4/videos/generations
              {"model": "cogvideox-flash", "prompt", "image_url", "quality", "with_audio", "size", "fps"}
              -> {"id", "request_id", "task_status": "PROCESSING"}
  * poll      GET  /paas/v4/async-result/{id} -> task_status PROCESSING | SUCCESS | FAIL,
              on success video_result[0].url
  * sizes for this model: 720x480 1024x1024 1280x960 960x1280 1920x1080 1080x1920 2048x1080 3840x2160
  * the request has NO duration field for cogvideox-flash (only cogvideox-3 has one), so the clip
    length is the model's own; image input must be png/jpg/jpeg and 5 MB or less
  * watermark: the platform adds one by default; turning it off needs a signed disclaimer in your
    Zhipu account, so this adapter leaves the default alone

Heads-up: the free flash model is documented on Zhipu's China platform (open.bigmodel.cn, console and
docs in Chinese). Zhipu's international site (api.z.ai) documents only cogvideox-3 as of this check -
if your account is on that site, point CLIPFORGE_COGVIDEO_BASE_URL at it and expect a paid model.

Unverified guesses to check with scripts/smoke_cogvideo.py: the clip length (5 s is a planning guess),
whether a base64 data URI is accepted for image_url, the exact failure JSON, and the free rate limit
(Zhipu does not publish one).
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .base import DONE, FAILED, RUNNING, Capabilities, ProviderError, ProviderStatus, VideoRequest, validate_request

DEFAULT_BASE_URL = "https://open.bigmodel.cn/api"
DEFAULT_MODEL = "cogvideox-flash"
DEFAULT_USD_PER_SEC = 0.0          # the flash model is free; set CLIPFORGE_COGVIDEO_USD_PER_SEC if you switch to a paid one
FALLBACK_CLIP_S = 5.0              # planning guess only, used when the real length is unknown
MAX_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_TYPES = {"image/jpeg", "image/png"}
_SIZES = {"16:9": "1920x1080", "9:16": "1080x1920"}

HttpCall = Callable[[str, str, dict, "dict | None", float], dict]
HttpGetBytes = Callable[[str, dict, float], bytes]


def _http_error(exc: urllib.error.HTTPError) -> ProviderError:
    body = exc.read()[:500].decode("utf-8", "replace")
    if exc.code in (401, 403):
        return ProviderError(f"BigModel rejected the API key (HTTP {exc.code}): {body}", retryable=False)
    retryable = exc.code == 429 or exc.code >= 500
    return ProviderError(f"BigModel API error {exc.code}: {body}", retryable)


def _urllib_call(method: str, url: str, headers: dict, payload: "dict | None", timeout: float) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"BigModel API unreachable: {exc}", True) from None
    except json.JSONDecodeError as exc:
        raise ProviderError(f"BigModel API returned invalid JSON: {exc}", True) from None


def _urllib_get_bytes(url: str, headers: dict, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"could not download the CogVideoX video: {exc}", True) from None


class CogVideoProvider:
    name = "cogvideo"
    capabilities = Capabilities(
        modes=("text", "image"),
        aspect_ratios=("16:9", "9:16"),
        duration_control=False,      # no duration field for cogvideox-flash
        typical_clip_s=FALLBACK_CLIP_S,
    )

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, quality: str = "speed", fps: int = 30,
                 usd_per_sec: float = DEFAULT_USD_PER_SEC, base_url: str = DEFAULT_BASE_URL,
                 timeout_s: float = 60.0,
                 http: HttpCall = _urllib_call, http_get: HttpGetBytes = _urllib_get_bytes):
        if not api_key:
            raise ProviderError("BIGMODEL_API_KEY is not set", retryable=False)
        self._api_key, self.model, self.quality, self.fps = api_key, model, quality, fps
        self.usd_per_sec, self.base_url, self.timeout_s = usd_per_sec, base_url.rstrip("/"), timeout_s
        self._http, self._http_get = http, http_get

    @classmethod
    def from_env(cls) -> "CogVideoProvider":
        return cls(
            api_key=os.environ.get("BIGMODEL_API_KEY", ""),
            model=os.environ.get("CLIPFORGE_COGVIDEO_MODEL", DEFAULT_MODEL),
            quality=os.environ.get("CLIPFORGE_COGVIDEO_QUALITY", "speed"),
            fps=int(os.environ.get("CLIPFORGE_COGVIDEO_FPS", 30)),
            usd_per_sec=float(os.environ.get("CLIPFORGE_COGVIDEO_USD_PER_SEC", DEFAULT_USD_PER_SEC)),
            base_url=os.environ.get("CLIPFORGE_COGVIDEO_BASE_URL", DEFAULT_BASE_URL),
        )

    # -- interface -----------------------------------------------------
    def create(self, req: VideoRequest) -> str:
        validate_request(self.capabilities, req)
        payload = self.build_payload(req)  # also validates the image before any network call
        body = self._call("POST", "/paas/v4/videos/generations", payload)
        task_id = body.get("id")
        if not task_id:
            raise ProviderError("BigModel did not return a task id", retryable=False)
        if body.get("task_status") == "FAIL":
            raise ProviderError("BigModel rejected the request (task_status FAIL)", retryable=False)
        return str(task_id)

    def status(self, provider_job_id: str) -> ProviderStatus:
        task = self._task(provider_job_id)
        state = task.get("task_status")
        if state == "SUCCESS":
            return ProviderStatus(DONE)
        if state == "FAIL":
            return ProviderStatus(FAILED, "CogVideoX could not make the clip (blocked prompt or generation failure)",
                                  retryable=False)
        return ProviderStatus(RUNNING)   # PROCESSING

    def fetch(self, provider_job_id: str) -> bytes:
        task = self._task(provider_job_id)
        if task.get("task_status") != "SUCCESS":
            raise ProviderError("CogVideoX task is not finished", retryable=True)
        urls = [v.get("url") for v in task.get("video_result") or [] if v.get("url")]
        if not urls:
            raise ProviderError("CogVideoX finished but returned no video", retryable=False)
        data = self._http_get(urls[0], {"User-Agent": "clipforge"}, 300.0)
        if len(data) < 1000:
            raise ProviderError("the downloaded CogVideoX video is empty or corrupt")
        return data

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        return round((seconds if seconds else FALLBACK_CLIP_S) * self.usd_per_sec, 4)

    # -- internals -----------------------------------------------------
    def build_payload(self, req: VideoRequest) -> dict:
        payload: dict = {"model": self.model, "prompt": req.prompt, "quality": self.quality,
                         "with_audio": False, "fps": self.fps}
        if req.mode == "image":
            path = Path(req.image_path)
            mime = mimetypes.guess_type(path.name)[0]
            if mime not in _IMAGE_TYPES:
                raise ProviderError("CogVideoX needs a JPG or PNG image", retryable=False)
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise ProviderError(f"cannot read image: {exc}", retryable=False) from None
            if len(raw) > MAX_IMAGE_BYTES:
                raise ProviderError("image larger than 5 MB", retryable=False)
            payload["image_url"] = f"data:{mime};base64,{base64.b64encode(raw).decode()}"
            # no "size": the docs say the output then follows the photo's own shape
        else:
            payload["size"] = _SIZES[req.aspect_ratio]
        return payload

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}"}

    def _call(self, method: str, path: str, payload: "dict | None" = None) -> dict:
        body = self._http(method, self.base_url + path, self._headers(), payload, self.timeout_s)
        err = body.get("error")
        if err and "task_status" not in body:   # a failed TASK is reported by status(), not raised here
            msg = err.get("message") if isinstance(err, dict) else err
            raise ProviderError(f"BigModel error: {msg}", retryable=False)
        return body

    def _task(self, task_id: str) -> dict:
        return self._call("GET", f"/paas/v4/async-result/{task_id}")
