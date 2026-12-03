"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api, assetUrl, type Preset, type Scene, type Storyboard } from "../../lib/api";
import { fmt, saveTimeline, type Timeline } from "../../lib/timeline";
import { useAssets } from "../../lib/useAssets";
import { Button, ErrorNote, Field } from "../../components/ui";

export default function Create() {
  const router = useRouter();
  const { assets, byKey } = useAssets();
  const [presets, setPresets] = useState<Preset[]>([]);
  const [preset, setPreset] = useState("real_estate");
  const [description, setDescription] = useState("");
  const [picked, setPicked] = useState<Set<string> | null>(null); // null = all photos until the user touches it
  const [target, setTarget] = useState("");
  const [mode, setMode] = useState<"standard" | "ai">("standard");
  const [sb, setSb] = useState<Storyboard | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const poll = useRef<ReturnType<typeof setTimeout> | null>(null);
  const confirmRef = useRef<HTMLDialogElement>(null);

  const photos = assets.filter((a) => a.meta.media === "image");
  const chosen = picked ?? new Set(photos.map((a) => a.id));

  useEffect(() => {
    api<Preset[]>("GET", "/presets").then(setPresets).catch((e) => setError(e.message));
    const p = new URLSearchParams(window.location.search).get("preset");
    if (p) setPreset(p);
  }, []);

  const run = useCallback(async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setError("");
    try { await fn(); } catch (e) { setError((e as Error).message); }
    setBusy("");
  }, []);

  const working = !!sb?.scenes.some((s) => s.clip && ["queued", "running"].includes(s.clip.state));
  useEffect(() => {              // while AI clips generate, refresh the storyboard
    if (!sb || !working) return;
    poll.current = setTimeout(async () => {
      try { setSb(await api<Storyboard>("GET", `/storyboards/${sb.id}`)); } catch (e) { setError((e as Error).message); }
    }, 1500);
    return () => { if (poll.current) clearTimeout(poll.current); };
  }, [sb, working]);

  const edit = (method: string, path: string, data?: unknown) =>
    run("Saving", async () => { if (sb) setSb(await api<Storyboard>(method, `/storyboards/${sb.id}${path}`, data)); });

  // ------------------------------------------------------------------ step 1: brief
  if (!sb) {
    return (
      <div className="container narrow stack" style={{ gap: 28 }}>
        <div className="page-head" style={{ marginBottom: 0 }}><h1>New video</h1><span className="muted">Step 1 of 2: describe it</span></div>
        <div className="seg" role="radiogroup" aria-label="Video type">
          {presets.map((p) => (
            <button key={p.key} role="radio" aria-checked={preset === p.key} onClick={() => setPreset(p.key)}>
              <b>{p.label}</b><span>{p.blurb}</span><small>{p.aspect_ratio} video, about {p.scene_s}s per scene</small>
            </button>
          ))}
        </div>
        <Field label="Describe the product, property or idea">
          <textarea className="textarea" rows={4} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)}
            placeholder="Sunny 3-bedroom villa with a private pool, 5 minutes from the beach in Goa" />
        </Field>
        <div className="stack" style={{ gap: 10 }}>
          <div className="row"><span className="muted small">Photos to use</span><span className="faint small">{chosen.size} of {photos.length} selected</span></div>
          {photos.length === 0 ? <p className="muted small">No photos yet. Add some in the Library, or continue without photos and let AI generate the scenes.</p> : (
            <div className="pickgrid">
              {photos.map((a) => {
                const on = chosen.has(a.id);
                return (
                  <button key={a.id} className="pick" title={a.meta.name} aria-pressed={on}
                    onClick={() => { const n = new Set(chosen); if (on) n.delete(a.id); else n.add(a.id); setPicked(n); }}>
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={assetUrl(a.id)} alt={a.meta.name} />
                  </button>
                );
              })}
            </div>
          )}
        </div>
        <div className="two">
          <Field label="Length in seconds (blank = automatic)">
            <input className="input" type="number" min={10} max={170} value={target} onChange={(e) => setTarget(e.target.value)} placeholder="Automatic" />
          </Field>
          <Field label="How to make the video">
            <select className="select" value={mode} onChange={(e) => setMode(e.target.value as "standard" | "ai")}>
              <option value="standard">Animate my photos (free)</option>
              <option value="ai">Generate AI video clips (costs money)</option>
            </select>
          </Field>
        </div>
        <ErrorNote>{error}</ErrorNote>
        <div><Button variant="primary" size="lg" disabled={!description.trim() || !!busy} onClick={() =>
          run("Writing your storyboard", async () => {
            const data: Record<string, unknown> = { description, preset, mode, photo_asset_ids: photos.filter((a) => chosen.has(a.id)).map((a) => a.id) };
            if (target) data.target_s = Number(target);
            setSb(await api<Storyboard>("POST", "/storyboards", data));
          })}>{busy || "Write storyboard"}</Button></div>
      </div>
    );
  }

  // ------------------------------------------------------------------ step 2: storyboard
  const todo = sb.scenes.filter((s) => !s.clip || s.clip.state === "failed");
  const ai = sb.mode === "ai";
  const startClips = () => run("Starting AI clips", async () => setSb(await api<Storyboard>("POST", `/storyboards/${sb.id}/clips`, {})));
  return (
    <div className="container narrow">
      <div className="board-head">
        <input aria-label="Video title" className="input title-input" defaultValue={sb.title}
          onBlur={(e) => e.target.value !== sb.title && edit("PATCH", "", { title: e.target.value })} />
        <span className="muted">{sb.preset_label}</span><span className="faint">{sb.aspect_ratio}</span>
        <span className="faint">{sb.scenes.length} scenes</span><span className="faint">{fmt(sb.total_s)}</span>
        <span className="grow" />
        <select aria-label="How to make the video" className="select auto" value={sb.mode} onChange={(e) => edit("PATCH", "", { mode: e.target.value })}>
          <option value="standard">Animate photos (free)</option><option value="ai">AI clips</option>
        </select>
      </div>
      <ol className="scenes">
        {sb.scenes.map((s, i) => (
          <SceneRow key={`${s.id}|${s.caption}|${s.visual_prompt}|${s.duration_s}`} s={s} i={i} n={sb.scenes.length} ai={ai}
            photoId={s.photo ? byKey[s.photo]?.id : undefined} edit={edit}
            regenerate={(hint) => run("Rewriting scene", async () => setSb(await api<Storyboard>("POST", `/storyboards/${sb.id}/scenes/${s.id}/regenerate`, { instruction: hint })))} />
        ))}
      </ol>
      <div style={{ marginTop: 14 }}><Button size="sm" onClick={() => edit("POST", "/scenes", {})}>Add scene</Button></div>
      {error && <div style={{ marginTop: 16 }}><ErrorNote>{error}</ErrorNote></div>}
      <div className="footbar">
        <Button variant="ghost" onClick={() => setSb(null)}>Back to brief</Button>
        {ai && (sb.ai.error ? <span className="note-bad">{sb.ai.error}</span> :
          <Button disabled={!todo.length || working || !!busy} onClick={() => confirmRef.current?.showModal()}>
            {todo.length ? `Generate ${todo.length} AI clip${todo.length > 1 ? "s" : ""}, about $${sb.ai.estimate_usd.toFixed(2)}` : "All clips ready"}
          </Button>)}
        <span className="grow" />
        <span className="muted small">{busy || (ai && working ? "AI clips are generating" : "")}</span>
        <Button variant="primary" disabled={!!busy || (ai && (working || todo.length > 0))} onClick={() =>
          run("Building the timeline", async () => {
            const out = await api<{ timeline: Timeline }>("POST", `/storyboards/${sb.id}/timeline`, {});
            saveTimeline(out.timeline); router.push("/editor");
          })}>Build timeline</Button>
      </div>
      <dialog ref={confirmRef} className="confirm">
        <h2 style={{ fontSize: 16, marginBottom: 8 }}>Generate {todo.length} AI clip{todo.length > 1 ? "s" : ""}?</h2>
        <p className="muted" style={{ marginBottom: 16 }}>Provider: {sb.ai.provider}. Estimated cost is about ${sb.ai.estimate_usd.toFixed(2)}. This is an estimate, not a quote.</p>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <Button onClick={() => confirmRef.current?.close()}>Cancel</Button>
          <Button variant="primary" onClick={() => { confirmRef.current?.close(); startClips(); }}>Generate clips</Button>
        </div>
      </dialog>
    </div>
  );
}

