// "Create" dialog: brief -> storyboard (scenes you can edit) -> timeline in the editor.
// All the intelligence lives on the server (/presets, /storyboards/...); this file is only the UI.

export function initCreate({ h, $, fmt, state, loadTimeline }) {
  const dlg = $("#create"), body = $("#create-body");
  let presets = [], sb = null, busy = false, error = "", pollTimer = null;
  const brief = { preset: "real_estate", description: "", photos: new Set(), target: "", mode: "standard" };

  async function api(method, path, data) {
    const r = await fetch(path, { method, headers: { "content-type": "application/json" },
                                  body: data === undefined ? undefined : JSON.stringify(data) });
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(out.detail || `request failed (${r.status})`);
    return out;
  }
  const images = () => state.assets.filter((a) => a.meta?.media === "image");
  const idOfKey = (key) => state.byKey[key]?.id;

  async function open() {
    error = "";
    try { presets = await api("GET", "/presets"); } catch (e) { error = e.message; }
    if (!brief.photos.size) for (const a of images()) brief.photos.add(a.id);
    draw();
    if (!dlg.open) dlg.showModal();
  }
  function close() { clearTimeout(pollTimer); dlg.close(); }

  function draw() {
    const errBox = h("p", { class: "create-error", id: "create-error", role: "alert" }, error);
    body.replaceChildren(sb ? boardView() : briefView(), errBox);
  }
  async function run(label, fn) {                       // one place for busy state + error display
    if (busy) return;
    busy = true; error = ""; setNote(label);
    try { await fn(); } catch (e) { error = e.message; }
    busy = false; draw();
  }
  function setNote(text) { const n = $("#create-note"); if (n) n.textContent = text; }

  // ------------------------------------------------------------- step 1: the brief
  function briefView() {
    const photos = images();
    const wrap = h("div", { class: "create-brief" });
    wrap.append(
      h("h2", {}, "What video do you want to make?"),
      h("div", { class: "presets", role: "radiogroup", "aria-label": "Video type" },
        presets.map((p) => h("label", { class: "preset" + (brief.preset === p.key ? " on" : ""), "data-preset": p.key },
          h("input", { type: "radio", name: "preset", value: p.key, checked: brief.preset === p.key,
                       onchange: () => { brief.preset = p.key; draw(); } }),
          h("b", {}, p.label), h("span", {}, p.blurb), h("small", {}, `${p.aspect_ratio} · about ${p.scene_s}s per scene`)))),
      h("label", { class: "field" }, h("span", {}, "Describe the product, property or idea"),
        h("textarea", { id: "brief-text", rows: 4, maxlength: 2000, value: brief.description,
          placeholder: "e.g. Sunny 3-bedroom villa with a private pool, 5 minutes from the beach in Goa",
          oninput: (e) => { brief.description = e.target.value; $("#brief-go").disabled = !brief.description.trim(); } })));
    wrap.append(h("h3", {}, "Photos to use"));
    wrap.append(photos.length
      ? h("div", { class: "photo-pick" }, photos.map((a) => h("label", { class: "pick", title: a.meta.name },
          h("input", { type: "checkbox", "data-asset": a.id, checked: brief.photos.has(a.id),
                       onchange: (e) => { e.target.checked ? brief.photos.add(a.id) : brief.photos.delete(a.id); } }),
          h("img", { src: `/assets/${a.id}/file`, alt: a.meta.name, loading: "lazy" }))))
      : h("p", { class: "hint" }, "No photos uploaded. Close this window and upload some, or continue without photos to use AI-generated video."));
    wrap.append(h("div", { class: "two" },
      h("label", { class: "field" }, h("span", {}, "Length in seconds (blank = automatic)"),
        h("input", { type: "number", id: "brief-len", min: 10, max: 170, value: brief.target, placeholder: "auto",
                     oninput: (e) => { brief.target = e.target.value; } })),
      h("label", { class: "field" }, h("span", {}, "How to make the video"),
        h("select", { id: "brief-mode", onchange: (e) => { brief.mode = e.target.value; } },
          h("option", { value: "standard", selected: brief.mode === "standard" }, "Standard: animate my photos (free)"),
          h("option", { value: "ai", selected: brief.mode === "ai" }, "AI: generate video clips (costs money)")))));
    wrap.append(h("div", { class: "btnrow" },
      h("button", { onclick: close }, "Cancel"),
      h("button", { class: "primary strong", id: "brief-go", disabled: !brief.description.trim(),
        onclick: () => run("Writing your storyboard…", async () => {
          const data = { description: brief.description, preset: brief.preset, mode: brief.mode,
                         photo_asset_ids: images().filter((a) => brief.photos.has(a.id)).map((a) => a.id) };
          if (brief.target) data.target_s = Number(brief.target);
          sb = await api("POST", "/storyboards", data);
        }) }, "Write storyboard"),
      h("span", { id: "create-note", class: "hint" }, "")));
    return wrap;
  }

  // ------------------------------------------------------------- step 2: edit the storyboard
  const unfinished = () => sb.scenes.filter((s) => !s.clip || s.clip.state === "failed");
  const working = () => sb.scenes.some((s) => s.clip && ["queued", "running"].includes(s.clip.state));
  const edit = (method, path, data) => run("Saving…", async () => { sb = await api(method, `/storyboards/${sb.id}${path}`, data); });
  const summary = () => `${sb.preset_label} · ${sb.aspect_ratio} · ${sb.scenes.length} scenes · ${fmt(sb.total_s)}`;
  // Plain text edits save in the background so the cursor is not yanked out of the field you are typing in.
  async function quiet(path, data) {
    if (busy) return;
    try { sb = await api("PATCH", `/storyboards/${sb.id}${path}`, data); $("#sb-summary").textContent = summary(); $("#create-error").textContent = ""; }
    catch (e) { error = e.message; draw(); }
  }

  function boardView() {
    const wrap = h("div", { class: "create-board" });
    wrap.append(
      h("div", { class: "board-head" },
        h("input", { type: "text", id: "sb-title", class: "title-input", value: sb.title, "aria-label": "Video title",
                     onchange: (e) => quiet("", { title: e.target.value }) }),
        h("span", { class: "hint", id: "sb-summary" }, summary()),
        h("select", { id: "sb-mode", "aria-label": "How to make the video", onchange: (e) => edit("PATCH", "", { mode: e.target.value }) },
          h("option", { value: "standard", selected: sb.mode === "standard" }, "Standard (free)"),
          h("option", { value: "ai", selected: sb.mode === "ai" }, "AI clips"))));
    const list = h("ol", { class: "scenes", id: "scenes" });
    sb.scenes.forEach((s, i) => list.append(sceneCard(s, i)));
    wrap.append(list, h("button", { class: "small", "data-act": "add-end", onclick: () => edit("POST", "/scenes", {}) }, "+ Add scene"));
    wrap.append(footer());
    if (working()) { clearTimeout(pollTimer); pollTimer = setTimeout(refresh, 1500); }
    return wrap;
  }
  async function refresh() {
    if (!sb || !dlg.open || busy) return;
    try { sb = await api("GET", `/storyboards/${sb.id}`); draw(); } catch (e) { error = e.message; draw(); }
  }

  function sceneCard(s, i) {
    const id = s.id, aid = s.photo && idOfKey(s.photo);
    const thumb = aid ? h("img", { class: "sthumb", src: `/assets/${aid}/file`, alt: "" })
                      : h("div", { class: "sthumb none" }, sb.mode === "ai" ? "AI scene" : "no photo");
    const chip = s.clip ? h("span", { class: `chip ${s.clip.state}`, title: s.clip.error || "" },
      { queued: "queued", running: "generating…", done: `clip ready${s.clip.seconds ? " · " + fmt(s.clip.seconds) : ""}`, failed: "failed" }[s.clip.state]) : null;
    const hint = h("input", { type: "text", class: "hint-in", placeholder: "hint (optional), e.g. mention the pool", "aria-label": "Regenerate hint" });
    return h("li", { class: "scene", "data-id": id },
      h("span", { class: "num" }, i + 1), thumb,
      h("div", { class: "sbody" },
        h("input", { type: "text", class: "sc-caption", value: s.caption, maxlength: 90, "aria-label": `Scene ${i + 1} caption`,
                     onchange: (e) => quiet(`/scenes/${id}`, { caption: e.target.value }) }),
        h("textarea", { class: "sc-prompt", rows: 2, "aria-label": `Scene ${i + 1} visual description`,
                        onchange: (e) => edit("PATCH", `/scenes/${id}`, { visual_prompt: e.target.value }) }, s.visual_prompt),
        h("div", { class: "srow" },
          h("label", {}, "sec ", h("input", { type: "number", class: "sc-dur", min: 1.5, max: 12, step: 0.5, value: s.duration_s,
                                              onchange: (e) => quiet(`/scenes/${id}`, { duration_s: Number(e.target.value) }) })),
          chip, h("span", { class: "grow" }),
          hint,
          h("button", { class: "small", "data-act": "regen", title: "Write this scene again", onclick: () => run("Rewriting scene…", async () => {
            sb = await api("POST", `/storyboards/${sb.id}/scenes/${id}/regenerate`, { instruction: hint.value }); }) }, "↻ Rewrite"),
          h("button", { class: "small", "data-act": "up", disabled: i === 0, "aria-label": "Move up",
                        onclick: () => edit("POST", `/scenes/${id}/move`, { to_index: i - 1 }) }, "↑"),
          h("button", { class: "small", "data-act": "down", disabled: i === sb.scenes.length - 1, "aria-label": "Move down",
                        onclick: () => edit("POST", `/scenes/${id}/move`, { to_index: i + 1 }) }, "↓"),
          h("button", { class: "small", "data-act": "add", title: "Add a scene after this one", onclick: () => edit("POST", "/scenes", { after_id: id }) }, "+"),
          h("button", { class: "small danger", "data-act": "del", "aria-label": "Delete scene", disabled: sb.scenes.length === 1,
                        onclick: () => edit("DELETE", `/scenes/${id}`) }, "✕"))));
  }

  function footer() {
    const ai = sb.mode === "ai", todo = unfinished();
    const row = h("div", { class: "btnrow board-foot" }, h("button", { id: "back", onclick: () => { sb = null; error = ""; draw(); } }, "← New brief"));
    if (ai) {
      const cost = sb.ai.estimate_usd;
      row.append(sb.ai.error ? h("span", { class: "create-error" }, sb.ai.error)
        : h("button", { id: "gen-clips", disabled: !todo.length || working(), onclick: async () => {
            if (!confirm(`Generate ${todo.length} AI clip${todo.length > 1 ? "s" : ""} with ${sb.ai.provider}?\nEstimated cost: about $${cost.toFixed(2)} (an estimate, not a quote).`)) return;
            run("Starting AI clips…", async () => { sb = await api("POST", `/storyboards/${sb.id}/clips`, {}); });
          } }, todo.length ? `Generate ${todo.length} AI clip${todo.length > 1 ? "s" : ""} · ~$${cost.toFixed(2)}` : "All clips ready"));
    }
    row.append(h("span", { class: "grow" }), h("span", { id: "create-note", class: "hint" }, ai && working() ? "AI clips are generating…" : ""),
      h("button", { class: "primary strong", id: "build", disabled: ai && (working() || todo.length > 0),
        onclick: () => run("Building the timeline…", async () => {
          const out = await api("POST", `/storyboards/${sb.id}/timeline`, {});
          loadTimeline(out.timeline); close();
        }) }, "Build timeline →"));
    return row;
  }

  $("#btn-create").onclick = open;
  $("#create-close").onclick = close;
  return { open };
}
