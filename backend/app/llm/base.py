"""LLM adapter interface. A *Writer* turns a brief into scenes. Two kinds exist:
MockWriter (free, deterministic) and LLMWriter (prompts + any LLMClient such as Gemini).
Swapping the AI model means writing one small client class with complete_json()."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..presets import Preset


class LLMError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class Brief:
    description: str
    preset: Preset
    n_scenes: int
    target_s: float
    n_photos: int = 0
    language: str = "English"

    @property
    def scene_s(self) -> float:
        return min(10.0, max(2.0, self.target_s / max(1, self.n_scenes)))


@dataclass(frozen=True)
class EditContext:
    """What a command planner is told about the current timeline."""
    timeline: dict
    lengths: list            # seconds each clip plays (None if unknown), same order as timeline["clips"]
    available: list          # seconds each clip could play at most (videos: file length minus trim; photos: None)
    total_s: float | None
    summary: str             # the same facts as plain text, for an LLM prompt


class LLMClient(Protocol):
    name: str
    model: str

    def complete_json(self, system: str, user: str) -> dict: ...


class Writer(Protocol):
    name: str
    model: str

    def write_storyboard(self, brief: Brief) -> dict:
        """-> {"title": str, "scenes": [{"title","caption","visual_prompt","duration_s","photo_index"}]}"""

    def rewrite_scene(self, brief: Brief, scenes: list[dict], index: int, instruction: str = "") -> dict:
        """-> one scene object (same keys) to replace scenes[index]"""

    def plan_edit(self, command: str, ctx: EditContext, error: str = "") -> dict:
        """-> {"reply": str, "operations": [...]}; `error` is why the previous attempt was rejected"""


def plan_scene_count(preset: Preset, target_s: float, n_photos: int, max_scenes: int = 20) -> int:
    """With photos, one scene per photo. Without, enough scenes to fill the target length."""
    if n_photos:
        return min(n_photos, max_scenes)
    return max(3, min(max_scenes, round(target_s / preset.scene_s)))
