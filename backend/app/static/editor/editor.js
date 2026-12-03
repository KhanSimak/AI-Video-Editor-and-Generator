// ClipForge editor: edits the Timeline JSON (see backend/app/timeline.py) and renders it with the server.
// No build step, no dependencies. Every change goes through update(); the server is the judge of validity.

// Keep these in sync with timeline.py (a test checks it).
const OPTIONS = {
  aspects: ["16:9", "9:16", "1:1", "4:5"],
  resolutions: [480, 720, 1080],
  fps: [24, 25, 30, 60],
  motions: ["none", "zoom_in", "zoom_out", "pan_left", "pan_right"],
  fits: ["cover", "contain", "blur"],
  transitions: ["cut", "fade", "dissolve", "wipeleft", "wiperight", "slideleft", "slideright", "circleopen"],
  positions: ["top", "center", "bottom"],
  logoPositions: ["top_left", "top_right", "bottom_left", "bottom_right"],
};
const DEFAULT_IMAGE_S = 4;
const LS_KEY = "clipforge.timeline.v1";

import { initCreate } from "./create.js";

const $ = (s, r = document) => r.querySelector(s);
function h(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked" || k === "disabled") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : String(kid));
  return e;
}
const round = (n, d = 2) => Math.round(n * 10 ** d) / 10 ** d;
const fmt = (s) => (s == null ? "?" : s >= 60 ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : `${round(s, 1)}s`);

// ---------------------------------------------------------------- state
const blank = () => ({ version: 1, aspect_ratio: "9:16", resolution: 720, fps: 30,
                       clips: [], texts: [], captions: [], music: null, logo: null });
const state = { tl: load(), assets: [], byKey: {}, sel: null, valid: false, busy: false, ph: 0, stale: false };
function load() {
  try { const t = JSON.parse(localStorage.getItem(LS_KEY)); if (t && Array.isArray(t.clips)) return { ...blank(), ...t }; } catch {}
  return blank();
}
function save() { try { localStorage.setItem(LS_KEY, JSON.stringify(state.tl)); } catch {} }

// ---------------------------------------------------------------- derived values
function clipLen(c) {
  if (c.duration_s != null) return c.duration_s;
  if (c.type === "video") {
    const full = state.byKey[c.src]?.duration_s;
    if (full) return Math.max(0.5, full - (c.trim_start_s || 0));
  }
  return DEFAULT_IMAGE_S;
}
const transLen = (c, i) => (i > 0 && c.transition_in ? c.transition_in.duration_s : 0);
function layout() {
  let end = 0;
  return state.tl.clips.map((c, i) => {
    const len = clipLen(c);
    const start = i === 0 ? 0 : Math.max(0, end - transLen(c, i));
    end = start + len;
    return { start, len, end };
  });
}
function totalLen() { const l = layout(); return l.length ? l[l.length - 1].end : 0; }

// What we send to the server: only valid keys, nothing empty.
function cleanDoc(preview = false) {
  const t = JSON.parse(JSON.stringify(state.tl));
  if (!t.music) delete t.music;
  if (!t.logo) delete t.logo;
  if (preview) { t.resolution = 480; t.fps = 24; }
  return t;
}

// ---------------------------------------------------------------- undo / redo
// Snapshots are whole timelines as JSON (they are small). Rapid edits to one field (typing, dragging a
// number) merge into a single undo step; structural actions (add, delete, move, AI edit) always get their own.
const history = { past: [], future: [], last: 0 };
function pushHistory(json) {
  history.past.push(json);
  if (history.past.length > 100) history.past.shift();
  history.future = [];
  syncHistoryButtons();
}
function snapshot(force = false) {
  const now = Date.now();
  if (force || now - history.last > 800) pushHistory(JSON.stringify(state.tl));
  history.last = now;
}
function fixSelection() {
  const s = state.sel;
  if (!s) return;
  const list = s.kind === "clip" ? state.tl.clips : s.kind === "text" ? state.tl.texts : state.tl.captions;
  if (s.i >= list.length) state.sel = null;
}
function restore(json) {
  state.tl = { ...blank(), ...JSON.parse(json) };
  fixSelection();
  update(null, { inspector: true });
}
function undo() {
  if (!history.past.length) return;
  history.future.push(JSON.stringify(state.tl));
  restore(history.past.pop());
  history.last = 0; syncHistoryButtons();
}
function redo() {
  if (!history.future.length) return;
  history.past.push(JSON.stringify(state.tl));
  restore(history.future.pop());
  history.last = 0; syncHistoryButtons();
}
function syncHistoryButtons() {
  $("#btn-undo").disabled = !history.past.length;
  $("#btn-redo").disabled = !history.future.length;
}

