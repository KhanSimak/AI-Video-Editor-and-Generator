// "Create" dialog. Two ways in, same server endpoints (/presets, /storyboards/...):
//   * Quick (default): pick a style, describe the video, press "Make my video". The dialog writes the storyboard,
//     makes the clips if AI is needed, builds the timeline and closes, with plain-language progress.
//   * Edit scenes first: the original storyboard editor (scene cards), for people who want control.
// All the intelligence lives on the server; this file is only the UI.

const EXAMPLES = {       // one-click starting points so nobody faces a blank box
  real_estate: ["Sunny 3-bedroom villa with a private pool, 5 minutes from the beach", "Modern 2BHK apartment with a city view, ready to move in"],
  ecommerce: ["Handmade leather wallet: slim, durable, made to last for years", "Wireless earbuds with 30-hour battery and a charging case"],
  social: ["3 tips to save money from your first salary", "Behind the scenes: how we roast our coffee"],
  marketing: ["Launch of our budgeting app that tracks spending automatically", "Why small businesses should automate their invoices"],
};
const LOOK = { "16:9": "Landscape · YouTube and websites", "9:16": "Vertical · Reels, Shorts and TikTok",
               "4:5": "Portrait · Instagram feed and ads", "1:1": "Square · works in every feed" };
const LENGTHS = [["", "Auto"], ["15", "15 s"], ["30", "30 s"], ["60", "60 s"]];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function initCreate({ h, $, fmt, state, loadTimeline }) {
  const dlg = $("#create"), body = $("#create-body");
  let presets = [], sb = null, busy = false, error = "", pollTimer = null, watchTimer = null, progress = null;
  const known = new Set();                       // photo ids already seen, so new uploads get ticked automatically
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
    for (const a of images()) known.add(a.id);
    draw();
    if (!dlg.open) dlg.showModal();
    clearInterval(watchTimer);                   // photos uploaded while the dialog is open appear and are ticked for you
    watchTimer = setInterval(() => {
      const fresh = images().filter((a) => !known.has(a.id));
      if (!dlg.open || sb || progress || busy || !fresh.length) return;
      for (const a of fresh) { known.add(a.id); brief.photos.add(a.id); }
      draw();
    }, 700);
  }
  function close() { clearTimeout(pollTimer); clearInterval(watchTimer); dlg.close(); }

  function draw() {
    const errBox = h("p", { class: "create-error", id: "create-error", role: "alert" }, error);
    body.replaceChildren(progress ? progressView() : sb ? boardView() : briefView(), errBox);
  }
  async function run(label, fn) {                       // one place for busy state + error display
    if (busy) return;
    busy = true; error = ""; setNote(label);
    try { await fn(); } catch (e) { error = e.message; }
    busy = false; draw();
  }
  function setNote(text) { const n = $("#create-note"); if (n) n.textContent = text; }

  // ------------------------------------------------------------- the brief (quick create)
  const videos = () => state.assets.filter((a) => a.meta?.media === "video");
  function pickPhotos() {                          // the shared upload box also takes video/audio; here only pictures make sense
    const input = $("#upload-input"), all = input.accept;
    input.accept = ".jpg,.jpeg,.png,.webp";
    input.click();
    setTimeout(() => { input.accept = all; }, 0);   // the picker has already opened with the photo filter
  }
  const selected = () => images().filter((a) => brief.photos.has(a.id));
  const aiMode = () => !selected().length || brief.mode === "ai";   // no photo ticked means AI has to make the footage
  const payload = () => {
    const data = { description: brief.description, preset: brief.preset, mode: aiMode() ? "ai" : "standard",
                   photo_asset_ids: selected().map((a) => a.id) };
    if (aiMode() && brief.target) data.target_s = Number(brief.target);
    return data;
  };

  function briefView() {
    const photos = images(), picked = selected().length, ai = aiMode();
    const ready = !!brief.description.trim();
    const wrap = h("div", { class: "create-brief" });
    const preset = presets.find((p) => p.key === brief.preset);
    wrap.append(
      h("h2", {}, "Make a video in one click"),
      h("p", { class: "hint lead" }, "Choose a style, say what it is about, press the button. You can change anything in the editor afterwards."),
      h("h3", {}, "1 · What kind of video?"),
      h("div", { class: "presets", role: "radiogroup", "aria-label": "Video type" },
        presets.map((p) => h("label", { class: "preset" + (brief.preset === p.key ? " on" : ""), "data-preset": p.key },
          h("input", { type: "radio", name: "preset", value: p.key, checked: brief.preset === p.key,
                       onchange: () => { brief.preset = p.key; draw(); } }),
          h("b", {}, p.label), h("span", {}, p.blurb), h("small", {}, LOOK[p.aspect_ratio] || p.aspect_ratio)))),
      h("h3", {}, "2 · What is it about?"),
      h("textarea", { id: "brief-text", rows: 3, maxlength: 2000, value: brief.description, "aria-label": "Describe the video",
        placeholder: "Describe the product, property or idea in a sentence or two",
        oninput: (e) => { brief.description = e.target.value; const on = !!brief.description.trim();
                          $("#brief-go").disabled = !on; $("#brief-edit").disabled = !on; } }),
      h("div", { class: "examples" }, h("small", {}, "Need an idea? "),
        (EXAMPLES[brief.preset] || []).map((ex, i) => h("button", { type: "button", class: "ex", "data-example": i,
          onclick: () => { brief.description = ex; draw(); } }, ex))),
      h("h3", {}, "3 · Photos"));
    if (photos.length) {
      wrap.append(
        h("div", { class: "photo-pick" }, photos.map((a) => h("label", { class: "pick", title: a.meta.name },
          h("input", { type: "checkbox", "data-asset": a.id, checked: brief.photos.has(a.id),
                       onchange: (e) => { e.target.checked ? brief.photos.add(a.id) : brief.photos.delete(a.id); draw(); } }),
          h("img", { src: `/assets/${a.id}/file`, alt: a.meta.name, loading: "lazy" })))),
        h("p", { class: "hint", id: "photo-note" }, picked && !ai
          ? `We'll turn ${picked === 1 ? "your photo" : `your ${picked} photos`} into the video, one scene each. Free, no AI needed. Untick any you don't want.`
          : picked ? "AI will make the clips from your photos (this costs money)."
                   : "No photo ticked, so AI will make the footage (this costs money). Tick a photo to make it free."));
    } else {
      wrap.append(h("div", { class: "nophotos" },
        h("p", { class: "hint", id: "photo-note" },
          (videos().length ? `You have ${videos().length} video${videos().length > 1 ? "s" : ""} in your library, but Quick create makes videos from photos. Add your own videos to the timeline with “+ Clip” in the Library. ` : "")
          + "No photos yet. Upload some and we'll turn them into a free video, or carry on and AI will make the footage for you (this costs money)."),
        h("button", { type: "button", id: "brief-upload", onclick: pickPhotos }, "Upload photos")));
    }
    if (ai) {                                             // length only matters when AI invents the scenes
      wrap.append(h("div", { class: "lenrow" }, h("span", {}, "Length"),
        h("div", { class: "seg", role: "radiogroup", "aria-label": "Video length" }, LENGTHS.map(([v, l]) =>
          h("button", { type: "button", class: "seg-b" + (brief.target === v ? " on" : ""), "data-len": v,
                        "aria-pressed": String(brief.target === v), onclick: () => { brief.target = v; draw(); } }, l)))));
    }
    wrap.append(h("details", { class: "more" }, h("summary", {}, "More options"),
      h("label", { class: "field" }, h("span", {}, "How to make the video"),
        h("select", { id: "brief-mode", disabled: !picked, onchange: (e) => { brief.mode = e.target.value; draw(); } },
          h("option", { value: "standard", selected: !ai }, "Animate my photos (free)"),
          h("option", { value: "ai", selected: ai }, "AI: generate video clips (costs money)")))));
    wrap.append(h("div", { class: "btnrow" },
      h("button", { onclick: close }, "Cancel"),
      h("span", { class: "grow" }),
      h("button", { id: "brief-edit", disabled: !ready, title: "Write the storyboard and review every scene before making the video",
        onclick: () => run("Writing your storyboard…", async () => { sb = await api("POST", "/storyboards", payload()); }) }, "Edit scenes first"),
      h("button", { class: "primary strong", id: "brief-go", disabled: !ready, onclick: makeIt }, "✨ Make my video"),
      h("span", { id: "create-note", class: "hint" }, "")));
    return wrap;
  }

  // ------------------------------------------------------------- make it: storyboard -> clips -> timeline
  function progressView() {
    const wrap = h("div", { class: "create-progress", role: "status", "aria-live": "polite" });
    wrap.append(h("h2", {}, "Making your video…"),
      h("ol", { class: "steps", id: "progress-steps" }, progress.steps.map((label, i) =>
        h("li", { class: i < progress.at ? "done" : i === progress.at ? "now" : "" }, label,
          i === progress.at && progress.note ? h("small", {}, ` · ${progress.note}`) : null))),
      h("p", { class: "hint" }, "Photo videos take under a minute. AI clips can take a few minutes. You can close this window; your storyboard is saved."),
      h("div", { class: "btnrow" }, h("button", { id: "progress-cancel", onclick: close }, "Close")));
    return wrap;
  }
  const step = (i, note = "") => { progress.at = i; progress.note = note; draw(); };

  async function makeIt() {
    if (busy) return;
    busy = true; error = "";
    const ai = aiMode();
    progress = { steps: ["Writing your script and scenes", ...(ai ? ["Making your video clips"] : []), "Putting your video together"], at: 0, note: "" };
    draw();
    try {
      sb = await api("POST", "/storyboards", payload());
      if (ai) {
        if (sb.ai.error) throw new Error(`${sb.ai.error} You can tick a photo to make this video for free.`);
        const todo = unfinished().length;
        if (!confirm(`Make ${todo} AI clip${todo > 1 ? "s" : ""} with ${sb.ai.provider}?\nEstimated cost: about $${sb.ai.estimate_usd.toFixed(2)} (an estimate, not a quote).`)) {
          progress = null; busy = false; draw(); return;             // storyboard stays saved; shown below
        }
        step(1, "starting");
        sb = await api("POST", `/storyboards/${sb.id}/clips`, {});
        while (working()) {
          const done = sb.scenes.filter((s) => s.clip && s.clip.state === "done").length;
          step(1, `${done} of ${sb.scenes.length} clips ready`);
          await sleep(1500);
          if (!dlg.open) { progress = null; busy = false; return; }  // closed: clips keep going, reopen to continue
          sb = await api("GET", `/storyboards/${sb.id}`);
        }
        if (unfinished().length) throw new Error("Some clips could not be made. Check the scenes below and try again.");
      }
      step(progress.steps.length - 1);
      const out = await api("POST", `/storyboards/${sb.id}/timeline`, {});
      progress = null; sb = null; busy = false;
      loadTimeline(out.timeline); close();
      return;
    } catch (e) { error = e.message; }
    progress = null; busy = false; draw();                          // any failure leaves you in the scene editor with the work saved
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
    const row = h("div", { class: "btnrow board-foot" }, h("button", { id: "back", onclick: () => { sb = null; error = ""; draw(); } }, "← Back"));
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
