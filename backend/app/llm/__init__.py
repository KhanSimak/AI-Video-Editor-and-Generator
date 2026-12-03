"""Pick the writer: CLIPFORGE_LLM=mock (default) or gemini."""
import os

from .base import Brief, LLMError, Writer, plan_scene_count
from .gemini import GeminiClient
from .mock import MockWriter
from .writer import LLMWriter

__all__ = ["Brief", "LLMError", "Writer", "plan_scene_count", "GeminiClient", "MockWriter", "LLMWriter", "get_writer"]


def get_writer(name: str | None = None) -> Writer:
    name = (name or os.environ.get("CLIPFORGE_LLM", "mock")).lower()
    if name == "mock":
        return MockWriter()
    if name == "gemini":
        return LLMWriter(GeminiClient.from_env())
    raise ValueError(f"unknown LLM {name!r}; use 'mock' or 'gemini'")