// ---------------------------------------------------------------- update loop
let validateTimer = null, validateSeq = 0;
function update(mutate, { inspector = false, timeline = true } = {}) {
  if (mutate) { snapshot(); mutate(state.tl); }
  markStale();
  save();
  if (timeline) drawTimeline();
  if (inspector) drawInspector();
  syncProject();
  scheduleValidate();
}
function scheduleValidate() {
  clearTimeout(validateTimer);
  if (!state.tl.clips.length) { setStatus("Add some media to begin", ""); state.valid = false; syncButtons(); return; }
  validateTimer = setTimeout(async () => {
    const seq = ++validateSeq;
    try {
      const r = await (await fetch("/timelines/validate", post({ timeline: cleanDoc() }))).json();
      if (seq !== validateSeq) return;
      state.valid = r.ok;
      const n = state.tl.clips.length;
      if (r.ok) setStatus(`✓ Ready · ${fmt(r.duration_s ?? totalLen())} · ${n} clip${n > 1 ? "s" : ""}`, "ok");
      else setStatus(`✗ ${r.error}`, "bad");
    } catch { if (seq === validateSeq) { state.valid = false; setStatus("Cannot reach the server", "bad"); } }
    syncButtons();
  }, 250);
}
const post = (body) => ({ method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
function setStatus(text, cls) { const s = $("#status"); s.textContent = text; s.className = "status " + cls; }
function syncButtons() {
  for (const id of ["btn-preview", "btn-final"]) $("#" + id).disabled = !state.valid || state.busy;
}

// ---------------------------------------------------------------- project controls
function fillSelect(sel, values, current, label = (v) => v) {
  sel.replaceChildren(...values.map((v) => h("option", { value: v }, label(v))));
  sel.value = String(current);
}
function syncProject() {
  $("#aspect").value = state.tl.aspect_ratio;
  $("#resolution").value = String(state.tl.resolution);
  $("#fps").value = String(state.tl.fps);
}
function initProject() {
  fillSelect($("#aspect"), OPTIONS.aspects, state.tl.aspect_ratio);
  fillSelect($("#resolution"), OPTIONS.resolutions, state.tl.resolution, (v) => `${v}p`);
  fillSelect($("#fps"), OPTIONS.fps, state.tl.fps);
  $("#aspect").onchange = (e) => update((t) => { t.aspect_ratio = e.target.value; });
  $("#resolution").onchange = (e) => update((t) => { t.resolution = Number(e.target.value); });
  $("#fps").onchange = (e) => update((t) => { t.fps = Number(e.target.value); });
}

// ---------------------------------------------------------------- library
async function loadAssets() {
  try { state.assets = await (await fetch("/assets")).json(); } catch { state.assets = []; }
  state.byKey = Object.fromEntries(state.assets.map((a) => [a.storage_key, a]));
  drawLibrary(); drawTimeline(); drawInspector();
}
function drawLibrary() {
  const box = $("#assets");
  if (!state.assets.length) { box.replaceChildren(h("p", { class: "hint" }, "Nothing uploaded yet.")); return; }
  box.replaceChildren(...state.assets.map((a) => {
    const url = `/assets/${a.id}/file`, m = a.meta || {};
    const thumb = m.media === "image" ? h("img", { class: "thumb", src: url, alt: "", loading: "lazy" })
      : m.media === "video" ? h("video", { class: "thumb", src: url + "#t=0.1", preload: "metadata", muted: true })
      : h("div", { class: "thumb" }, "♪");
    const btns = [];
    if (m.media === "image") {
      btns.push(h("button", { class: "small", "data-act": "add", onclick: () => addClip(a) }, "+ Clip"));
      btns.push(h("button", { class: "small", "data-act": "logo", onclick: () => setLogo(a) }, "Logo"));
    } else if (m.media === "video") btns.push(h("button", { class: "small", "data-act": "add", onclick: () => addClip(a) }, "+ Clip"));
    else btns.push(h("button", { class: "small", "data-act": "music", onclick: () => setMusic(a) }, "Use as music"));
    const dim = m.width ? `${m.width}×${m.height}` : "";
    return h("div", { class: "asset", "data-name": m.name },
      thumb, h("div", {}, h("div", { class: "name" }, m.name || a.storage_key),
        h("div", { class: "meta" }, [m.media, dim, a.duration_s ? fmt(a.duration_s) : ""].filter(Boolean).join(" · ")),
        h("div", { class: "btns" }, btns)));
  }));
}
async function uploadFiles(files) {
  const errors = [];
  for (const f of files) {
    setStatus(`Uploading ${f.name}…`, "");
    try {
      const r = await fetch(`/assets?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
      if (!r.ok) errors.push(`${f.name}: ${(await r.json()).detail}`);
    } catch { errors.push(`${f.name}: upload failed`); }
  }
  await loadAssets();
  if (errors.length) setStatus("✗ " + errors.join(" · "), "bad"); else scheduleValidate();
}
function initLibrary() {
  $("#upload-input").onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ""; };
  const dz = $("#dropzone");
  for (const ev of ["dragenter", "dragover"]) dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) dz.addEventListener(ev, () => dz.classList.remove("over"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); uploadFiles([...e.dataTransfer.files]); });
}

// ---------------------------------------------------------------- editing actions
function addClip(a) {
  snapshot(true);
  const clip = a.meta.media === "image"
    ? { type: "image", src: a.storage_key, duration_s: DEFAULT_IMAGE_S, motion: "zoom_in", fit: "cover" }
    : { type: "video", src: a.storage_key, fit: "cover" };
  update((t) => { t.clips.push(clip); }, { inspector: true });
  select({ kind: "clip", i: state.tl.clips.length - 1 });
}
function setMusic(a) {
  snapshot(true); update((t) => { t.music = { src: a.storage_key, volume: 0.25, fade_out_s: 1.5 }; }, { inspector: true }); }
function setLogo(a) {
  snapshot(true); update((t) => { t.logo = { src: a.storage_key, position: "top_right", width_pct: 15 }; }, { inspector: true }); }
function addText(kind) {
  snapshot(true);
  const list = kind === "text" ? "texts" : "captions";
  const start = 0, end = Math.min(3, Math.max(1, totalLen() || 3));
  update((t) => { t[list].push({ text: kind === "text" ? "Your title" : "Your caption", start_s: start, end_s: round(end, 1) }); });
  select({ kind, i: state.tl[list].length - 1 });
}
function moveClip(from, to) {
  if (to < 0 || to >= state.tl.clips.length || from === to) return;
  snapshot(true);
  update((t) => {
    const [c] = t.clips.splice(from, 1);
    t.clips.splice(to, 0, c);
    delete t.clips[0].transition_in; // the first clip has nothing to transition from
  }, { inspector: true });
  select({ kind: "clip", i: to });
}
function removeSelected() {
  const s = state.sel; if (!s) return;
  snapshot(true);
  update((t) => {
    const list = s.kind === "clip" ? t.clips : s.kind === "text" ? t.texts : t.captions;
    list.splice(s.i, 1);
    if (s.kind === "clip" && t.clips[0]) delete t.clips[0].transition_in;
  });
  state.sel = null; drawTimeline(); drawInspector();
}
function select(sel) { state.sel = sel; drawTimeline(); drawInspector(); }
function selected() {
  const s = state.sel; if (!s) return null;
  return (s.kind === "clip" ? state.tl.clips : s.kind === "text" ? state.tl.texts : state.tl.captions)[s.i] || null;
}

// ---------------------------------------------------------------- timeline drawing
function drawTimeline() {
  const tl = $("#tl"), pps = Number($("#zoom").value);
  const lay = layout();
  const textEnd = Math.max(0, ...state.tl.texts.map((t) => t.end_s), ...state.tl.captions.map((t) => t.end_s));
  const width = Math.max(totalLen(), textEnd, 10) * pps + 80;
  tl.style.width = width + "px";
  const step = [1, 2, 5, 10, 15, 30, 60].find((s) => s * pps >= 56) || 60;
  const ruler = h("div", { class: "ruler" });
  for (let s = 0; s * pps < width; s += step) ruler.append(h("div", { class: "tick", style: `left:${s * pps}px` }, fmt(s)));
  const parts = [ruler];

  if (!state.tl.clips.length) parts.push(h("div", { class: "empty-tl" }, "Your clips appear here. Use “+ Clip” on an uploaded file."));
  else {
    const row = h("div", { class: "row", "data-row": "clips" });
    state.tl.clips.forEach((c, i) => {
      const L = lay[i], sel = state.sel?.kind === "clip" && state.sel.i === i;
      const name = state.byKey[c.src]?.meta?.name || c.src;
      const el = h("div", {
        class: `block ${c.type}${sel ? " selected" : ""}`, draggable: "true", tabindex: "0", "data-kind": "clip", "data-i": i,
        style: `left:${L.start * pps}px;width:${Math.max(24, L.len * pps)}px;z-index:${i + 1}` +
          (c.type === "image" && state.byKey[c.src] ? `;background-image:linear-gradient(#0006,#0006),url(/assets/${state.byKey[c.src].id}/file);background-size:cover;background-position:center` : ""),
        title: `${name} · ${fmt(L.len)}`,
        onclick: () => select({ kind: "clip", i }),
        onkeydown: (e) => { if (e.key === "Enter") select({ kind: "clip", i }); },
        ondragstart: (e) => { e.dataTransfer.setData("text/plain", String(i)); e.dataTransfer.effectAllowed = "move"; },
        ondragover: (e) => { e.preventDefault(); el.classList.add("dragover"); },
        ondragleave: () => el.classList.remove("dragover"),
        ondrop: (e) => { e.preventDefault(); el.classList.remove("dragover"); moveClip(Number(e.dataTransfer.getData("text/plain")), i); },
      }, c.transition_in && h("span", { class: "trans", style: `width:${c.transition_in.duration_s * pps}px` }),
         h("span", { class: "lbl" }, `${i + 1}. ${name}`),
         h("span", { class: "sub" }, `${fmt(L.len)}${c.motion && c.motion !== "none" ? " · " + c.motion : ""}`),
         h("span", { class: "handle", "data-handle": "trim", title: "Drag to change length" }));
      el.querySelector(".handle").addEventListener("pointerdown", (e) => startClipTrim(e, el, i, pps));
      row.append(el);
    });
    parts.push(row);
  }
  parts.push(textRow("text", "texts", "Titles", pps), textRow("caption", "captions", "Captions", pps));
  tl.replaceChildren(...parts);
  drawPlayhead();
}

// Overlapping text items go on separate lanes so every bar stays visible and clickable.
function textRow(kind, listName, label, pps) {
  const items = state.tl[listName].map((t, i) => ({ t, i })).sort((a, b) => a.t.start_s - b.t.start_s);
  const laneEnds = [], lanes = new Map();
  for (const it of items) {
    let lane = laneEnds.findIndex((e) => e <= it.t.start_s + 1e-9);
    if (lane < 0) lane = laneEnds.length;
    laneEnds[lane] = it.t.end_s; lanes.set(it.i, lane);
  }
  const row = h("div", { class: "row small-row", "data-row": listName, style: `height:${Math.max(1, laneEnds.length) * 26}px` },
    h("span", { class: "row-label" }, label));
  for (const { t, i } of items) {
    const sel = state.sel?.kind === kind && state.sel.i === i;
    const el = h("div", { class: `block ${kind}${sel ? " selected" : ""}`, "data-kind": kind, "data-i": i, tabindex: "0",
      style: `left:${t.start_s * pps}px;width:${Math.max(18, (t.end_s - t.start_s) * pps)}px;top:${lanes.get(i) * 26 + 2}px`,
      title: t.text, onkeydown: (e) => { if (e.key === "Enter") select({ kind, i }); } },
      h("span", { class: "lbl" }, t.text), h("span", { class: "handle", "data-handle": "end" }));
    el.addEventListener("pointerdown", (e) => startBarDrag(e, el, kind, i, pps));
    row.append(el);
  }
  return row;
}
function startBarDrag(e, el, kind, i, pps) {
  const item = (kind === "text" ? state.tl.texts : state.tl.captions)[i];
  const resize = e.target.dataset.handle === "end";
  const x0 = e.clientX, s0 = item.start_s, e0 = item.end_s, before = JSON.stringify(state.tl);
  let moved = false, pushed = false;
  el.setPointerCapture(e.pointerId);
  const move = (ev) => {
    const dt = (ev.clientX - x0) / pps;
    if (Math.abs(ev.clientX - x0) > 3) moved = true;
    if (!moved) return;
    if (!pushed) { pushHistory(before); pushed = true; }
    if (resize) item.end_s = Math.max(round(s0 + 0.3, 1), round(e0 + dt, 1));
    else { item.start_s = Math.max(0, round(s0 + dt, 1)); item.end_s = round(item.start_s + (e0 - s0), 1); }
    el.style.left = item.start_s * pps + "px";
    el.style.width = Math.max(18, (item.end_s - item.start_s) * pps) + "px";
  };
  const up = () => {
    el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up);
    state.sel = { kind, i };
    update(null, { inspector: true });
  };
  el.addEventListener("pointermove", move); el.addEventListener("pointerup", up);
}

