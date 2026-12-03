"""LLMWriter: builds the prompts and asks any LLMClient for JSON. If the model returns something
unusable it is asked once more before giving up."""
from __future__ import annotations

import json

from ..edit_ops import VOCABULARY
from .base import Brief, EditContext, LLMClient, LLMError

SCENE_SHAPE = ('{"title": short scene name, "caption": on-screen text of at most 10 words, '
               '"visual_prompt": one sentence describing what we see and how the camera moves, '
               '"duration_s": number of seconds (2 to 10), "photo_index": index of the photo to use or null}')


def _system(brief: Brief) -> str:
    p = brief.preset
    beats = "; ".join(f"{i + 1}. {c} ({v})" for i, (c, v) in enumerate(p.beats))
    photo_rule = (f"The customer supplied {brief.n_photos} photos, numbered 0 to {brief.n_photos - 1}. "
                  "Use each photo in at most one scene, in a sensible order, and set photo_index accordingly."
                  if brief.n_photos else "No photos were supplied: set photo_index to null in every scene.")
    return (f"You write scripts for short {p.label} videos. Tone: {p.tone}. Write in {brief.language}.\n"
            f"Typical story structure (adapt it, do not copy it): {beats}.\n{photo_rule}\n"
            "Reply with JSON only, no commentary.")


def _check_scene(s) -> bool:
    return isinstance(s, dict) and isinstance(s.get("caption"), str) and s["caption"].strip() != ""


class LLMWriter:
    learns_from_errors = True        # a rejected edit plan is sent back to the model once

    def __init__(self, client: LLMClient):
        self.client, self.name, self.model = client, client.name, client.model

    def write_storyboard(self, brief: Brief) -> dict:
        user = (f"Product or story: {brief.description}\n"
                f"Write exactly {brief.n_scenes} scenes totalling about {int(brief.target_s)} seconds.\n"
                f'Return {{"title": string, "scenes": [ {SCENE_SHAPE} ]}}.')
        return self._ask(brief, user, lambda d: isinstance(d.get("scenes"), list) and d["scenes"]
                         and all(_check_scene(s) for s in d["scenes"]))

    def rewrite_scene(self, brief: Brief, scenes: list[dict], index: int, instruction: str = "") -> dict:
        outline = json.dumps([{"i": i, "caption": s["caption"]} for i, s in enumerate(scenes)])
        user = (f"Product or story: {brief.description}\nCurrent scenes: {outline}\n"
                f"Rewrite ONLY scene {index} with a fresh idea that still fits between its neighbours."
                + (f" Extra instruction from the user: {instruction}" if instruction else "")
                + f"\nReturn one JSON object: {SCENE_SHAPE}.")
        return self._ask(brief, user, _check_scene)

    def plan_edit(self, command: str, ctx: EditContext, error: str = "") -> dict:
        system = ("You are the editing assistant inside a video editor. Turn the user's request into edit operations.\n"
                  "Reply with JSON only: {\"reply\": one short friendly sentence, \"operations\": [...]}.\n"
                  "Use ONLY these operations (anything else is rejected):\n" + VOCABULARY + "\n"
                  "Rules: clip and item numbers are 1-based and refer to the timeline after the operations before them in your list. "
                  "Durations are absolute seconds, so work out the new value from the current one. "
                  "Make the smallest change that satisfies the request. Never invent clips that do not exist. "
                  "If the request cannot be done with these operations, return \"operations\": [] and say why in reply.")
        user = f"Current timeline:\n{ctx.summary}\n\nUser request: {command}"
        if error:
            user += f"\n\nYour previous answer was rejected: {error}\nReturn a corrected answer."
        for attempt in range(2):
            try:
                data = self.client.complete_json(system, user)
            except LLMError as exc:
                if not exc.retryable or attempt:
                    raise
                continue
            if isinstance(data.get("operations"), list) and all(isinstance(o, dict) for o in data["operations"]):
                return {"reply": str(data.get("reply") or ""), "operations": data["operations"]}
        raise LLMError("could not get a usable edit plan from the model")

    def _ask(self, brief: Brief, user: str, ok) -> dict:
        system, last = _system(brief), "unusable answer"
        for attempt in range(2):
            try:
                data = self.client.complete_json(system, user)
            except LLMError as exc:
                if not exc.retryable or attempt:
                    raise
                last = str(exc)
                continue
            if ok(data):
                return data
            last = "the model's answer did not have the expected shape"
        raise LLMError(f"could not get a usable storyboard: {last}")
