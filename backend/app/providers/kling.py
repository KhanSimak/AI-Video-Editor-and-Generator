"""Kling video adapter (text-to-video and image-to-video through Kling's official API).

Written from Kling's published API docs (kling.ai/document-api), NOT yet run against the live API:
  * base URL  https://api-singapore.klingai.com   (override: CLIPFORGE_KLING_BASE_URL)
  * auth      Authorization: Bearer <API key>      (env KLING_API_KEY; the key is shown once in the Kling console)
  * create    POST /text-to-video/{model}   body {"prompt", "settings": {"duration": 5|10, "resolution",
              "aspect_ratio", "audio"}}
              POST /image-to-video/{model}  body {"contents": [{"type":"prompt","text"},
              {"type":"first_frame","url": <image>}], "settings": {...}}
              response {"code": 0, "data": {"id": ..., "status": ...}}
  * poll      GET /tasks?task_ids=<id>  -> data[0].status in submitted | processing | succeeded | failed,
              data[0].outputs[] with type "video" and a "url" (kept 30 days)
  * duration  only 5 or 10 seconds can be requested; this adapter snaps to the nearest
  * image-to-video has no aspect-ratio setting (the output follows the photo); text-to-video accepts 16:9, 9:16, 1:1

Unverified guesses to check with scripts/smoke_kling.py: the image is sent as plain base64 (the docs say
"URL or Base64" without naming a prefix rule); the default model path "kling-2.6"; whether downloading the
result URL needs extra headers; the price ($0.042/s at 720p with audio off is from Kling's pricing page,
override with CLIPFORGE_KLING_USD_PER_SEC). Failed tasks are NOT retried automatically (a retry could be billed twice).
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from .base import DONE, FAILED, RUNNING, Capabilities, ProviderError, ProviderStatus, VideoRequest, validate_request

DEFAULT_BASE_URL = "https://api-singapore.klingai.com"
DEFAULT_MODEL = "kling-2.6"
DEFAULT_USD_PER_SEC = 0.042      # Kling 2.6, 720p, no native audio (Kling pricing page)
MAX_IMAGE_BYTES = 50 * 1024 * 1024
_IMAGE_TYPES = {"image/jpeg", "image/png"}      # Kling image-to-video accepts jpg/jpeg/png only

# (method, url, headers, json_payload_or_None, timeout) -> parsed JSON body
HttpCall = Callable[[str, str, dict, "dict | None", float], dict]
HttpGetBytes = Callable[[str, dict, float], bytes]


def _http_error(exc: urllib.error.HTTPError) -> ProviderError:
    body = exc.read()[:500].decode("utf-8", "replace")
    if exc.code in (401, 403):
        return ProviderError(f"Kling rejected the API key (HTTP {exc.code}): {body}", retryable=False)
    retryable = exc.code == 429 or exc.code >= 500
    return ProviderError(f"Kling API error {exc.code}: {body}", retryable)


def _urllib_call(method: str, url: str, headers: dict, payload: "dict | None", timeout: float) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"Kling API unreachable: {exc}", True) from None
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Kling API returned invalid JSON: {exc}", True) from None


def _urllib_get_bytes(url: str, headers: dict, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"could not download the Kling video: {exc}", True) from None


def snap_duration(seconds: float | None) -> int:
    """Kling only offers 5 s or 10 s clips."""
    return 10 if seconds is not None and seconds > 7.5 else 5


class KlingProvider:
    name = "kling"
    capabilities = Capabilities(
        modes=("text", "image"),
        aspect_ratios=("16:9", "9:16", "1:1"),
        duration_control=True,
        duration_range_s=(5, 10),
        typical_clip_s=5,
    )

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, resolution: str = "720p",
                 usd_per_sec: float = DEFAULT_USD_PER_SEC, base_url: str = DEFAULT_BASE_URL, timeout_s: float = 60.0,
                 http: HttpCall = _urllib_call, http_get: HttpGetBytes = _urllib_get_bytes):
        if not api_key:
            raise ProviderError("KLING_API_KEY is not set", retryable=False)
        self._api_key, self.model, self.resolution = api_key, model, resolution
        self.usd_per_sec, self.base_url, self.timeout_s = usd_per_sec, base_url.rstrip("/"), timeout_s
        self._http, self._http_get = http, http_get
        self._lengths: dict[str, int] = {}

    @classmethod
    def from_env(cls) -> "KlingProvider":
        return cls(
            api_key=os.environ.get("KLING_API_KEY", ""),
            model=os.environ.get("CLIPFORGE_KLING_MODEL", DEFAULT_MODEL),
            resolution=os.environ.get("CLIPFORGE_KLING_RESOLUTION", "720p"),
            usd_per_sec=float(os.environ.get("CLIPFORGE_KLING_USD_PER_SEC", DEFAULT_USD_PER_SEC)),
            base_url=os.environ.get("CLIPFORGE_KLING_BASE_URL", DEFAULT_BASE_URL),
        )

    # -- interface -----------------------------------------------------
    def create(self, req: VideoRequest) -> str:
        validate_request(self.capabilities, req)
        path, payload = self.build_request(req)
        body = self._call("POST", path, payload)
        task_id = (body.get("data") or {}).get("id")
        if not task_id:
            raise ProviderError("Kling did not return a task id", retryable=False)
        self._lengths[task_id] = payload["settings"]["duration"]
        return str(task_id)

    def status(self, provider_job_id: str) -> ProviderStatus:
        task = self._task(provider_job_id)
        state = task.get("status")
        if state == "succeeded":
            return ProviderStatus(DONE)
        if state == "failed":
            return ProviderStatus(FAILED, f"Kling could not make the clip: {task.get('message') or 'no reason given'}", retryable=False)
        return ProviderStatus(RUNNING)

    def fetch(self, provider_job_id: str) -> bytes:
        task = self._task(provider_job_id)
        if task.get("status") != "succeeded":
            raise ProviderError("Kling task is not finished", retryable=True)
        urls = [o.get("url") for o in task.get("outputs") or [] if o.get("type") == "video" and o.get("url")]
        if not urls:
            raise ProviderError("Kling finished but returned no video", retryable=False)
        data = self._http_get(urls[0], {"User-Agent": "clipforge"}, 300.0)
        if len(data) < 1000:
            raise ProviderError("the downloaded Kling video is empty or corrupt")
        self._lengths.pop(provider_job_id, None)
        return data

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        secs = seconds if seconds else snap_duration(req.duration_s)
        return round(secs * self.usd_per_sec, 4)

    # -- internals -----------------------------------------------------
    def build_request(self, req: VideoRequest) -> tuple[str, dict]:
        settings = {"duration": snap_duration(req.duration_s), "resolution": self.resolution, "audio": "off"}
        if req.mode == "image":
            path = Path(req.image_path)
            mime = mimetypes.guess_type(path.name)[0]
            if mime not in _IMAGE_TYPES:
                raise ProviderError("Kling needs a JPG or PNG image (WebP is not supported)", retryable=False)
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise ProviderError(f"cannot read image: {exc}", retryable=False) from None
            if len(raw) > MAX_IMAGE_BYTES:
                raise ProviderError("image larger than 50 MB", retryable=False)
            contents = [{"type": "prompt", "text": req.prompt},
                        {"type": "first_frame", "url": base64.b64encode(raw).decode()}]
            return f"/image-to-video/{self.model}", {"contents": contents, "settings": settings}
        settings["aspect_ratio"] = req.aspect_ratio
        return f"/text-to-video/{self.model}", {"prompt": req.prompt, "settings": settings}

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}"}

    def _call(self, method: str, path: str, payload: "dict | None" = None) -> dict:
        body = self._http(method, self.base_url + path, self._headers(), payload, self.timeout_s)
        if body.get("code") not in (0, None):
            raise ProviderError(f"Kling error {body.get('code')}: {body.get('message')}", retryable=False)
        return body

    def _task(self, task_id: str) -> dict:
        body = self._call("GET", "/tasks?" + urllib.parse.urlencode({"task_ids": task_id}))
        for task in body.get("data") or []:
            if task.get("id") == task_id:
                return task
        raise ProviderError(f"Kling has no task {task_id}", retryable=True)