// ---------------------------------------------------------------- playhead, seeking, split, trim
const player = () => $("#player");
const hasPreview = () => $(".preview-wrap").classList.contains("ready");
function markStale() { if (hasPreview()) { state.stale = true; $("#stale").hidden = false; } }
function setPlayhead(t, { seek = true } = {}) {
  state.ph = Math.max(0, Math.min(t, totalLen() || 0));
  if (seek && hasPreview() && !state.stale) { try { player().currentTime = state.ph; } catch {} }
  drawPlayhead();
}
function drawPlayhead() {
  const tl = $("#tl"); let el = $("#playhead");
  if (!el) { el = h("div", { id: "playhead", class: "playhead" }, h("span", { class: "ph-time" })); tl.append(el); }
  else if (el.parentNode !== tl) tl.append(el);
  const pps = Number($("#zoom").value);
  el.style.left = state.ph * pps + "px";
  el.firstChild.textContent = fmt(state.ph);
}
function seekFromPointer(e) {
  const rect = $("#tl").getBoundingClientRect();
  setPlayhead((e.clientX - rect.left) / Number($("#zoom").value));
}
function clipAtPlayhead() {
  const lay = layout();
  for (let i = 0; i < lay.length; i++) if (state.ph > lay[i].start + 1e-6 && state.ph < lay[i].end - 1e-6) return i;
  return -1;
}
function splitAtPlayhead() {
  const i = clipAtPlayhead(), lay = layout();
  if (i < 0) { setStatus("Move the playhead inside a clip to split it (click the ruler).", "bad"); return; }
  const c = state.tl.clips[i], off = round(state.ph - lay[i].start, 1), len = round(lay[i].len, 1);
  if (off < 0.5 || len - off < 0.5) { setStatus("Each part must be at least 0.5 s: move the playhead further from the clip edge.", "bad"); return; }
  snapshot(true);
  update((t) => {
    const first = t.clips[i], second = JSON.parse(JSON.stringify(first));
    first.duration_s = off; second.duration_s = round(len - off, 1);
    delete second.transition_in;
    if (second.type === "video") second.trim_start_s = round((first.trim_start_s || 0) + off, 2);
    t.clips.splice(i + 1, 0, second);
  }, { inspector: true });
  select({ kind: "clip", i: i + 1 });
}
function startClipTrim(e, el, i, pps) {
  e.preventDefault(); e.stopPropagation();
  const c = state.tl.clips[i], len0 = layout()[i].len, x0 = e.clientX, before = JSON.stringify(state.tl);
  const full = c.type === "video" ? state.byKey[c.src]?.duration_s : null;
  const max = c.type === "video" ? Math.max(0.5, (full || 600) - (c.trim_start_s || 0)) : 60;
  let pushed = false;
  el.draggable = false; el.setPointerCapture(e.pointerId);
  const move = (ev) => {
    if (Math.abs(ev.clientX - x0) < 3 && !pushed) return;
    if (!pushed) { pushHistory(before); pushed = true; }
    c.duration_s = Math.min(max, Math.max(0.5, round(len0 + (ev.clientX - x0) / pps, 1)));
    el.style.width = Math.max(24, c.duration_s * pps) + "px";
    el.querySelector(".sub").textContent = fmt(c.duration_s);
  };
  const up = () => {
    el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.draggable = true;
    state.sel = { kind: "clip", i }; update(null, { inspector: true });
  };
  el.addEventListener("pointermove", move); el.addEventListener("pointerup", up);
}
function initPlayback() {
  const p = player(); let raf = 0;
  const tick = () => { if (!p.paused) { state.ph = p.currentTime; drawPlayhead(); followPlayhead(); raf = requestAnimationFrame(tick); } };
  p.addEventListener("play", () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(tick); });
  p.addEventListener("seeked", () => { if (!state.stale) { state.ph = p.currentTime; drawPlayhead(); } });
  $("#tl").addEventListener("pointerdown", (e) => {
    if (e.target.closest(".block")) return;
    seekFromPointer(e);
    const move = (ev) => seekFromPointer(ev), up = () => { removeEventListener("pointermove", move); removeEventListener("pointerup", up); };
    addEventListener("pointermove", move); addEventListener("pointerup", up);
  });
  $("#btn-split").onclick = splitAtPlayhead;
  document.addEventListener("keydown", (e) => {
    if (/INPUT|TEXTAREA|SELECT|BUTTON/.test(document.activeElement?.tagName || "") || e.ctrlKey || e.metaKey) return;
    if (e.key === " " && hasPreview()) { e.preventDefault(); p.paused ? p.play() : p.pause(); }
    else if (e.key.toLowerCase() === "s") { e.preventDefault(); splitAtPlayhead(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); setPlayhead(state.ph - (e.shiftKey ? 1 : 0.1)); }
    else if (e.key === "ArrowRight") { e.preventDefault(); setPlayhead(state.ph + (e.shiftKey ? 1 : 0.1)); }
    else if (e.key === "Home") { e.preventDefault(); setPlayhead(0); }
  });
}
function followPlayhead() {
  const sc = $("#scroller"), x = state.ph * Number($("#zoom").value);
  if (x < sc.scrollLeft || x > sc.scrollLeft + sc.clientWidth - 40) sc.scrollLeft = Math.max(0, x - 60);
}

