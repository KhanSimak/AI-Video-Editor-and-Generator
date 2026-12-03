"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, assetUrl, videoUrl, type Asset, type Job } from "../../lib/api";
import {
  OPTIONS, blank, clean, clipLength, fmt, loadTimeline, saveTimeline, totalLength, type Clip, type TextItem, type Timeline,
} from "../../lib/timeline";
import { useAssets } from "../../lib/useAssets";
import { Button, ErrorNote, Field } from "../../components/ui";

type Sel = { kind: "clip" | "text" | "caption"; i: number } | null;
type AiOut = { changed: boolean; reply?: string; changes: string[]; timeline: Timeline };
type Valid = { ok: boolean; error: string | null; duration_s: number | null };
const EXAMPLES = ["Make the intro shorter", 'Add a title "Summer Sale" at the start', "Use dissolve transitions", "Add zoom to all photos", "Make it vertical", "Lower the music"];
const round = (n: number, d = 1) => Math.round(n * 10 ** d) / 10 ** d;
const timecode = (s: number) => { const m = Math.floor(s / 60), r = s - m * 60; return `${String(m).padStart(2, "0")}:${r.toFixed(1).padStart(4, "0")}`; };

export default function Editor() {
  const { assets, byKey } = useAssets();
  const [tl, setTlState] = useState<Timeline>(blank());
  const tlRef = useRef<Timeline>(tl);
  const [ready, setReady] = useState(false);
  const [sel, setSel] = useState<Sel>(null);
  const [valid, setValid] = useState<Valid>({ ok: false, error: "Add clips to begin", duration_s: null });
  const past = useRef<string[]>([]); const future = useRef<string[]>([]); const lastSnap = useRef(0);
  const [, setHist] = useState(0);
  const [video, setVideo] = useState<{ job: string; stale: boolean } | null>(null);
  const [rendering, setRendering] = useState("");
  const [renderErr, setRenderErr] = useState("");
  const [ai, setAi] = useState({ text: "", busy: false, result: null as AiOut | null, error: "" });
  const [pps, setPps] = useState(44);
  const [ph, setPh] = useState(0);
  const [playing, setPlaying] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLDivElement>(null);

  const setTl = (t: Timeline) => { tlRef.current = t; setTlState(t); };
  useEffect(() => { const t = loadTimeline(); setTl(t); setReady(true); }, []);
  useEffect(() => { if (ready) saveTimeline(tl); }, [tl, ready]);

  useEffect(() => {          // the server is the judge of validity
    if (!ready) return;
    if (!tl.clips.length) { setValid({ ok: false, error: "Add clips to begin", duration_s: null }); return; }
    const t = setTimeout(() => {
      api<Valid>("POST", "/timelines/validate", { timeline: clean(tl) }).then(setValid)
        .catch((e) => setValid({ ok: false, error: e.message, duration_s: null }));
    }, 350);
    return () => clearTimeout(t);
  }, [tl, ready]);

  // ---------------------------------------------------------------- change + history
  // Rapid edits to one field (typing, dragging an edge) merge into a single undo step; structural actions never merge.
  const touchHist = () => setHist((n) => n + 1);
  const stale = () => setVideo((v) => (v && !v.stale ? { ...v, stale: true } : v));
  const commit = useCallback((fn: (t: Timeline) => void, force = false) => {
    const cur = tlRef.current, now = Date.now();
    if (force || now - lastSnap.current > 800) { past.current.push(JSON.stringify(cur)); if (past.current.length > 100) past.current.shift(); future.current = []; }
    lastSnap.current = now;
    const next = JSON.parse(JSON.stringify(cur)) as Timeline;
    fn(next);
    if (next.clips[0]) delete next.clips[0].transition_in;
    setTl(next); stale(); touchHist();
  }, []);
  const restore = (json: string) => { setTl(JSON.parse(json)); setSel(null); stale(); touchHist(); };
  const undo = useCallback(() => { const p = past.current.pop(); if (p == null) return; future.current.push(JSON.stringify(tlRef.current)); lastSnap.current = 0; restore(p); }, []);
  const redo = useCallback(() => { const f = future.current.pop(); if (f == null) return; past.current.push(JSON.stringify(tlRef.current)); lastSnap.current = 0; restore(f); }, []);

  const lay = useMemo(() => {
    let end = 0;
    return tl.clips.map((c, i) => {
      const len = clipLength(c, byKey), overlap = i > 0 && c.transition_in ? c.transition_in.duration_s : 0;
      const start = i === 0 ? 0 : Math.max(0, end - overlap); end = start + len;
      return { start, len, end };
    });
  }, [tl, byKey]);
  const total = useMemo(() => totalLength(tl, byKey), [tl, byKey]);

  // ---------------------------------------------------------------- playhead
  const hasVideo = !!video && !video.stale;
  const setPlayhead = useCallback((t: number, seek = true) => {
    const clamped = Math.max(0, Math.min(t, totalLength(tlRef.current, byKey) || 0));
    setPh(clamped);
    if (seek && player.current && player.current.readyState > 0) { try { player.current.currentTime = clamped; } catch {} }
  }, [byKey]);
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    const tick = () => { if (player.current) setPh(player.current.currentTime); raf = requestAnimationFrame(tick); };
    raf = requestAnimationFrame(tick); return () => cancelAnimationFrame(raf);
  }, [playing]);
  useEffect(() => {          // keep the playhead in view while playing
    const sc = canvas.current?.parentElement; if (!sc || !playing) return;
    const x = ph * pps; if (x < sc.scrollLeft || x > sc.scrollLeft + sc.clientWidth - 40) sc.scrollLeft = Math.max(0, x - 60);
  }, [ph, playing, pps]);
  const seekAt = (clientX: number) => { const r = canvas.current!.getBoundingClientRect(); setPlayhead((clientX - r.left) / pps); };
  const onCanvasDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("[data-block]")) return;
    seekAt(e.clientX);
    const move = (ev: PointerEvent) => seekAt(ev.clientX), up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  };

  // ---------------------------------------------------------------- actions
  const addClip = (a: Asset) => {
    const clip: Clip = a.meta.media === "image" ? { type: "image", src: a.storage_key, duration_s: 4, motion: "zoom_in", fit: "cover" } : { type: "video", src: a.storage_key, fit: "cover" };
    const n = tlRef.current.clips.length; commit((t) => { t.clips.push(clip); }, true); setSel({ kind: "clip", i: n });
  };
  const moveClip = (from: number, to: number) => {
    if (to < 0 || to >= tlRef.current.clips.length || from === to) return;
    commit((t) => { const [c] = t.clips.splice(from, 1); t.clips.splice(to, 0, c); }, true); setSel({ kind: "clip", i: to });
  };
  const removeSel = useCallback(() => {
    const s = sel; if (!s) return;
    commit((t) => { (s.kind === "clip" ? t.clips : s.kind === "text" ? t.texts : t.captions).splice(s.i, 1); }, true); setSel(null);
  }, [sel, commit]);
  const addText = (kind: "texts" | "captions") => {
    const n = tlRef.current[kind].length;
    commit((t) => { t[kind].push({ text: kind === "texts" ? "Your title" : "Your caption", start_s: round(ph), end_s: round(ph + Math.min(3, Math.max(1, total || 3))) }); }, true);
    setSel({ kind: kind === "texts" ? "text" : "caption", i: n });
  };
  const [note, setNote] = useState("");
  const split = useCallback(() => {
    const t = tlRef.current; const i = lay.findIndex((l) => ph > l.start + 1e-6 && ph < l.end - 1e-6);
    if (i < 0) { setNote("Move the playhead inside a clip to split it."); return; }
    const off = round(ph - lay[i].start), len = round(lay[i].len);
    if (off < 0.5 || len - off < 0.5) { setNote("Each part must be at least 0.5 s. Move the playhead away from the clip edge."); return; }
    setNote("");
    commit((x) => {
      const first = x.clips[i], second = JSON.parse(JSON.stringify(first)) as Clip;
      first.duration_s = off; second.duration_s = round(len - off); delete second.transition_in;
      if (second.type === "video") second.trim_start_s = round((first.trim_start_s ?? 0) + off, 2);
      x.clips.splice(i + 1, 0, second);
    }, true);
    setSel({ kind: "clip", i: i + 1 }); void t;
  }, [lay, ph, commit]);

  const startTrim = (e: React.PointerEvent<HTMLElement>, i: number) => {
    e.preventDefault(); e.stopPropagation();
    const el = e.currentTarget, parent = el.parentElement as HTMLElement, c = tlRef.current.clips[i];
    const x0 = e.clientX, len0 = lay[i].len, full = c.type === "video" ? byKey[c.src]?.duration_s : null;
    const max = c.type === "video" ? Math.max(0.5, (full || 600) - (c.trim_start_s ?? 0)) : 60;
    parent.draggable = false; el.setPointerCapture(e.pointerId); let first = true;
    const move = (ev: PointerEvent) => {
      const d = Math.min(max, Math.max(0.5, round(len0 + (ev.clientX - x0) / pps)));
      commit((t) => { t.clips[i].duration_s = d; }, first); first = false;
    };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); parent.draggable = true; setSel({ kind: "clip", i }); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (/INPUT|TEXTAREA|SELECT|BUTTON/.test((document.activeElement as HTMLElement)?.tagName ?? "") && !(e.ctrlKey || e.metaKey)) return;
      if (/INPUT|TEXTAREA|SELECT/.test((document.activeElement as HTMLElement)?.tagName ?? "")) return;
      if (e.ctrlKey || e.metaKey) {
        const k = e.key.toLowerCase();
        if (k === "z" && !e.shiftKey) { e.preventDefault(); undo(); } else if ((k === "z" && e.shiftKey) || k === "y") { e.preventDefault(); redo(); }
        return;
      }
      if (e.key === " " && player.current && hasVideo) { e.preventDefault(); if (player.current.paused) player.current.play(); else player.current.pause(); }
      else if (e.key.toLowerCase() === "s") { e.preventDefault(); split(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); setPlayhead(ph - (e.shiftKey ? 1 : 0.1)); }
      else if (e.key === "ArrowRight") { e.preventDefault(); setPlayhead(ph + (e.shiftKey ? 1 : 0.1)); }
      else if (e.key === "Home") { e.preventDefault(); setPlayhead(0); }
      else if ((e.key === "Delete" || e.key === "Backspace") && sel) { e.preventDefault(); removeSel(); }
    };
    window.addEventListener("keydown", onKey); return () => window.removeEventListener("keydown", onKey);
  }, [undo, redo, split, setPlayhead, ph, sel, removeSel, hasVideo]);

  async function render(kind: "preview" | "final") {
    if (!valid.ok || rendering) return;
    setRendering(kind === "preview" ? "Rendering preview" : "Rendering final video"); setRenderErr("");
    try {
      const { id } = await api<Job>("POST", "/renders", { timeline: clean(tlRef.current, kind === "preview") });
      for (;;) {
        await new Promise((r) => setTimeout(r, 700));
        const job = await api<Job>("GET", `/jobs/${id}`);
        if (job.status === "done") { setVideo({ job: id, stale: false }); setPlaying(false); break; }
        if (job.status === "failed") throw new Error(job.error || "The render failed");
      }
    } catch (e) { setRenderErr((e as Error).message); }
    setRendering("");
  }

  async function runAi(command: string) {
    if (!command.trim()) return;
    setAi((s) => ({ ...s, busy: true, error: "", result: null }));
    try {
      const out = await api<AiOut>("POST", "/edits", { command, timeline: clean(tlRef.current) });
      if (out.changed) { commit((t) => { Object.assign(t, blank(), out.timeline); }, true); setAi({ text: "", busy: false, result: out, error: "" }); }
      else setAi((s) => ({ ...s, busy: false, result: out }));
    } catch (e) { setAi((s) => ({ ...s, busy: false, error: (e as Error).message })); }
  }

  // ---------------------------------------------------------------- derived view data
  const clip = sel?.kind === "clip" ? tl.clips[sel.i] : null;
  const textItem: TextItem | null = sel && sel.kind !== "clip" ? (sel.kind === "text" ? tl.texts : tl.captions)[sel.i] ?? null : null;
  const music = assets.filter((a) => a.meta.media === "audio"), logos = assets.filter((a) => a.meta.media === "image");
  const textEnd = Math.max(0, ...tl.texts.map((t) => t.end_s), ...tl.captions.map((t) => t.end_s));
  const width = Math.max(total, textEnd, 12) * pps + 120;
  const step = [1, 2, 5, 10, 15, 30, 60].find((s) => s * pps >= 64) ?? 60;
  const ticks: number[] = []; for (let s = 0; s * pps < width; s += step) ticks.push(s);
  const lanes = (items: TextItem[]) => {
    const ends: number[] = [], map = new Map<number, number>();
    items.map((t, i) => ({ t, i })).sort((a, b) => a.t.start_s - b.t.start_s).forEach(({ t, i }) => {
      let l = ends.findIndex((e) => e <= t.start_s + 1e-9); if (l < 0) l = ends.length; ends[l] = t.end_s; map.set(i, l);
    });
    return { map, count: Math.max(1, ends.length) };
  };
  const textTrack = (kind: "title" | "caption", list: TextItem[]) => {
    const { map, count } = lanes(list), k = kind === "title" ? "text" : "caption";
    return (
      <div className="track t" style={{ height: count * 26 }}>
        {list.map((t, i) => (
          <div key={i} data-block className={`bar ${kind}${sel?.kind === k && sel.i === i ? " sel" : ""}`} role="button" tabIndex={0} title={t.text}
            style={{ left: t.start_s * pps, width: Math.max(18, (t.end_s - t.start_s) * pps), top: (map.get(i) ?? 0) * 26 }}
            onClick={() => setSel({ kind: k as "text" | "caption", i })} onKeyDown={(e) => e.key === "Enter" && setSel({ kind: k as "text" | "caption", i })}>{t.text}</div>
        ))}
      </div>
    );
  };

  return (
    <div className="workspace">
      {/* ------------------------------------------------ toolbar */}
      <div className="ws-bar">
        <select aria-label="Aspect ratio" className="select sm auto" value={tl.aspect_ratio} onChange={(e) => commit((t) => { t.aspect_ratio = e.target.value; }, true)}>{OPTIONS.aspects.map((a) => <option key={a}>{a}</option>)}</select>
        <select aria-label="Quality" className="select sm auto" value={tl.resolution} onChange={(e) => commit((t) => { t.resolution = Number(e.target.value); }, true)}>{OPTIONS.resolutions.map((a) => <option key={a} value={a}>{a}p</option>)}</select>
        <select aria-label="Frame rate" className="select sm auto" value={tl.fps} onChange={(e) => commit((t) => { t.fps = Number(e.target.value); }, true)}>{OPTIONS.fps.map((a) => <option key={a} value={a}>{a} fps</option>)}</select>
        <span className={`ws-status ${valid.ok ? "note-ok" : "note-bad"}`} role="status">{valid.ok ? `Ready, ${fmt(valid.duration_s)}` : valid.error}</span>
        <span className="grow" />
        <Button size="sm" variant="ghost" disabled={!past.current.length} onClick={undo} title="Undo (Ctrl+Z)">Undo</Button>
        <Button size="sm" variant="ghost" disabled={!future.current.length} onClick={redo} title="Redo (Ctrl+Shift+Z)">Redo</Button>
        <span className="sep" />
        <Button size="sm" disabled={!valid.ok || !!rendering} onClick={() => render("preview")}>Preview</Button>
        <Button size="sm" variant="primary" disabled={!valid.ok || !!rendering} onClick={() => render("final")}>Render final</Button>
      </div>

      {/* ------------------------------------------------ media bin */}
      <aside className="bin" aria-label="Media">
        <div className="panel-title"><h2>Media</h2><span className="faint small">{assets.length}</span></div>
        {assets.length === 0 && <p className="muted small">Nothing uploaded. Add files on the Library page.</p>}
        {assets.map((a) => (
          <div key={a.id} className="asset">
            {a.meta.media === "image" /* eslint-disable-next-line @next/next/no-img-element */ ? <img className="th" src={assetUrl(a.id)} alt="" /> : <div className="th">{a.meta.media === "video" ? "Video" : "Audio"}</div>}
            <div style={{ minWidth: 0 }}><div className="nm" title={a.meta.name}>{a.meta.name}</div>
              <div className="row">{a.meta.media !== "audio" ? <Button size="sm" onClick={() => addClip(a)}>Add to timeline</Button> : <span className="faint small">Pick it under Project</span>}</div></div>
          </div>
        ))}
      </aside>

      {/* ------------------------------------------------ viewer + command bar */}
      <section className="viewer" aria-label="Viewer">
        <div className="stage">
          {video ? <video key={video.job} ref={player} src={videoUrl(video.job)} controls playsInline
            onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onSeeked={() => player.current && !video.stale && setPh(player.current.currentTime)} />
            : <p className="stage-empty">{rendering || "Press Preview to render your video here."}</p>}
          {video?.stale && <span className="badge">Preview is out of date</span>}
          {video && !video.stale && <a className="btn sm dl" href={videoUrl(video.job)} download="clipforge.mp4">Download</a>}
        </div>
        <div className="cmd">
          <form onSubmit={(e) => { e.preventDefault(); runAi(ai.text); }}>
            <input aria-label="Tell the AI what to change" className="input" maxLength={500} value={ai.text} onChange={(e) => setAi((s) => ({ ...s, text: e.target.value }))}
              placeholder="Tell the editor what to change, for example: make the intro shorter" />
            <Button type="submit" variant="primary" disabled={ai.busy || !tl.clips.length}>{ai.busy ? "Working" : "Apply"}</Button>
          </form>
          <div className="cmd-chips">{EXAMPLES.map((x) => <button key={x} type="button" onClick={() => setAi((s) => ({ ...s, text: x }))}>{x}</button>)}</div>
          {(renderErr || ai.error) && <ErrorNote>{renderErr || ai.error}</ErrorNote>}
          {rendering && video && <p className="muted small">{rendering}</p>}
          {ai.result && (
            <div className="cmd-result"><span className={ai.result.changed ? "note-ok" : "muted"}>{ai.result.reply || (ai.result.changed ? "Done." : "Nothing to change.")}</span>
              {ai.result.changed && <Button size="sm" variant="ghost" onClick={() => { undo(); setAi((s) => ({ ...s, result: null })); }}>Undo this</Button>}
              {ai.result.changes.length > 0 && <ul>{ai.result.changes.map((c) => <li key={c}>{c}</li>)}</ul>}</div>
          )}
        </div>
      </section>

      {/* ------------------------------------------------ inspector */}
      <aside className="inspector" aria-label="Inspector">
        {clip && sel ? (<>
          <h2>Clip {sel.i + 1}</h2>
          <NumField label="Length in seconds" value={clip.duration_s} min={0.5} max={600} onChange={(v) => commit((t) => { if (v == null) delete t.clips[sel.i].duration_s; else t.clips[sel.i].duration_s = v; })} />
          <Field label="Motion"><select className="select" value={clip.motion ?? "none"} onChange={(e) => commit((t) => { t.clips[sel.i].motion = e.target.value; }, true)}>{OPTIONS.motions.map((m) => <option key={m}>{m}</option>)}</select></Field>
          <Field label="Fit to frame"><select className="select" value={clip.fit ?? "cover"} onChange={(e) => commit((t) => { t.clips[sel.i].fit = e.target.value; }, true)}>{OPTIONS.fits.map((m) => <option key={m}>{m}</option>)}</select></Field>
          {sel.i > 0 && <Field label="Transition from previous clip"><select className="select" value={clip.transition_in?.type ?? "cut"} onChange={(e) => commit((t) => {
            const c = t.clips[sel.i]; if (e.target.value === "cut") delete c.transition_in; else c.transition_in = { type: e.target.value, duration_s: c.transition_in?.duration_s ?? 0.5 };
          }, true)}>{OPTIONS.transitions.map((m) => <option key={m}>{m}</option>)}</select></Field>}
          <div className="row wrap">
            <Button size="sm" disabled={sel.i === 0} onClick={() => moveClip(sel.i, sel.i - 1)}>Move earlier</Button>
            <Button size="sm" disabled={sel.i === tl.clips.length - 1} onClick={() => moveClip(sel.i, sel.i + 1)}>Move later</Button>
            <Button size="sm" onClick={() => { commit((t) => { const c = JSON.parse(JSON.stringify(t.clips[sel.i])); delete c.transition_in; t.clips.splice(sel.i + 1, 0, c); }, true); setSel({ kind: "clip", i: sel.i + 1 }); }}>Duplicate</Button>
            <Button size="sm" variant="danger" onClick={removeSel}>Delete</Button>
          </div>
        </>) : textItem && sel ? (<>
          <h2>{sel.kind === "text" ? "Title" : "Caption"}</h2>
          <Field label="Text"><input className="input" value={textItem.text} maxLength={200} onChange={(e) => commit((t) => { (sel.kind === "text" ? t.texts : t.captions)[sel.i].text = e.target.value; })} /></Field>
          <div className="two">
            <NumField label="Start (s)" value={textItem.start_s} min={0} onChange={(v) => commit((t) => { (sel.kind === "text" ? t.texts : t.captions)[sel.i].start_s = v ?? 0; })} />
            <NumField label="End (s)" value={textItem.end_s} min={0} onChange={(v) => commit((t) => { (sel.kind === "text" ? t.texts : t.captions)[sel.i].end_s = v ?? 1; })} />
          </div>
          <div><Button size="sm" variant="danger" onClick={removeSel}>Delete</Button></div>
        </>) : (<>
          <h2>Project</h2>
          <p className="muted small">Select a clip, title or caption on the timeline to edit it.</p>
          <Field label="Background music"><select className="select" value={tl.music?.src ?? ""} onChange={(e) => commit((t) => { t.music = e.target.value ? { src: e.target.value, volume: t.music?.volume ?? 0.25, fade_out_s: t.music?.fade_out_s ?? 1.5 } : null; }, true)}>
            <option value="">None</option>{music.map((a) => <option key={a.id} value={a.storage_key}>{a.meta.name}</option>)}</select></Field>
          {tl.music && <NumField label="Music volume (0 to 2)" value={tl.music.volume} min={0} max={2} step={0.05} onChange={(v) => commit((t) => { if (t.music) t.music.volume = v ?? 0.25; })} />}
          <Field label="Logo"><select className="select" value={tl.logo?.src ?? ""} onChange={(e) => commit((t) => { t.logo = e.target.value ? { src: e.target.value, position: t.logo?.position ?? "top_right", width_pct: t.logo?.width_pct ?? 15 } : null; }, true)}>
            <option value="">None</option>{logos.map((a) => <option key={a.id} value={a.storage_key}>{a.meta.name}</option>)}</select></Field>
          {tl.logo && <Field label="Logo corner"><select className="select" value={tl.logo.position} onChange={(e) => commit((t) => { if (t.logo) t.logo.position = e.target.value; }, true)}>{OPTIONS.logoPositions.map((p) => <option key={p} value={p}>{p.replace("_", " ")}</option>)}</select></Field>}
          <div className="row wrap">
            <Button size="sm" onClick={() => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(clean(tl), null, 2)], { type: "application/json" })); a.download = "timeline.json"; a.click(); }}>Export JSON</Button>
            <Button size="sm" variant="danger" onClick={() => { if (!tl.clips.length || confirm("Start a new project? The current timeline will be cleared.")) { commit((t) => { Object.assign(t, blank()); }, true); setSel(null); setPh(0); } }}>New project</Button>
          </div>
        </>)}
      </aside>

      {/* ------------------------------------------------ timeline */}
      <section className="timeline" aria-label="Timeline">
        <div className="tl-bar">
          <span className="timecode">{timecode(ph)}</span><span className="faint small">of {timecode(total)}</span>
          <Button size="sm" onClick={split} title="Split the clip at the playhead (S)">Split</Button>
          <Button size="sm" onClick={() => addText("texts")}>Add title</Button>
          <Button size="sm" onClick={() => addText("captions")}>Add caption</Button>
          {note && <span className="note-bad small">{note}</span>}
          <span className="grow" />
          <label className="row small muted">Zoom <input className="range" type="range" min={8} max={90} value={pps} onChange={(e) => setPps(Number(e.target.value))} aria-label="Timeline zoom" /></label>
        </div>
        <div className="tl-scroll">
          <div ref={canvas} className="tl-canvas" style={{ width }} onPointerDown={onCanvasDown}>
            <div className="ruler">{ticks.map((s) => <div key={s} className="tick" style={{ left: s * pps }}>{fmt(s)}</div>)}</div>
            {tl.clips.length === 0 ? <p className="tl-empty">Add media from the left, or build a storyboard on the Create page.</p> : (
              <div className="track v">
                {tl.clips.map((c, i) => {
                  const L = lay[i], a = byKey[c.src], on = sel?.kind === "clip" && sel.i === i;
                  return (
                    <div key={i} data-block role="button" tabIndex={0} draggable className={`clip ${c.type === "video" ? "video" : "photo"}${on ? " sel" : ""}`}
                      style={{ left: L.start * pps, width: Math.max(28, L.len * pps), zIndex: i + 1, backgroundImage: a && c.type === "image" ? `linear-gradient(#0007,#0007),url(${assetUrl(a.id)})` : undefined }}
                      title={`${a?.meta.name ?? c.src}, ${fmt(L.len)}`}
                      onClick={() => setSel({ kind: "clip", i })} onKeyDown={(e) => e.key === "Enter" && setSel({ kind: "clip", i })}
                      onDragStart={(e) => { e.dataTransfer.setData("text/plain", String(i)); e.dataTransfer.effectAllowed = "move"; }}
                      onDragOver={(e) => { e.preventDefault(); e.currentTarget.classList.add("over"); }} onDragLeave={(e) => e.currentTarget.classList.remove("over")}
                      onDrop={(e) => { e.preventDefault(); e.currentTarget.classList.remove("over"); moveClip(Number(e.dataTransfer.getData("text/plain")), i); }}>
                      {c.transition_in && <span className="trans" style={{ width: c.transition_in.duration_s * pps }} />}
                      <span className="nm">{i + 1}. {a?.meta.name ?? c.src}</span>
                      <span className="sub">{fmt(L.len)}{c.motion && c.motion !== "none" ? `, ${c.motion.replace("_", " ")}` : ""}</span>
                      <span className="grip" title="Drag to change length" onPointerDown={(e) => startTrim(e, i)} onDragStart={(e) => e.preventDefault()} />
                    </div>
                  );
                })}
              </div>
            )}
            {textTrack("title", tl.texts)}
            {textTrack("caption", tl.captions)}
            <div className="playhead" style={{ left: ph * pps }} />
          </div>
        </div>
      </section>
    </div>
  );
}

function NumField({ label, value, onChange, min, max, step = 0.1 }: { label: string; value: number | undefined; onChange: (v: number | undefined) => void; min?: number; max?: number; step?: number }) {
  return <Field label={label}><input type="number" className="input" value={value ?? ""} min={min} max={max} step={step} placeholder="Automatic"
    onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} /></Field>;
}
