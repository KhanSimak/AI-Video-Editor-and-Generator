"""Provider registry: the active provider is chosen by one environment variable."""
from __future__ import annotations

import os

from .base import Capabilities, ProviderError, VideoProvider, VideoRequest
from .cogvideo import CogVideoProvider
from .gemini import GeminiOmniProvider
from .hfspace import HFSpaceProvider
from .kling import KlingProvider
from .mock import MockProvider
from .seedance import SeedanceProvider

__all__ = ["VideoProvider", "VideoRequest", "Capabilities", "ProviderError", "MockProvider",
           "GeminiOmniProvider", "KlingProvider", "SeedanceProvider", "CogVideoProvider", "HFSpaceProvider", "get_provider"]


def get_provider(name: str | None = None) -> VideoProvider:
    name = (name or os.environ.get("CLIPFORGE_PROVIDER", "mock")).lower()
    if name == "mock":
        return MockProvider()
    if name == "gemini":
        return GeminiOmniProvider.from_env()
    if name == "kling":
        return KlingProvider.from_env()
    if name == "seedance":
        return SeedanceProvider.from_env()
    if name == "cogvideo":
        return CogVideoProvider.from_env()
    if name == "hfspace":
        return HFSpaceProvider.from_env()
    raise ProviderError(f"provider {name!r} is not available yet")
