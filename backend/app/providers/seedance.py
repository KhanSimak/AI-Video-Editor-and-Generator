"""Seedance adapter (ByteDance, through BytePlus ModelArk). Replaces the Gemini video slot.

NOTE (2026-12-10): signing up with BytePlus asked for a payment card, so this is NOT the no-card route. Use hfspace.py for that.

Why this one: new BytePlus accounts get a free video quota (listed as 2M video tokens on
seedance-1-0-pro, no card, no stated expiry - "subject to change"). Turn on "Free Tokens Only"
in the console and the service stops instead of billing when the quota runs out.

Written from BytePlus's published docs (docs.byteplus.com/docs/en/modelark/video-generation-tutorial,
checked 2026-12-03), NOT yet run against the live API:
  * base URL  https://ark.ap-southeast.bytepluses.com/api/v3   (override: CLIPFORGE_SEEDANCE_BASE_URL)
  * auth      Authorization: Bearer <key>                      (env ARK_API_KEY)
  * create    POST /contents/generations/tasks
              {"model", "content": [{"type":"text","text"}, {"type":"image_url","image_url":{"url"}}],
               "resolution", "ratio", "duration", "watermark"}      -> {"id": "cgt-..."}
  * poll      GET  /contents/generations/tasks/{id} -> status queued | running | succeeded | failed | expired
              (cancelled is also possible); on success content.video_url
  * seedance-1-0-pro: duration 2-12 s, 24 fps, ratios 16:9 4:3 1:1 3:4 9:16 21:9 (+ "adaptive"
    for image-to-video), resolutions 480p / 720p / 1080p
  * the video URL is kept 24 hours - the worker copies the file to our storage straight away

Unverified guesses to check with scripts/smoke_seedance.py: that the free quota applies to the model
id used here, and that a local image is accepted as a base64 data URI (the docs say "URL or Base64").
Token use for scale: the docs' sample 5 s 1080p clip used 246,840 tokens, so 2M tokens is only a
handful of 1080p clips - use 720p (the default) or 480p to stretch it.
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

DEFAULT_BASE_URL = "https://ark.ap-southeast.bytepluses.com/api/v3"
DEFAULT_MODEL = "seedance-1-0-pro-250528"
DEFAULT_USD_PER_SEC = 0.0        # inside the free quota; set CLIPFORGE_SEEDANCE_USD_PER_SEC once you pay
DEFAULT_DURATION_S = 5
MAX_IMAGE_BYTES = 10 * 1024 * 1024   # docs allow 30 MB per image but cap the whole request at 64 MB
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}

# (method, url, headers, json_payload_or_None, timeout) -> parsed JSON body
HttpCall = Callable[[str, str, dict, "dict | None", float], dict]
HttpGetBytes = Callable[[str, dict, float], bytes]


def _http_error(exc: urllib.error.HTTPError) -> ProviderError:
    body = exc.read()[:500].decode("utf-8", "replace")
    if exc.code in (401, 403):
        return ProviderError(f"BytePlus rejected the API key or the model is not activated (HTTP {exc.code}): {body}",
                             retryable=False)
    retryable = exc.code == 429 or exc.code >= 500
    return ProviderError(f"BytePlus API error {exc.code}: {body}", retryable)


def _urllib_call(method: str, url: str, headers: dict, payload: "dict | None", timeout: float) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"BytePlus API unreachable: {exc}", True) from None
    except json.JSONDecodeError as exc:
        raise ProviderError(f"BytePlus API returned invalid JSON: {exc}", True) from None


def _urllib_get_bytes(url: str, headers: dict, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"could not download the Seedance video: {exc}", True) from None


def clamp_duration(seconds: float | None) -> int:
    """Seedance 1.0 accepts whole seconds from 2 to 12."""
    if seconds is None:
        return DEFAULT_DURATION_S
    return max(2, min(12, round(seconds)))


class SeedanceProvider:
    name = "seedance"
    capabilities = Capabilities(
        modes=("text", "image"),
        aspect_ratios=("16:9", "9:16", "1:1"),
        duration_control=True,
        duration_range_s=(2, 12),
        typical_clip_s=DEFAULT_DURATION_S,
    )

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, resolution: str = "720p",
                 usd_per_sec: float = DEFAULT_USD_PER_SEC, base_url: str = DEFAULT_BASE_URL,
                 timeout_s: float = 60.0, watermark: bool = False,
                 http: HttpCall = _urllib_call, http_get: HttpGetBytes = _urllib_get_bytes):
        if not api_key:
            raise ProviderError("ARK_API_KEY is not set", retryable=False)
        self._api_key, self.model, self.resolution = api_key, model, resolution
        self.usd_per_sec, self.base_url, self.timeout_s = usd_per_sec, base_url.rstrip("/"), timeout_s
        self.watermark = watermark
        self._http, self._http_get = http, http_get

    @classmethod
    def from_env(cls) -> "SeedanceProvider":
        return cls(
            api_key=os.environ.get("ARK_API_KEY", ""),
            model=os.environ.get("CLIPFORGE_SEEDANCE_MODEL", DEFAULT_MODEL),
            resolution=os.environ.get("CLIPFORGE_SEEDANCE_RESOLUTION", "720p"),
            usd_per_sec=float(os.environ.get("CLIPFORGE_SEEDANCE_USD_PER_SEC", DEFAULT_USD_PER_SEC)),
            base_url=os.environ.get("CLIPFORGE_SEEDANCE_BASE_URL", DEFAULT_BASE_URL),
            watermark=os.environ.get("CLIPFORGE_SEEDANCE_WATERMARK", "").lower() in ("1", "true", "yes"),
        )

    # -- interface -----------------------------------------------------
    def create(self, req: VideoRequest) -> str:
        validate_request(self.capabilities, req)
        payload = self.build_payload(req)  # also validates the image before any network call
        body = self._call("POST", "/contents/generations/tasks", payload)
        task_id = body.get("id")
        if not task_id:
            raise ProviderError("BytePlus did not return a task id", retryable=False)
        return str(task_id)

    def status(self, provider_job_id: str) -> ProviderStatus:
        task = self._task(provider_job_id)
        state = task.get("status")
        if state == "succeeded":
            return ProviderStatus(DONE)
        if state in ("failed", "cancelled"):
            err = task.get("error") or {}
            reason = err.get("message") or err.get("code") or "no reason given"
            return ProviderStatus(FAILED, f"Seedance could not make the clip: {reason}", retryable=False)
        if state == "expired":
            return ProviderStatus(FAILED, "Seedance task expired before it finished", retryable=True)
        return ProviderStatus(RUNNING)   # queued | running

    def fetch(self, provider_job_id: str) -> bytes:
        task = self._task(provider_job_id)
        if task.get("status") != "succeeded":
            raise ProviderError("Seedance task is not finished", retryable=True)
        url = (task.get("content") or {}).get("video_url")
        if not url:
            raise ProviderError("Seedance finished but returned no video", retryable=False)
        data = self._http_get(url, {"User-Agent": "clipforge"}, 300.0)
        if len(data) < 1000:
            raise ProviderError("the downloaded Seedance video is empty or corrupt")
        return data

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        secs = seconds if seconds else clamp_duration(req.duration_s)
        return round(secs * self.usd_per_sec, 4)

    # -- internals -----------------------------------------------------
    def build_payload(self, req: VideoRequest) -> dict:
        content: list[dict] = [{"type": "text", "text": req.prompt}]
        ratio = req.aspect_ratio
        if req.mode == "image":
            path = Path(req.image_path)
            mime = mimetypes.guess_type(path.name)[0]
            if mime not in _IMAGE_TYPES:
                raise ProviderError("Seedance needs a JPG, PNG or WebP image", retryable=False)
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise ProviderError(f"cannot read image: {exc}", retryable=False) from None
            if len(raw) > MAX_IMAGE_BYTES:
                raise ProviderError("image larger than 10 MB", retryable=False)
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode()}"}})
            ratio = "adaptive"   # the clip follows the photo
        return {
            "model": self.model,
            "content": content,
            "resolution": self.resolution,
            "ratio": ratio,
            "duration": clamp_duration(req.duration_s),
            "watermark": self.watermark,
        }

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}"}

    def _call(self, method: str, path: str, payload: "dict | None" = None) -> dict:
        body = self._http(method, self.base_url + path, self._headers(), payload, self.timeout_s)
        err = body.get("error")
        # A finished-but-failed TASK also carries an "error" object plus a "status"; that is a task
        # result (status() reports it), not a failed call. Only a body with no status is a call error.
        if err and "status" not in body:
            msg = err.get("message") if isinstance(err, dict) else err
            raise ProviderError(f"BytePlus error: {msg}", retryable=False)
        return body

    def _task(self, task_id: str) -> dict:
        return self._call("GET", f"/contents/generations/tasks/{task_id}")
