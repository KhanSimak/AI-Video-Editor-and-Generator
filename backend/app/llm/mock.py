"""Free, deterministic writer for development, tests and offline demos. It follows the preset's
story structure, so the result looks like a real storyboard even though no AI is involved."""
from __future__ import annotations

import re

from .base import Brief, EditContext


def _words(text: str, n: int) -> str:
    return " ".join(text.split()[:n])


_DANGLING = {"with", "and", "in", "for", "the", "a", "an", "of", "at", "on", "to", "by"}


def _title(text: str, n: int = 7) -> str:
    first = re.split(r"[,.;:]\s|\s[-–—]\s", text.strip())[0]       # stop at the first clause
    words = first.split()[:n]
    while len(words) > 1 and words[-1].lower().strip(".,") in _DANGLING:
        words.pop()
    return " ".join(words).rstrip(".,")


from .mock_edit import plan as _plan_edit


class MockWriter:
    name = "mock"
    model = "mock-writer-1"

    def write_storyboard(self, brief: Brief) -> dict:
        beats = list(brief.preset.beats)
        n = brief.n_scenes
        if n <= len(beats):
            chosen = beats[: n - 1] + [beats[-1]]                    # always finish on the call to action
        else:
            middle = beats[:-1] + [(f"Highlight {k}", "another strong detail") for k in range(1, n - len(beats) + 1)]
            chosen = middle + [beats[-1]]
        scenes = []
        for i, (caption, visual) in enumerate(chosen[:n]):
            scenes.append({
                "title": f"Scene {i + 1}", "caption": caption,
                "visual_prompt": f"{visual}. {_words(brief.description, 24)}",
                "duration_s": round(brief.scene_s, 1),
                "photo_index": i if i < brief.n_photos else None,
            })
        return {"title": _title(brief.description) or brief.preset.label, "scenes": scenes}

    def rewrite_scene(self, brief: Brief, scenes: list[dict], index: int, instruction: str = "") -> dict:
        old = scenes[index]
        alternatives = ["See it for yourself", "Made for moments like this", "Every detail counts", "Imagine the possibilities"]
        caption = next((a for a in alternatives if a != old["caption"]), alternatives[0])
        if index == len(scenes) - 1:
            caption = "Get in touch today" if old["caption"] != "Get in touch today" else "Contact us now"
        visual = old["visual_prompt"].split(" | ")[0]
        if instruction:
            visual = f"{visual} | {instruction}"
        return {"title": old["title"], "caption": caption, "visual_prompt": visual,
                "duration_s": old["duration_s"], "photo_index": old.get("photo_index")}

    def plan_edit(self, command: str, ctx: EditContext, error: str = "") -> dict:
        return _plan_edit(command, ctx)
