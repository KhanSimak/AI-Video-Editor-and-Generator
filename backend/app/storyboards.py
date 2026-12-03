"""Storyboard service: the use-cases behind the 'Create' flow. Framework-free, so it is fully
unit-tested without FastAPI; routes.py exposes it over HTTP.
"""
from __future__ import annotations

import time
import uuid
from typing import Callable

from .budget import BudgetExceeded, check_budget
from .db import Database
from .llm import Brief, LLMError, Writer, plan_scene_count
from .presets import PRESETS, Preset, get_preset
from .providers import ProviderError, VideoProvider, VideoRequest
from .providers.base import validate_request
from .storage import LocalStorage
from .storyboard import (
    MAX_SCENES, StoryboardError, clean_scene, clean_scenes, new_scene_id, storyboard_to_timeline,
    total_duration,
)

ASPECTS = ("16:9", "9:16", "1:1", "4:5")


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class StoryboardService:
    def __init__(self, db: Database, storage: LocalStorage, writer: Writer, provider: VideoProvider,
                 clock: Callable[[], float] = time.time):
        self.db, self.storage, self.writer, self.provider, self.clock = db, storage, writer, provider, clock

    # -- reading ----------------------------------------------------------
    def presets(self) -> list[dict]:
        return [{"key": p.key, "label": p.label, "blurb": p.blurb, "aspect_ratio": p.aspect_ratio,
                 "scene_s": p.scene_s} for p in PRESETS.values()]

    def list(self) -> list[dict]:
        return [{"id": s["id"], "title": s["title"], "preset": s["preset"], "scenes": len(s["scenes"]),
                 "total_s": total_duration(s["scenes"])} for s in self.db.list_storyboards()]

    def get(self, sb_id: str) -> dict:
        return self._view(self._load(sb_id))

    # -- creating ---------------------------------------------------------
    def create(self, body: dict) -> dict:
        description = str(body.get("description") or "").strip()
        if not description:
            raise ServiceError("describe your video: description is required")
        if len(description) > 2000:
            raise ServiceError("the description is too long (2000 characters at most)")
        preset = self._preset(body.get("preset") or "marketing")
        try:        # no length asked for: with photos use the preset's own pace, otherwise 30 s
            target = float(body.get("target_s") or (len(body.get("photo_asset_ids") or []) * preset.scene_s or 30))
        except (TypeError, ValueError):
            raise ServiceError("target_s must be a number of seconds") from None
        target = min(170.0, max(10.0, target))
        aspect = body.get("aspect_ratio") or preset.aspect_ratio
        if aspect not in ASPECTS:
            raise ServiceError(f"aspect_ratio must be one of {list(ASPECTS)}")
        photos = [self._photo_key(a) for a in (body.get("photo_asset_ids") or [])]
        mode = body.get("mode") or "standard"
        if mode not in ("standard", "ai"):
            raise ServiceError("mode must be 'standard' or 'ai'")
        brief = Brief(description, preset, plan_scene_count(preset, target, len(photos), MAX_SCENES), target, len(photos))
        raw = self._write(lambda: self.writer.write_storyboard(brief))
        try:
            scenes = clean_scenes(raw.get("scenes"), photos, brief.scene_s)
        except StoryboardError as exc:
            raise ServiceError(str(exc)) from None
        sb = {"id": uuid.uuid4().hex, "title": str(raw.get("title") or preset.label).strip()[:80],
              "preset": preset.key, "description": description, "aspect_ratio": aspect, "mode": mode,
              "target_s": target, "photos": photos, "scenes": scenes,
              "writer": {"name": self.writer.name, "model": self.writer.model}}
        self._save(sb)
        return self._view(sb)

    # -- editing ----------------------------------------------------------
    def patch(self, sb_id: str, body: dict) -> dict:
        sb = self._load(sb_id)
        if "title" in body:
            sb["title"] = str(body["title"]).strip()[:80]
        if "aspect_ratio" in body:
            if body["aspect_ratio"] not in ASPECTS:
                raise ServiceError(f"aspect_ratio must be one of {list(ASPECTS)}")
            sb["aspect_ratio"] = body["aspect_ratio"]
        if "mode" in body:
            if body["mode"] not in ("standard", "ai"):
                raise ServiceError("mode must be 'standard' or 'ai'")
            sb["mode"] = body["mode"]
        self._save(sb)
        return self._view(sb)

    def add_scene(self, sb_id: str, body: dict) -> dict:
        sb = self._load(sb_id)
        if len(sb["scenes"]) >= MAX_SCENES:
            raise ServiceError(f"at most {MAX_SCENES} scenes")
        scene = clean_scene({"title": "New scene", "caption": "New scene", "visual_prompt": "describe the shot"},
                            sb["photos"], self._preset(sb["preset"]).scene_s)
        after = body.get("after_id")
        pos = self._index(sb, after) + 1 if after else len(sb["scenes"])
        sb["scenes"].insert(pos, scene)
        self._save(sb)
        return self._view(sb)

    def patch_scene(self, sb_id: str, scene_id: str, body: dict) -> dict:
        sb = self._load(sb_id)
        scene = sb["scenes"][self._index(sb, scene_id)]
        merged = dict(scene)
        for key in ("title", "caption", "visual_prompt", "duration_s"):
            if key in body:
                merged[key] = body[key]
        if "photo_asset_id" in body:
            merged["photo"] = self._photo_key(body["photo_asset_id"]) if body["photo_asset_id"] else None
            merged["job_id"] = None
            if merged["photo"] and merged["photo"] not in sb["photos"]:
                sb["photos"].append(merged["photo"])
        if merged["visual_prompt"] != scene["visual_prompt"] or merged["photo"] != scene["photo"]:
            merged["job_id"] = None                      # the old AI clip no longer matches the scene
        try:
            sb["scenes"][self._index(sb, scene_id)] = clean_scene(merged, sb["photos"], scene["duration_s"])
        except StoryboardError as exc:
            raise ServiceError(str(exc)) from None
        self._save(sb)
        return self._view(sb)

    def delete_scene(self, sb_id: str, scene_id: str) -> dict:
        sb = self._load(sb_id)
        if len(sb["scenes"]) == 1:
            raise ServiceError("a storyboard needs at least one scene")
        del sb["scenes"][self._index(sb, scene_id)]
        self._save(sb)
        return self._view(sb)

    def move_scene(self, sb_id: str, scene_id: str, body: dict) -> dict:
        sb = self._load(sb_id)
        to = body.get("to_index")
        if not isinstance(to, int) or isinstance(to, bool) or not 0 <= to < len(sb["scenes"]):
            raise ServiceError(f"to_index must be a whole number from 0 to {len(sb['scenes']) - 1}")
        sb["scenes"].insert(to, sb["scenes"].pop(self._index(sb, scene_id)))
        self._save(sb)
        return self._view(sb)

    def regenerate_scene(self, sb_id: str, scene_id: str, body: dict) -> dict:
        sb = self._load(sb_id)
        i = self._index(sb, scene_id)
        old, brief = sb["scenes"][i], self._brief(sb)
        raw = self._write(lambda: self.writer.rewrite_scene(brief, sb["scenes"], i, str(body.get("instruction") or "")[:300]))
        try:
            new = clean_scene({**raw, "id": old["id"], "photo": old["photo"], "job_id": None,
                               "duration_s": raw.get("duration_s") or old["duration_s"]}, sb["photos"], old["duration_s"])
        except StoryboardError as exc:
            raise ServiceError(str(exc)) from None
        new["duration_s"] = old["duration_s"]
        sb["scenes"][i] = new
        self._save(sb)
        return self._view(sb)

    # -- AI clips and the final timeline ------------------------------------
    def generate_clips(self, sb_id: str) -> dict:
        """AI mode: one provider job per scene that has no clip yet (photo scenes use image-to-video)."""
        sb = self._load(sb_id)
        todo = [s for s in sb["scenes"] if not self._has_live_job(s)]
        requests = []
        for scene in todo:                                       # validate everything first: all or nothing
            requests.append((scene, self._video_request(sb, scene)))
        try:                                                      # public demos: refuse before spending anything
            check_budget(self.db, sum(self.provider.estimate_cost(req) for _, req in requests), self.clock())
        except BudgetExceeded as exc:
            raise ServiceError(str(exc), 402) from None
        for scene, req in requests:
            settings = {"aspect_ratio": req.aspect_ratio}
            if req.duration_s is not None:
                settings["duration_s"] = req.duration_s
            if req.image_path:
                settings["image_path"] = req.image_path
            scene["job_id"] = self.db.create_job(provider=self.provider.name, model=self.provider.model,
                                                 mode=req.mode, prompt=req.prompt, settings=settings,
                                                 now=self.clock())
        sb["mode"] = "ai"
        self._save(sb)
        return {**self._view(sb), "queued": len(requests)}

    def build_timeline(self, sb_id: str) -> dict:
        sb = self._load(sb_id)
        preset = self._preset(sb["preset"])
        clips = {}
        if sb["mode"] == "ai":
            for scene in sb["scenes"]:
                job = self.db.get_job(scene["job_id"]) if scene.get("job_id") else None
                if job and job["status"] == "done":
                    asset = self.db.get_asset(job["asset_id"])
                    clips[scene["id"]] = {"src": asset["storage_key"], "duration_s": asset["duration_s"]}
        try:
            doc = storyboard_to_timeline(sb, preset, clips)
        except StoryboardError as exc:
            raise ServiceError(str(exc)) from None
        return {"timeline": doc, "storyboard_id": sb["id"]}

    # -- helpers ------------------------------------------------------------
    def _write(self, call):
        try:
            return call()
        except LLMError as exc:
            raise ServiceError(f"the script writer failed: {exc}", 502 if exc.retryable else 422) from None

    def _preset(self, key: str) -> Preset:
        try:
            return get_preset(key)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None

    def _photo_key(self, asset_id) -> str:
        asset = self.db.get_asset(str(asset_id))
        if not asset or asset["kind"] != "upload":
            raise ServiceError(f"photo {asset_id!r} was not found in your uploads", 404)
        if (asset.get("meta") or {}).get("media") != "image":
            raise ServiceError(f"{(asset.get('meta') or {}).get('name', asset_id)} is not a picture")
        return asset["storage_key"]

    def _load(self, sb_id: str) -> dict:
        sb = self.db.get_storyboard(sb_id)
        if not sb:
            raise ServiceError("storyboard not found", 404)
        return sb

    def _save(self, sb: dict) -> None:
        self.db.save_storyboard(sb, self.clock())

    @staticmethod
    def _index(sb: dict, scene_id: str) -> int:
        for i, s in enumerate(sb["scenes"]):
            if s["id"] == scene_id:
                return i
        raise ServiceError("scene not found", 404)

    def _brief(self, sb: dict) -> Brief:
        return Brief(sb["description"], self._preset(sb["preset"]), len(sb["scenes"]), sb["target_s"], len(sb["photos"]))

    def _has_live_job(self, scene: dict) -> bool:
        job = self.db.get_job(scene["job_id"]) if scene.get("job_id") else None
        return bool(job and job["status"] != "failed")

    def _video_request(self, sb: dict, scene: dict) -> VideoRequest:
        caps = self.provider.capabilities
        mode = "image" if scene.get("photo") else "text"
        dur = None
        if caps.duration_control and caps.duration_range_s:
            lo, hi = caps.duration_range_s
            dur = int(round(min(hi, max(lo, scene["duration_s"]))))
        req = VideoRequest(prompt=scene["visual_prompt"], mode=mode, aspect_ratio=sb["aspect_ratio"], duration_s=dur,
                           image_path=str(self.storage.path_of(scene["photo"])) if scene.get("photo") else None)
        try:
            validate_request(caps, req)
        except ProviderError as exc:
            raise ServiceError(f"scene '{scene['title']}': {exc}") from None
        return req

    def _view(self, sb: dict) -> dict:
        """The stored storyboard plus live facts: clip status per scene, totals, AI cost estimate."""
        out = {**sb, "scenes": [], "total_s": total_duration(sb["scenes"]),
               "preset_label": self._preset(sb["preset"]).label}
        caps = self.provider.capabilities
        out["ai"] = {"provider": self.provider.name, "model": self.provider.model,
                     "duration_control": caps.duration_control, "estimate_usd": 0.0, "error": None}
        for scene in sb["scenes"]:
            view = dict(scene)
            job = self.db.get_job(scene["job_id"]) if scene.get("job_id") else None
            if job:
                asset = self.db.get_asset(job["asset_id"]) if job.get("asset_id") else None
                view["clip"] = {"state": job["status"], "error": job["error"],
                                "seconds": asset["duration_s"] if asset else None}
            else:
                view["clip"] = None
            if not self._has_live_job(scene) and out["ai"]["error"] is None:
                try:
                    out["ai"]["estimate_usd"] = round(out["ai"]["estimate_usd"] +
                                                     self.provider.estimate_cost(self._video_request(sb, scene)), 4)
                except ServiceError as exc:
                    out["ai"]["error"] = str(exc)
            out["scenes"].append(view)
        return out
