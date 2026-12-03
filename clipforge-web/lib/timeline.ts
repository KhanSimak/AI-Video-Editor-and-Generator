// Timeline JSON (version 1) helpers. The Python backend is the judge of validity; this only edits it.
import type { Asset } from "./api";

export type Transition = { type: string; duration_s: number };
export type Clip = {
  type: "image" | "video"; src: string; duration_s?: number; motion?: string; fit?: string;
  trim_start_s?: number; transition_in?: Transition;
};
export type TextItem = { text: string; start_s: number; end_s: number; position?: string; size_pct?: number };
export type Timeline = {
  version: 1; aspect_ratio: string; resolution: number; fps: number; clips: Clip[]; texts: TextItem[];
  captions: TextItem[]; music?: { src: string; volume: number; fade_out_s: number } | null;
  logo?: { src: string; position: string; width_pct: number } | null;
};

// Keep in sync with backend/app/timeline.py
export const OPTIONS = {
  aspects: ["16:9", "9:16", "1:1", "4:5"], resolutions: [480, 720, 1080], fps: [24, 25, 30, 60],
  motions: ["none", "zoom_in", "zoom_out", "pan_left", "pan_right"], fits: ["cover", "contain", "blur"],
  transitions: ["cut", "fade", "dissolve", "wipeleft", "wiperight", "slideleft", "slideright", "circleopen"],
  logoPositions: ["top_left", "top_right", "bottom_left", "bottom_right"],
};
export const DEFAULT_IMAGE_S = 4;
const KEY = "clipforge.web.timeline.v1";

export const blank = (): Timeline => ({ version: 1, aspect_ratio: "9:16", resolution: 720, fps: 30, clips: [], texts: [], captions: [], music: null, logo: null });

export function loadTimeline(): Timeline {
  try {
    const t = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (t && Array.isArray(t.clips)) return { ...blank(), ...t };
  } catch {}
  return blank();
}
export function saveTimeline(t: Timeline) { try { localStorage.setItem(KEY, JSON.stringify(t)); } catch {} }

export function clean(t: Timeline, preview = false): Timeline {
  const c = JSON.parse(JSON.stringify(t)) as Timeline;
  if (!c.music) delete c.music;
  if (!c.logo) delete c.logo;
  if (preview) { c.resolution = 480; c.fps = 24; }
  return c;
}

export function clipLength(c: Clip, byKey: Record<string, Asset>): number {
  if (c.duration_s != null) return c.duration_s;
  if (c.type === "video") {
    const full = byKey[c.src]?.duration_s;
    if (full) return Math.max(0.5, full - (c.trim_start_s ?? 0));
  }
  return DEFAULT_IMAGE_S;
}
export function totalLength(t: Timeline, byKey: Record<string, Asset>): number {
  let end = 0;
  t.clips.forEach((c, i) => {
    const len = clipLength(c, byKey);
    const overlap = i > 0 && c.transition_in ? c.transition_in.duration_s : 0;
    end = (i === 0 ? 0 : Math.max(0, end - overlap)) + len;
  });
  return end;
}
export const fmt = (s: number | null | undefined) =>
  s == null ? "?" : s >= 60 ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : `${Math.round(s * 10) / 10}s`;