// ---------------------------------------------------------------- inspector
const labelled = (text, control) => h("label", { class: "field" }, h("span", {}, text), control);
function num(label, value, set, { min, max, step = 0.1, placeholder = "" } = {}) {
  return labelled(label, h("input", { type: "number", value: value ?? "", min, max, step, placeholder,
    oninput: (e) => { const v = e.target.value; set(v === "" ? null : Number(v)); } }));
}
function sel(label, options, value, set, show = (v) => v) {
  return labelled(label, h("select", { onchange: (e) => set(e.target.value) },
    options.map((o) => h("option", { value: o, selected: String(o) === String(value) }, show(o)))));
}
function check(label, value, set) {
  return h("label", { class: "check" }, h("input", { type: "checkbox", checked: value, onchange: (e) => set(e.target.checked) }), label);
}
const touch = (fn) => update(fn); // timeline redraw, inspector keeps focus

function drawInspector() {
  const box = $("#inspector"), c = selected(), s = state.sel, parts = [];
  if (c && s.kind === "clip") parts.push(...clipInspector(c, s.i));
  else if (c) parts.push(...textInspector(c, s));
  else parts.push(h("h2", {}, "Nothing selected"), h("p", { class: "hint" }, "Click a clip, title or caption on the timeline to edit it."));
  parts.push(...musicInspector(), ...logoInspector());
  box.replaceChildren(...parts);
}
function clipInspector(c, i) {
  const name = state.byKey[c.src]?.meta?.name || c.src;
  const p = [h("h2", {}, `Clip ${i + 1}`), h("p", { class: "hint" }, `${c.type}: ${name}`)];
  if (c.type === "image") {
    p.push(num("Length (seconds)", c.duration_s, (v) => touch(() => { c.duration_s = v ?? DEFAULT_IMAGE_S; }), { min: 0.5, max: 180, step: 0.5 }),
      sel("Motion", OPTIONS.motions, c.motion, (v) => touch(() => { c.motion = v; })));
  } else {
    p.push(num("Length (blank = rest of video)", c.duration_s, (v) => touch(() => { if (v == null) delete c.duration_s; else c.duration_s = v; }), { min: 0.5, max: 180, step: 0.5 }),
      num("Start at (seconds into the video)", c.trim_start_s ?? 0, (v) => touch(() => { if (!v) delete c.trim_start_s; else c.trim_start_s = v; }), { min: 0, step: 0.5 }),
      check("Keep the video's sound", c.keep_audio !== false, (v) => touch(() => { if (v) delete c.keep_audio; else c.keep_audio = false; })),
      num("Sound volume", c.volume ?? 1, (v) => touch(() => { if (v == null || v === 1) delete c.volume; else c.volume = v; }), { min: 0, max: 4, step: 0.1 }));
  }
  p.push(sel("Fit to frame", OPTIONS.fits, c.fit, (v) => touch(() => { c.fit = v; }),
    (v) => ({ cover: "Fill (crop edges)", contain: "Whole picture (black bars)", blur: "Whole picture (blurred bars)" })[v]));
  if (i > 0) {
    const t = c.transition_in?.type || "cut";
    p.push(h("h3", {}, "Transition from previous clip"),
      h("div", { class: "two" },
        sel("Type", OPTIONS.transitions, t, (v) => update((tl) => {
          if (v === "cut") delete c.transition_in;
          else c.transition_in = { type: v, duration_s: c.transition_in?.duration_s || 0.5 };
        }, { inspector: true })),
        t === "cut" ? h("div") : num("Seconds", c.transition_in.duration_s, (v) => touch(() => { c.transition_in.duration_s = v ?? 0.5; }), { min: 0.1, max: 3, step: 0.1 })));
  }
  p.push(h("div", { class: "btnrow" },
    h("button", { "data-act": "left", disabled: i === 0, onclick: () => moveClip(i, i - 1) }, "◀ Earlier"),
    h("button", { "data-act": "right", disabled: i === state.tl.clips.length - 1, onclick: () => moveClip(i, i + 1) }, "Later ▶"),
    h("button", { "data-act": "dup", onclick: () => { update((t) => { const d = JSON.parse(JSON.stringify(c)); delete d.transition_in; t.clips.splice(i + 1, 0, d); }, { inspector: true }); select({ kind: "clip", i: i + 1 }); } }, "Duplicate"),
    h("button", { class: "danger", "data-act": "delete", onclick: removeSelected }, "Delete")));
  return p;
}
function textInspector(t, s) {
  const word = s.kind === "text" ? "Title" : "Caption";
  return [h("h2", {}, `${word} ${s.i + 1}`),
    labelled("Text", h("textarea", { rows: 3, maxlength: 300, value: t.text, oninput: (e) => touch(() => { t.text = e.target.value; }) })),
    h("div", { class: "two" },
      num("Appears at (s)", t.start_s, (v) => touch(() => { t.start_s = v ?? 0; }), { min: 0, step: 0.1 }),
      num("Disappears at (s)", t.end_s, (v) => touch(() => { t.end_s = v ?? t.start_s + 1; }), { min: 0, step: 0.1 })),
    h("div", { class: "two" },
      sel("Position", OPTIONS.positions, t.position || (s.kind === "text" ? "center" : "bottom"), (v) => touch(() => { t.position = v; })),
      num("Size (% of height)", t.size_pct ?? (s.kind === "text" ? 7 : 4.2), (v) => touch(() => { if (v == null) delete t.size_pct; else t.size_pct = v; }), { min: 1.5, max: 20, step: 0.5 })),
    labelled("Colour", h("input", { type: "color", value: t.color || "#ffffff", oninput: (e) => touch(() => { t.color = e.target.value.toUpperCase(); }) })),
    check("Dark box behind text", !!t.box, (v) => touch(() => { t.box = v; })),
    h("div", { class: "btnrow" }, h("button", { class: "danger", "data-act": "delete", onclick: removeSelected }, "Delete"))];
}
function assetOptions(media) { return state.assets.filter((a) => a.meta?.media === media); }
function musicInspector() {
  const m = state.tl.music, audio = assetOptions("audio");
  const p = [h("h3", {}, "Background music")];
  p.push(labelled("Track", h("select", { "data-field": "music", onchange: (e) => update((t) => {
      if (!e.target.value) t.music = null; else t.music = { ...(t.music || { volume: 0.25, fade_out_s: 1.5 }), src: e.target.value };
    }, { inspector: true }) },
    h("option", { value: "" }, "None"),
    audio.map((a) => h("option", { value: a.storage_key, selected: m?.src === a.storage_key }, a.meta.name)))));
  if (m) p.push(h("div", { class: "two" },
    num("Volume (1 = full)", m.volume, (v) => touch(() => { m.volume = v ?? 0.25; }), { min: 0, max: 2, step: 0.05 }),
    num("Fade out (s)", m.fade_out_s, (v) => touch(() => { m.fade_out_s = v ?? 0; }), { min: 0, max: 30, step: 0.5 })));
  if (!audio.length) p.push(h("p", { class: "hint" }, "Upload an audio file to use it here."));
  return p;
}
function logoInspector() {
  const g = state.tl.logo, imgs = assetOptions("image");
  const p = [h("h3", {}, "Logo")];
  p.push(labelled("Image", h("select", { "data-field": "logo", onchange: (e) => update((t) => {
      if (!e.target.value) t.logo = null; else t.logo = { ...(t.logo || { position: "top_right", width_pct: 15 }), src: e.target.value };
    }, { inspector: true }) },
    h("option", { value: "" }, "None"),
    imgs.map((a) => h("option", { value: a.storage_key, selected: g?.src === a.storage_key }, a.meta.name)))));
  if (g) p.push(h("div", { class: "two" },
    sel("Corner", OPTIONS.logoPositions, g.position, (v) => touch(() => { g.position = v; }), (v) => v.replace("_", " ")),
    num("Width (% of video)", g.width_pct, (v) => touch(() => { g.width_pct = v ?? 15; }), { min: 3, max: 50, step: 1 })));
  return p;
}

