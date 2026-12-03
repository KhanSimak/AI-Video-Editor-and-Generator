"""Provider registry: the active provider is chosen by one environment variable."""
from __future__ import annotations

import os

from .base import Capabilities, ProviderError, VideoProvider, VideoRequest
from .gemini import GeminiOmniProvider
from .mock import MockProvider

__all__ = ["VideoProvider", "VideoRequest", "Capabilities", "ProviderError", "MockProvider",
           "GeminiOmniProvider", "get_provider"]


def get_provider(name: str | None = None) -> VideoProvider:
    name = (name or os.environ.get("CLIPFORGE_PROVIDER", "mock")).lower()
    if name == "mock":
        return MockProvider()
    if name == "gemini":
        return GeminiOmniProvider.from_env()
    # Later: "kling" -> KlingProvider.
    raise ProviderError(f"provider {name!r} is not available yet")
