"""The one interface every video model must implement.

The rest of the app only ever talks to a VideoProvider, never to a specific
model. Swapping Gemini, Kling, a mock or a local model = one new adapter file.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# Provider-side job states (the jobs table has its own queued/running/done/failed).
RUNNING = "running"
DONE = "done"
FAILED = "failed"

ASPECT_RATIOS = ("16:9", "9:16")


class ProviderError(Exception):
    """Raised by an adapter when a request is invalid or the provider call fails.

    retryable=False means retrying cannot help (bad request, blocked prompt, bad
    key), so the worker fails the job at once instead of burning 3 attempts.
    """

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class VideoRequest:
    prompt: str
    mode: str = "text"  # "text" | "image" | "remix" (image/remix arrive in later phases)
    image_path: str | None = None
    aspect_ratio: str = "9:16"
    duration_s: int | None = None  # only honoured if the provider has duration_control


@dataclass(frozen=True)
class ProviderStatus:
    state: str  # RUNNING | DONE | FAILED
    error: str | None = None
    retryable: bool = True


@dataclass(frozen=True)
class Capabilities:
    """What a provider can do. The app reads this instead of hard-coding model limits."""
    modes: tuple[str, ...] = ("text",)
    aspect_ratios: tuple[str, ...] = ASPECT_RATIOS
    duration_control: bool = False            # can the caller pick the clip length?
    duration_range_s: tuple[int, int] | None = None  # allowed values if controllable
    typical_clip_s: float | None = None       # rough planning figure when not controllable


def validate_request(caps: Capabilities, req: VideoRequest) -> None:
    """Reject a request the provider cannot honour (never retryable)."""
    if req.mode not in caps.modes:
        raise ProviderError(f"mode {req.mode!r} not supported (use {caps.modes})", retryable=False)
    if req.aspect_ratio not in caps.aspect_ratios:
        raise ProviderError(f"unsupported aspect ratio {req.aspect_ratio!r}", retryable=False)
    if req.mode == "image" and not req.image_path:
        raise ProviderError("image mode needs an image", retryable=False)
    if req.duration_s is not None:
        if not caps.duration_control:
            raise ProviderError("this provider does not let you choose clip duration",
                                retryable=False)
        lo, hi = caps.duration_range_s
        if not lo <= req.duration_s <= hi:
            raise ProviderError(f"duration must be {lo} to {hi} seconds", retryable=False)


class VideoProvider(Protocol):
    name: str
    model: str
    capabilities: Capabilities

    def create(self, req: VideoRequest) -> str:
        """Start a generation and return the provider's own job id."""

    def status(self, provider_job_id: str) -> ProviderStatus:
        """Report running / done / failed for a job started with create()."""

    def fetch(self, provider_job_id: str) -> bytes:
        """Download the finished MP4 bytes."""

    def estimate_cost(self, req: VideoRequest, seconds: float | None = None) -> float:
        """Estimated cost in USD. `seconds` = real length of the finished clip when known
        (measured after download); otherwise the provider's own best guess."""
