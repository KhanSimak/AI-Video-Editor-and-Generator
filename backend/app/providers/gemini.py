"""Gemini Omni Flash adapter (Google's current video model in the Gemini API).

Facts this is built on (from Google's docs page for Gemini Omni Flash, checked
2026-11-19):
  * POST https://generativelanguage.googleapis.com/v1beta/interactions
  * auth header `x-goog-api-key`
  * text-to-video:  {"model": ..., "input": "<prompt>"}
  * image-to-video: "input" is a list: an {"type":"image","data":<base64>,"mime_type":...}
    item plus a {"type":"text","text":...} item
  * aspect ratio / resolution go in "response_format"; aspect is "16:9" or "9:16"
  * the docs show NO duration parameter: the model decides the clip length
  * calls are synchronous by default; the finished video comes back as base64 in
    steps[].content[] with type "video"

NOT yet verified against the live API (no key available when this was written):
the exact error JSON, response size limits for inline video, and per-second
pricing for Omni Flash (the price below is an unverified estimate - override it
with CLIPFORGE_GEMINI_USD_PER_SEC). Run scripts/smoke_gemini.py once with a real
key before relying on it.

Because the API call blocks for the whole generation, create() runs it on a
background thread and status()/fetch() read the result. If the process restarts
mid-generation the job is lost and the worker retries it (which may be billed
twice) - acceptable for an MVP, noted for later.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.error
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .base import (
    DONE, FAILED, RUNNING, Capabilities, ProviderError, ProviderStatus, VideoRequest,
    validate_request,
)

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"
DEFAULT_MODEL = "gemini-omni-1.1-flash"
DEFAULT_USD_PER_SEC = 0.10  # UNVERIFIED estimate for 720p; see module docstring
FALLBACK_CLIP_S = 8.0       # planning guess only, used when the real length is unknown
MAX_IMAGE_BYTES = 10 * 1024 * 1024
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}

HttpPost = Callable[[str, dict, dict, float], dict]


def _urllib_post(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read()[:500].decode("utf-8", "replace")
        # 429 and 5xx can succeed on retry; everything else (bad request, blocked prompt,
        # bad key) cannot.
        retryable = exc.code == 429 or exc.code >= 500
        raise ProviderError(f"Gemini API error {exc.code}: {body}", retryable) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"Gemini API unreachable: {exc}", True) from None
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Gemini API returned invalid JSON: {exc}", True) from None


class GeminiOmniProvider:
    name = "gemini"
    capabilities = Capabilities(
        modes=("text", "image"),
        duration_control=False,      # docs show no way to request a length
        typical_clip_s=FALLBACK_CLIP_S,
    )

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, resolution: str = "720p",
                 usd_per_sec: float = DEFAULT_USD_PER_SEC, timeout_s: float = 300.0,
                 http_post: HttpPost = _urllib_post, max_parallel: int = 2):
        if not api_key:
            raise ProviderError("GEMINI_API_KEY is not set", retryable=False)
        self._api_key = api_key
        self.model = model
        self.resolution = resolution
        self.usd_per_sec = usd_per_sec
        self.timeout_s = timeout_s
        self._post = http_post
        self._pool = ThreadPoolExecutor(max_workers=max_parallel)
        self._futures: dict[str, Future] = {}
        self._counter = 0

    @classmethod
    def from_env(cls) -> "GeminiOmniProvider":
        return cls(
            api_key=os.environ.get("GEMINI_API_KEY", ""),
            model=os.environ.get("CLIPFORGE_GEMINI_MODEL", DEFAULT_MODEL),
            resolution=os.environ.get("CLIPFORGE_GEMINI_RESOLUTION", "720p"),
            usd_per_sec=float(os.environ.get("CLIPFORGE_GEMINI_USD_PER_SEC", DEFAULT_USD_PER_SEC)),
        )

    # -- interface -----------------------------------------------------
    def create(self, req: VideoRequest) -> str:
        validate_request(self.capabilities, req)
        payload = self.build_payload(req)  # also validates the image before any network call
        self._counter += 1
        job_id = f"gemini-{self._counter}"
        self._futures[job_id] = self._pool.submit(self._generate, payload)
        return job_id

    def status(self, provider_job_id: str) -> ProviderStatus:
        future = self._future(provider_job_id)
        if not future.done():
            return ProviderStatus(RUNNING)
        exc = future.exception()
        if exc is None:
            return ProviderStatus(DONE)
        if isinstance(exc, ProviderError):
            return ProviderStatus(FAILED, str(exc), exc.retryable)
        return ProviderStatus(FAILED, f"{type(exc).__name__}: {exc}", True)

    def fetch(self, provider_job_id: str) -> bytes:
        data = self._future(provider_job_id).result()
        self._futures.pop(provider_job_id, None)  # free the memory once handed over
        return data

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        return round((seconds if seconds else FALLBACK_CLIP_S) * self.usd_per_sec, 4)

    # -- internals -----------------------------------------------------
    def build_payload(self, req: VideoRequest) -> dict:
        if req.mode == "image":
            path = Path(req.image_path)
            mime = mimetypes.guess_type(path.name)[0]
            if mime not in _IMAGE_TYPES:
                raise ProviderError("image must be JPEG, PNG or WebP", retryable=False)
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise ProviderError(f"cannot read image: {exc}", retryable=False) from None
            if len(raw) > MAX_IMAGE_BYTES:
                raise ProviderError("image larger than 10 MB", retryable=False)
            model_input: object = [
                {"type": "image", "data": base64.b64encode(raw).decode(), "mime_type": mime},
                {"type": "text", "text": req.prompt},
            ]
        else:
            model_input = req.prompt
        return {
            "model": self.model,
            "input": model_input,
            "response_format": {"type": "video", "aspect_ratio": req.aspect_ratio,
                                "resolution": self.resolution},
        }

    def _generate(self, payload: dict) -> bytes:
        headers = {"Content-Type": "application/json", "x-goog-api-key": self._api_key}
        body = self._post(ENDPOINT, headers, payload, self.timeout_s)
        return self._extract_video(body)

    @staticmethod
    def _extract_video(body: dict) -> bytes:
        if body.get("status") not in (None, "completed"):
            raise ProviderError(f"Gemini generation did not complete (status {body.get('status')!r})")
        for step in body.get("steps", []):
            for item in step.get("content", []):
                if item.get("type") == "video" and item.get("data"):
                    try:
                        return base64.b64decode(item["data"], validate=True)
                    except ValueError:
                        raise ProviderError("Gemini returned corrupt video data") from None
        raise ProviderError("Gemini response contained no video (prompt may have been blocked)",
                            retryable=False)

    def _future(self, provider_job_id: str) -> Future:
        try:
            return self._futures[provider_job_id]
        except KeyError:
            raise ProviderError(f"unknown job {provider_job_id}") from None
