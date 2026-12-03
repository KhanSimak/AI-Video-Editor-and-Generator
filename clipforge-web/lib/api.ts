export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Cannot reach the server. Check your connection.", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(typeof data.detail === "string" ? data.detail : `Request failed (${res.status})`, res.status);
  return data as T;
}

export async function uploadAsset(file: File): Promise<Asset> {
  const res = await fetch(`/api/assets?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(typeof data.detail === "string" ? data.detail : `Upload failed (${res.status})`, res.status);
  return data as Asset;
}

export const assetUrl = (id: string) => `/api/assets/${id}/file`;
export const videoUrl = (jobId: string) => `/api/jobs/${jobId}/video`;

// ---- types (shapes returned by the Python backend)
export type Asset = {
  id: string; storage_key: string; duration_s: number | null; size_bytes: number;
  meta: { name: string; media: "image" | "video" | "audio"; width: number | null; height: number | null };
};
export type Preset = { key: string; label: string; blurb: string; aspect_ratio: string; scene_s: number };
export type Scene = {
  id: string; caption: string; visual_prompt: string; duration_s: number; photo?: string | null;
  clip: { state: "queued" | "running" | "done" | "failed"; error: string | null; seconds: number | null } | null;
};
export type Storyboard = {
  id: string; title: string; preset: string; preset_label: string; mode: "standard" | "ai"; aspect_ratio: string;
  total_s: number; scenes: Scene[];
  ai: { provider: string; model: string; estimate_usd: number; error: string | null };
};
export type Job = { id: string; status: "queued" | "running" | "done" | "failed"; error?: string | null };
export type Health = {
  status: "ok" | "degraded"; problems: string[]; video_provider: { name: string }; script_writer: { name: string };
  password_protected: boolean; daily_ai_budget_usd: number | null; spent_today_usd: number;
};
