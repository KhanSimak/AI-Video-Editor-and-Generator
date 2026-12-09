"""Free video through a Hugging Face Space (or any Gradio app). No credit card, no paid plan.

How it is free: public Hugging Face "ZeroGPU" Spaces run open video models (LTX-Video, Wan) on
shared GPUs. A free Hugging Face account gets about 5 GPU-minutes per day (the docs say 5; anonymous
use gets less), billed against the account whose token you use. That is a handful of short clips a
day, not unlimited. When the quota is gone the clip fails with a clear message and works again about
24 hours after you first used the GPU.

Unlimited alternative, same adapter: run the open model yourself (a free Google Colab or Kaggle GPU, or
your own graphics card) behind Gradio and put its public link in CLIPFORGE_HF_SPACE.

Every Space has different input names, so this adapter READS the Space's own API description at run time
(gradio_client `view_api`), finds the prompt and the optional image input, fills the rest with the Space's
defaults and sets width/height from the aspect ratio when the Space has them. If it cannot work out a Space,
run `python scripts/smoke_hfspace.py --info` to see what the Space expects and set CLIPFORGE_HF_API_NAME /
CLIPFORGE_HF_EXTRA (a JSON object of fixed inputs, e.g. {"duration": 5}).

Checked mechanics: the discovery, call, polling and download logic was exercised against a real local Gradio
app with the real gradio_client. NOT checked: any specific Hugging Face Space, which can change, queue or
disappear.

  * HF_TOKEN                      free token (huggingface.co/settings/tokens, "Read" is enough)
  * CLIPFORGE_HF_SPACE            Space id "owner/name" or a full URL (default Lightricks/LTX-2-3)
  * CLIPFORGE_HF_API_NAME         optional endpoint, e.g. /generate_video (default: auto-detect)
  * CLIPFORGE_HF_EXTRA            optional JSON of fixed inputs, overrides everything else
  * CLIPFORGE_HF_SIZE_16_9 ...    not needed; sizes are small on purpose to save GPU minutes
Jobs live in this process's memory: if the server restarts mid-clip, that clip is reported lost and can be retried.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Callable

from .base import DONE, FAILED, RUNNING, Capabilities, ProviderError, ProviderStatus, VideoRequest, validate_request

DEFAULT_SPACE = "Lightricks/LTX-2-3"
DEFAULT_CLIP_S = 5.0                         # planning guess; the real length is measured from the file
# Small on purpose: ZeroGPU minutes are the scarce thing. Multiples of 64, which LTX-style models require.
_SIZES = {"16:9": (768, 448), "9:16": (448, 768), "1:1": (512, 512)}
_MEDIA = {"image", "video", "audio", "file", "imageeditor"}
_VIDEO_EXT = {".mp4", ".webm", ".mov", ".mkv"}
_QUOTA_WORDS = ("quota", "zerogpu", "gpu limit", "exceeded your")
_BUSY_WORDS = ("queue is full", "too many", "busy", "timeout", "timed out", "temporarily", "503", "502")

ClientFactory = Callable[[], Any]


def _is_quota(msg: str) -> bool:
    m = msg.lower()
    return any(w in m for w in _QUOTA_WORDS)


def _default_client_factory(space: str, token: str) -> ClientFactory:
    def make():
        try:
            from gradio_client import Client
        except ImportError:
            raise ProviderError("gradio_client is not installed. Run: pip install gradio_client", retryable=False) from None
        try:
            try:
                return Client(space, token=token or None, verbose=False)
            except TypeError:                                    # older gradio_client calls it hf_token
                return Client(space, hf_token=token or None, verbose=False)
        except ProviderError:
            raise
        except Exception as exc:                                 # network, wrong space id, sleeping Space...
            raise ProviderError(f"could not open Space {space!r}: {exc}", retryable=True) from None
    return make


class HFSpaceProvider:
    name = "hfspace"
    capabilities = Capabilities(
        modes=("text", "image"),
        aspect_ratios=("16:9", "9:16", "1:1"),
        duration_control=False,      # the Space's own default length; set {"duration": N} in CLIPFORGE_HF_EXTRA to change it
        typical_clip_s=DEFAULT_CLIP_S,
    )

    def __init__(self, token: str, space: str = DEFAULT_SPACE, api_name: str = "", extra: "dict | None" = None,
                 usd_per_sec: float = 0.0, client_factory: "ClientFactory | None" = None):
        if client_factory is None and not token:
            raise ProviderError("HF_TOKEN is not set. Create a free token at huggingface.co/settings/tokens "
                                "(no card needed); it is what gives you the daily free GPU minutes", retryable=False)
        self.model, self.space, self.api_name = space, space, api_name
        self.extra, self.usd_per_sec = dict(extra or {}), usd_per_sec
        self._make_client = client_factory or _default_client_factory(space, token)
        self._client: Any = None
        self._plan_cache: "tuple[str, list[dict]] | None" = None
        self._jobs: dict[str, Any] = {}
        self._results: dict[str, Any] = {}

    @classmethod
    def from_env(cls) -> "HFSpaceProvider":
        raw = os.environ.get("CLIPFORGE_HF_EXTRA", "").strip()
        try:
            extra = json.loads(raw) if raw else {}
            if not isinstance(extra, dict):
                raise ValueError("must be a JSON object")
        except ValueError as exc:
            raise ProviderError(f"CLIPFORGE_HF_EXTRA is not valid JSON ({exc})", retryable=False) from None
        return cls(
            token=os.environ.get("HF_TOKEN", ""),
            space=os.environ.get("CLIPFORGE_HF_SPACE", DEFAULT_SPACE),
            api_name=os.environ.get("CLIPFORGE_HF_API_NAME", ""),
            extra=extra,
            usd_per_sec=float(os.environ.get("CLIPFORGE_HF_USD_PER_SEC", 0)),
        )

    # -- interface -----------------------------------------------------
    def create(self, req: VideoRequest) -> str:
        validate_request(self.capabilities, req)
        client = self._get_client()
        api_name, params = self._plan(client)
        kwargs = self.build_kwargs(req, params)
        try:
            job = client.submit(api_name=api_name, **kwargs)
        except Exception as exc:
            raise self._as_error(exc) from None
        job_id = uuid.uuid4().hex
        self._jobs[job_id] = job
        return job_id

    def status(self, provider_job_id: str) -> ProviderStatus:
        job = self._jobs.get(provider_job_id)
        if job is None:
            return ProviderStatus(FAILED, "the clip was lost when the server restarted", retryable=True)
        if not job.done():
            return ProviderStatus(RUNNING)
        try:
            self._results[provider_job_id] = job.result(timeout=5)
        except Exception as exc:
            err = self._as_error(exc)
            return ProviderStatus(FAILED, str(err), retryable=err.retryable)
        return ProviderStatus(DONE)

    def fetch(self, provider_job_id: str) -> bytes:
        if provider_job_id not in self._results:
            raise ProviderError("the clip is not finished", retryable=True)
        path = _find_video(self._results[provider_job_id])
        if path is None:
            raise ProviderError("the Space finished but returned no video file", retryable=False)
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            raise ProviderError(f"could not read the downloaded video: {exc}", retryable=True) from None
        if len(data) < 1000:
            raise ProviderError("the downloaded video is empty or corrupt")
        return data

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        return round((seconds if seconds else DEFAULT_CLIP_S) * self.usd_per_sec, 4)

    # -- internals -----------------------------------------------------
    def _get_client(self) -> Any:
        if self._client is None:
            self._client = self._make_client()
        return self._client

    def describe(self) -> dict:
        """Raw endpoint description, used by scripts/smoke_hfspace.py --info."""
        return self._get_client().view_api(return_format="dict")

    def _plan(self, client: Any) -> "tuple[str, list[dict]]":
        if self._plan_cache:
            return self._plan_cache
        try:
            info = client.view_api(return_format="dict")
        except Exception as exc:
            raise self._as_error(exc) from None
        endpoints = (info or {}).get("named_endpoints") or {}
        if self.api_name:
            name = self.api_name if self.api_name.startswith("/") else "/" + self.api_name
            if name not in endpoints:
                raise ProviderError(f"Space {self.space!r} has no endpoint {name!r}; it has: {', '.join(endpoints) or 'none'}",
                                    retryable=False)
        else:
            name = next((n for n, e in endpoints.items() if _find_param(e.get("parameters", []), "prompt")), "")
            if not name:
                raise ProviderError(f"could not find a video endpoint with a prompt input in Space {self.space!r}. "
                                    "Run: python scripts/smoke_hfspace.py --info", retryable=False)
        self._plan_cache = (name, endpoints[name].get("parameters", []))
        return self._plan_cache

    def build_kwargs(self, req: VideoRequest, params: list[dict]) -> dict:
        by_name = {p["parameter_name"]: p for p in params}
        prompt = _find_param(params, "prompt")
        if not prompt:
            raise ProviderError("this Space has no prompt input", retryable=False)
        kwargs: dict[str, Any] = {prompt: req.prompt}
        image = _image_param(params)
        if req.mode == "image":
            if not image:
                raise ProviderError("this Space cannot animate a photo (no image input); pick a different Space "
                                    "or use text mode", retryable=False)
            try:
                from gradio_client import handle_file
            except ImportError:
                raise ProviderError("gradio_client is not installed. Run: pip install gradio_client", retryable=False) from None
            if not Path(req.image_path).is_file():
                raise ProviderError("cannot read the photo", retryable=False)
            kwargs[image] = handle_file(req.image_path)
        w, h = _SIZES[req.aspect_ratio]
        if "width" in by_name and "height" in by_name:
            kwargs["width"], kwargs["height"] = w, h
        kwargs.update({k: v for k, v in self.extra.items() if k in by_name})   # your fixed inputs win
        missing = []
        for p in params:                                      # inputs we did not fill and the Space has no default for
            n = p["parameter_name"]
            if n in kwargs or p.get("parameter_has_default"):
                continue
            if str(p.get("component", "")).lower() in _MEDIA:
                kwargs[n] = None                              # an optional image/audio box is reported as "required"
            else:
                missing.append(n)
        if missing:
            raise ProviderError(f"this Space needs more inputs: {', '.join(missing)}. Set them in CLIPFORGE_HF_EXTRA, "
                                'e.g. {"%s": ...}' % missing[0], retryable=False)
        return kwargs

    @staticmethod
    def _as_error(exc: Exception) -> ProviderError:
        msg = str(exc) or exc.__class__.__name__
        if _is_quota(msg):
            return ProviderError("Your free Hugging Face GPU quota for today is used up. It resets about 24 hours "
                                 "after you first used it. Try again later, or point CLIPFORGE_HF_SPACE at your own "
                                 "Colab/GPU server.", retryable=False)
        low = msg.lower()
        if any(w in low for w in _BUSY_WORDS):
            return ProviderError(f"the Space is busy or unreachable: {msg[:200]}", retryable=True)
        return ProviderError(f"Space error: {msg[:300]}", retryable=False)


def _find_param(params: list[dict], word: str) -> str:
    """Name of the input meant for `word` (prompt), ignoring 'negative_prompt'."""
    for p in params:
        n = p.get("parameter_name", "")
        if word in n.lower() and "negative" not in n.lower() and str(p.get("component", "")).lower() in ("textbox", "textarea", ""):
            return n
    return ""


def _image_param(params: list[dict]) -> str:
    for p in params:
        if str(p.get("component", "")).lower() in ("image", "imageeditor") and "mask" not in p["parameter_name"].lower():
            return p["parameter_name"]
    return ""


def _find_video(result: Any) -> "str | None":
    """The path of the first video file in whatever the Space returned (str, dict, list or tuple)."""
    if isinstance(result, str):
        return result if Path(result).suffix.lower() in _VIDEO_EXT and Path(result).exists() else None
    if isinstance(result, dict):
        for key in ("video", "path", "value", "name"):
            if key in result and (found := _find_video(result[key])):
                return found
        return None
    if isinstance(result, (list, tuple)):
        for item in result:
            if found := _find_video(item):
                return found
    return None