function SceneRow({ s, i, n, photoId, ai, edit, regenerate }: {
  s: Scene; i: number; n: number; photoId?: string; ai: boolean;
  edit: (m: string, p: string, d?: unknown) => void; regenerate: (hint: string) => void;
}) {
  const [hint, setHint] = useState("");
  const chip = s.clip && ({ queued: "Queued", running: "Generating", done: `Clip ready${s.clip.seconds ? ", " + fmt(s.clip.seconds) : ""}`, failed: "Failed" })[s.clip.state];
  return (
    <li className="scene">
      <span className="no">{i + 1}</span>
      {photoId /* eslint-disable-next-line @next/next/no-img-element */ ? <img src={assetUrl(photoId)} alt="" className="sthumb" /> : <div className="sthumb none">{ai ? "AI scene" : "No photo"}</div>}
      <div className="scene-body">
        <input aria-label={`Scene ${i + 1} caption`} className="input" defaultValue={s.caption} maxLength={90}
          onBlur={(e) => e.target.value !== s.caption && edit("PATCH", `/scenes/${s.id}`, { caption: e.target.value })} />
        <textarea aria-label={`Scene ${i + 1} visual description`} className="textarea small" rows={2} defaultValue={s.visual_prompt}
          onBlur={(e) => e.target.value !== s.visual_prompt && edit("PATCH", `/scenes/${s.id}`, { visual_prompt: e.target.value })} />
        <div className="row wrap">
          <label className="row small muted">Seconds
            <input type="number" min={1.5} max={12} step={0.5} defaultValue={s.duration_s} className="input sm auto" style={{ width: 64 }}
              onBlur={(e) => Number(e.target.value) !== s.duration_s && edit("PATCH", `/scenes/${s.id}`, { duration_s: Number(e.target.value) })} />
          </label>
          {chip && <span className={`chip ${s.clip?.state}`} title={s.clip?.error ?? ""}>{chip}</span>}
          <span className="grow" />
          <input placeholder="Hint (optional)" value={hint} onChange={(e) => setHint(e.target.value)} className="input sm auto" style={{ width: 140 }} aria-label="Rewrite hint" />
          <Button size="sm" onClick={() => regenerate(hint)}>Rewrite</Button>
          <Button size="sm" variant="ghost" disabled={i === 0} aria-label="Move up" onClick={() => edit("POST", `/scenes/${s.id}/move`, { to_index: i - 1 })}>Up</Button>
          <Button size="sm" variant="ghost" disabled={i === n - 1} aria-label="Move down" onClick={() => edit("POST", `/scenes/${s.id}/move`, { to_index: i + 1 })}>Down</Button>
          <Button size="sm" variant="ghost" aria-label="Insert a scene after this one" onClick={() => edit("POST", "/scenes", { after_id: s.id })}>Insert</Button>
          <Button size="sm" variant="ghost" className="danger" disabled={n === 1} aria-label="Delete scene" onClick={() => edit("DELETE", `/scenes/${s.id}`)}>Delete</Button>
        </div>
      </div>
    </li>
  );
}