// ---------------------------------------------------------------- rendering
async function renderVideo(kind) {
  if (!state.valid || state.busy) return;
  state.busy = true; syncButtons();
  const wrap = $(".preview-wrap"), msg = $("#render-msg");
  const say = (text, bad = false) => { msg.textContent = text; msg.className = "render-msg show" + (bad ? " bad" : ""); };
  try {
    say(kind === "preview" ? "Rendering preview…" : "Rendering final video…");
    const r = await fetch("/renders", post({ timeline: cleanDoc(kind === "preview") }));
    if (!r.ok) throw new Error((await r.json()).detail || "the server refused the timeline");
    const { id } = await r.json();
    for (;;) {
      await new Promise((ok) => setTimeout(ok, 600));
      const job = await (await fetch(`/jobs/${id}`)).json();
      if (job.status === "done") {
        const player = $("#player");
        player.src = `/jobs/${id}/video`; wrap.classList.add("ready"); player.load();
        state.stale = false; $("#stale").hidden = true;
        msg.className = "render-msg"; msg.dataset.job = id; wrap.dataset.job = id;
        say(`${kind === "preview" ? "Preview" : "Final video"} ready (job ${id.slice(0, 8)})`);
        setTimeout(() => { if (wrap.classList.contains("ready")) msg.className = "render-msg"; }, 2500);
        break;
      }
      if (job.status === "failed") throw new Error(job.error || "render failed");
    }
  } catch (err) { say("Render failed: " + err.message, true); }
  state.busy = false; syncButtons();
}

