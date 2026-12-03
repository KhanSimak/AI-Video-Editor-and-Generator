"""MockProvider: free, offline stand-in for a real video model.

Use it ~95% of the time while building. It "generates" a real playable MP4
(made once with ffmpeg) after a configurable delay, so the whole pipeline can be
tested without spending money.

Failure injection via the prompt, for testing retries:
  "[fail]"  -> the job always reports failed
  "[boom]"  -> create() raises an exception
"""
from __future__ import annotations

import itertools
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from .base import (
    DONE, FAILED, RUNNING, Capabilities, ProviderError, ProviderStatus, VideoRequest,
    validate_request,
)

_SIZES = {"16:9": "640x360", "9:16": "360x640"}


class MockProvider:
    name = "mock"
    model = "mock-1"
    capabilities = Capabilities(modes=("text", "image"), duration_control=True,
                                duration_range_s=(3, 10), typical_clip_s=5)

    def __init__(self, delay_s: float = 3.0, clock: Callable[[], float] = time.time,
                 sample_dir: str | None = None):
        self.delay_s = delay_s
        self.clock = clock
        self._jobs: dict[str, tuple[float, VideoRequest]] = {}
        self._ids = itertools.count(1)
        self._sample_dir = Path(sample_dir or tempfile.gettempdir()) / "clipforge-mock"

    # -- interface -----------------------------------------------------
    def create(self, req: VideoRequest) -> str:
        validate_request(self.capabilities, req)
        if "[boom]" in req.prompt:
            raise ProviderError("simulated provider outage")
        job_id = f"mock-{next(self._ids)}"
        self._jobs[job_id] = (self.clock(), req)
        return job_id

    def status(self, provider_job_id: str) -> ProviderStatus:
        started, req = self._get(provider_job_id)
        if self.clock() - started < self.delay_s:
            return ProviderStatus(RUNNING)
        if "[fail]" in req.prompt:
            return ProviderStatus(FAILED, "simulated generation failure")
        return ProviderStatus(DONE)

    def fetch(self, provider_job_id: str) -> bytes:
        _, req = self._get(provider_job_id)
        return self._sample(req.aspect_ratio, req.duration_s or 5).read_bytes()

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        return 0.0

    # -- internals -----------------------------------------------------
    def _get(self, provider_job_id: str) -> tuple[float, VideoRequest]:
        try:
            return self._jobs[provider_job_id]
        except KeyError:
            raise ProviderError(f"unknown job {provider_job_id}") from None

    def _sample(self, aspect: str, duration_s: int) -> Path:
        self._sample_dir.mkdir(parents=True, exist_ok=True)
        path = self._sample_dir / f"sample-{aspect.replace(':', 'x')}-{duration_s}s.mp4"
        if not path.exists():
            tmp = path.with_suffix(".tmp.mp4")
            cmd = ["ffmpeg", "-y", "-loglevel", "error",
                   "-f", "lavfi", "-i", f"testsrc=size={_SIZES[aspect]}:rate=24:duration={duration_s}",
                   "-pix_fmt", "yuv420p", "-c:v", "libx264", str(tmp)]
            try:
                subprocess.run(cmd, check=True, capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                raise ProviderError(f"could not build sample video: {exc}") from exc
            tmp.replace(path)
        return path