// ---------------------------------------------------------------- load a whole timeline (from Create or Import)
function loadTimeline(doc) {
  snapshot(true);
  state.tl = { ...blank(), ...doc }; state.sel = null;
  update(null, { inspector: true }); syncProject();
}

// ---------------------------------------------------------------- AI commands
const EXAMPLES = ["Make the intro shorter", "Add a title \"Summer Sale\" at the start", "Use dissolve transitions",
                  "Add zoom to all photos", "Make it vertical", "Lower the music"];
function initAiBar() {
  const input = $("#ai-text"), result = $("#ai-result");
  $("#ai-chips").replaceChildren(...EXAMPLES.map((t) => h("button", { type: "button", onclick: () => { input.value = t; input.focus(); } }, t)));
  const show = (cls, ...kids) => { result.className = "ai-result " + cls; result.replaceChildren(...kids); };
  $("#ai-bar").addEventListener("submit", async (e) => {
    e.preventDefault();
    const command = input.value.trim();
    if (!command) return;
    $("#ai-go").disabled = true; show("", "Thinking…");
    try {
      const r = await fetch("/edits", post({ command, timeline: cleanDoc() }));
      const out = await r.json();
      if (!r.ok) throw new Error(out.detail || "the request failed");
      if (out.changed) {
        snapshot(true);
        state.tl = { ...blank(), ...out.timeline };
        fixSelection();
        update(null, { inspector: true });
        input.value = "";
      }
      show(out.changed ? "ok" : "", out.reply || (out.changed ? "Done." : "Nothing to change."),
        out.changes.length ? h("ul", {}, out.changes.map((c) => h("li", {}, c))) : null,
        out.changed ? h("button", { type: "button", class: "small undo-link", onclick: () => { undo(); show("", "Undone."); } }, "Undo") : null);
    } catch (err) { show("bad", err.message); }
    $("#ai-go").disabled = false;
  });
}

// ---------------------------------------------------------------- import / export
function initActions() {
  $("#btn-preview").onclick = () => renderVideo("preview");
  $("#btn-final").onclick = () => renderVideo("final");
  $("#btn-add-text").onclick = () => addText("text");
  $("#btn-add-caption").onclick = () => addText("caption");
  $("#zoom").oninput = drawTimeline;
  $("#btn-new").onclick = () => {
    if (state.tl.clips.length && !confirm("Start a new project? The current timeline will be cleared.")) return;
    snapshot(true); state.tl = blank(); state.sel = null; update(null, { inspector: true });
  };
  $("#btn-export").onclick = () => {
    const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(cleanDoc(), null, 2)], { type: "application/json" })), download: "timeline.json" });
    document.body.append(a); a.click(); a.remove();
  };
  $("#btn-import").onclick = () => $("#import-file").click();
  $("#import-file").onchange = async (e) => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    try {
      const doc = JSON.parse(await f.text());
      const tl = doc.timeline || doc;
      if (!Array.isArray(tl.clips)) throw new Error("no clips");
      loadTimeline(tl);
    } catch (err) { setStatus("✗ Could not import: " + err.message, "bad"); }
  };
  document.addEventListener("keydown", (e) => {
    if ((e.key === "Delete" || e.key === "Backspace") && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")) {
      if (state.sel) { e.preventDefault(); removeSelected(); }
    }
  });
}

initProject(); initLibrary(); initActions(); initAiBar(); initPlayback();
$("#btn-undo").onclick = undo; $("#btn-redo").onclick = redo;
document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")) return;
  const k = e.key.toLowerCase();
  if (k === "z" && !e.shiftKey) { e.preventDefault(); undo(); }
  else if ((k === "z" && e.shiftKey) || k === "y") { e.preventDefault(); redo(); }
});
initCreate({ h, $, fmt, state, loadTimeline });
drawTimeline(); drawInspector(); syncProject(); scheduleValidate();
loadAssets();
window.__clipforge = { state, update, OPTIONS, setPlayhead, splitAtPlayhead };   // handy in the browser console and for tests
