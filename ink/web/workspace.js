"use strict";

const PROJECTS = "/api/projects";
function projectSummary(p) {
  return "v" + p.revision + " · " + p.ratio + " · " + p.clips + " clips · " +
    duration(p.duration_ms / 1000) + " · " + new Date(p.saved_at).toLocaleString();
}

async function openWorkspace(id) {
  let limits;
  try {
    limits = await api(PROJECTS + "/capabilities");
  } catch (error) {
    if (error.status !== 404) throw error;
    return el("section", { class: "overview" }, el("h1", { text: "Editor update needed" }),
      el("p", { text: "Restart ink serve on the host, then reopen the editor." }),
      el("button", { class: "btn", text: "Try again", onclick: () => render() }));
  }
  if (limits.schema !== 1 || limits.timebase !== 1000) throw new Error("Update the studio to open this project format.");
  if (id) {
    if (!/^p_[0-9a-f]{16}$/.test(id)) throw new Error("Invalid project address.");
    return workspaceScreen(await api(PROJECTS + "/" + id), limits);
  }
  const list = el("div", { class: "types" });
  const name = el("input", { class: "text", maxlength: limits.max_name, placeholder: "Untitled sequence",
    "aria-label": "New project name" });
  const create = el("button", { class: "btn", text: "Create project" });
  const status = el("p", { role: "alert" });
  const form = el("form", { onsubmit: async event => {
    event.preventDefault();
    if (create.disabled) return;
    create.disabled = true;
    try {
      const project = await api(PROJECTS, { json: { name: name.value || "Untitled sequence" } });
      location.hash = "#/workspace/" + project.id;
    } catch (error) { status.textContent = error.message; }
    finally { create.disabled = false; }
  } }, name, create);
  const root = el("section", { class: "project-picker overview" },
    el("h1", {}, "Editor ", el("em", {}, "projects")), form, status,
    el("div", { class: "row" }, el("h2", { text: "Saved sequences" }),
      el("a", { href: "#/library", text: "Post library →" })), list);
  let request = 0;
  root.refreshProjects = async () => {
    const mine = ++request;
    try {
      const projects = await api(PROJECTS);
      if (mine !== request) return;
      const focus = list.querySelector(":focus")?.href;
      list.replaceChildren(...projects.map(p => el("a", { class: "type", href: "#/workspace/" + p.id },
        el("span", { class: "t" }, el("strong", { text: p.name || "Untitled sequence" }),
          el("span", { class: "small", text: projectSummary(p) })), "→")));
      if (!projects.length) list.append(el("p", { class: "muted", text: "Create your first sequence above." }));
      if (focus) [...list.children].find(a => a.href === focus)?.focus({ preventScroll: true });
    } catch (error) {
      if (error instanceof NotPaired) { if (!root.isConnected) throw error; }
      status.textContent = error.message;
    }
  };
  root.canLeave = () => !create.disabled;
  root.dispose = () => { request++; };
  await root.refreshProjects();
  return root;
}

function workspaceScreen(project, limits, previewOnly = false) {
  const studioSession = {
    project_id: project.id, mode: "Video", selected: 0, time: 0, undo: [], redo: [], dirty: false,
  };
  const state = studioSession;
  const basePath = PROJECTS + "/" + state.project_id;
  function readProject(doc) {
    const track = doc.tracks[0];
    Object.assign(state, { revision: doc.revision, track_id: track.id, name: doc.name, ratio: doc.ratio,
      assets: doc.assets, clips: track.clips, selected: 0, time: 0, dirty: false, undo: [], redo: [] });
  }
  readProject(project);
  const modes = ["Video", "Clipping", "Photo", "Design", "Audio", "Motion"];
  const root = el("section", { class: "workspace" });
  const life = new AbortController();
  const button = (text, onclick, cls = "") => el("button", { type: "button", class: cls, text, onclick });
  const link = (text, path) => el("a", { text, href: "#/" + path });
  const row = (...kids) => el("div", { class: "ws-row" }, ...kids);
  const hint = text => el("p", { text });
  const clock = time => Math.floor(time / 60) + ":" + (time % 60).toFixed(2).padStart(5, "0");
  const selected = () => state.clips[state.selected];
  const card = { id: null, name: "Title card", kind: "card" };
  const asset = clip => clip.asset_id === null ? card : state.assets.find(item => item.id === clip.asset_id);
  const newClipId = () => "c_" + crypto.randomUUID().replaceAll("-", "");
  const length = clip => (clip.out_ms - clip.in_ms) / 1000;
  const offset = index => state.clips.slice(0, index).reduce((sum, c) => sum + length(c), 0);
  const total = () => offset(state.clips.length);
  const notice = el("div", { class: "ws-note", role: "status" });
  const canvas = el("div", { class: "ws-canvas" });
  const title = el("div", { class: "ws-title" });
  const play = button("Play", toggle, "primary");
  const readout = el("output");
  const ruler = el("input", { type: "range", min: 0, step: "any", "aria-label": "Timeline position" });
  const tracks = el("div", { class: "ws-tracks" });
  const bin = el("div", { class: "ws-bin" });
  const inspector = el("div", { class: "ws-inspector" });
  const modesBar = el("nav", { class: "ws-modes", "aria-label": "Workspace" });
  const undo = button("↶ Undo", () => restore(state.undo, state.redo));
  const redo = button("↷ Redo", () => restore(state.redo, state.undo));
  const split = button("Split", splitHere);
  const name = el("input", { value: state.name, maxlength: 80, "aria-label": "Sequence name",
    oninput: e => { state.name = e.target.value; changedCut(); } });
  const ratio = el("select", { "aria-label": "Canvas aspect ratio", onchange: () => {
    remember(); state.ratio = ratio.value; renderCut();
  } }, limits.ratios.map(text => el("option", { text })));
  const input = el("input", { type: "file", multiple: true, hidden: true,
    accept: "video/*,image/png,image/jpeg,image/webp,audio/*", onchange: () => {
      importFiles([...input.files]); input.value = "";
    } });
  const importButton = () => button("+ Import", () => input.click(), "primary");
  const media = el("video", { playsinline: true, preload: "metadata", "aria-label": "Selected media" });
  media.onerror = () => {
    pause();
    notice.textContent = "Could not load the source. Check your host connection or import a supported file.";
  };
  const image = el("img", { alt: "Selected photograph" });
  const empty = el("div", { class: "ws-empty" }, el("strong", { text: "Start a sequence" }),
    hint("Drop files here to copy them to the studio host."), row(importButton(), button("Add title card", addCard)));
  let playing = false, raf, lastTick, loaded, pane = "Inspect", busy = false;
  let sources = [], sourceError = "";
  const paneBar = row(...["Inspect","AI Editor","History"].map(text => button(text, () => {
    pane = text; showInspector();
  })));
  const library = el("section", { class: "ws-library" },
    row(el("h2", { text: "Media" }), importButton()), input, bin);
  const stage = el("section", { class: "ws-stage" },
    row(name, ratio), el("div", { class: "ws-mat" }, canvas),
    row(button("−1s", () => seek(state.time - 1)), play, button("+1s", () => seek(state.time + 1)), readout), notice);
  const tools = el("section", { class: "ws-tools" }, paneBar, inspector);
  const timeline = el("section", { class: "ws-timeline" },
    row(el("h2", { text: "Timeline" }), undo, redo, split), ruler, tracks);
  const tabs = el("div", { class: "ws-tabs" });
  for (const [text, id] of [["Media","library"],["Timeline","timeline"],["Tools","tools"]]) {
    tabs.append(button(text, () => switchTab(id)));
  }
  function switchTab(id) {
    root.dataset.tab = id;
    [...tabs.children].forEach((b, i) => b.setAttribute("aria-pressed", String(["library","timeline","tools"][i] === id)));
  }
  let saving = false, checking = 0, remoteRevision = 0, timer;
  const saveButton = button("Save", () => save(), "primary");
  const status = el("span", { role: "status" });
  const conflict = row(button("Load newer", () => refresh(true)),
    button("Save mine over it", () => {
      if (confirm("Save this cut over v" + remoteRevision + "? The other revision stays in History.")) save(remoteRevision);
    }));
  const path = basePath + "/renders";
  const choices = el("div", { class: "ws-results" });
  const errors = el("div", { role: "alert" });
  const results = el("div", { class: "ws-results", role: "status" });
  const heading = el("h2", { id: "ws-output-title" });
  const dialog = el("dialog", { class: "ws-output", "aria-labelledby": heading.id },
    row(heading, button("Close", () => dialog.close())), choices, errors, results);
  const preview = button("Preview", () => submit("preview"));
  const exportButton = button("Export", () => review(state));
  const videos = button("Videos", () => openOutput("Videos"));
  const output = row(preview, exportButton, videos);
  output.hidden = !limits.render;
  videos.hidden = true;
  let posting = false, generation = 0;
  function openOutput(title) {
    pause();
    heading.textContent = title;
    choices.replaceChildren();
    errors.textContent = "";
    if (!dialog.open) dialog.showModal();
  }
  dialog.onclose = () => {
    choices.replaceChildren();
    results.querySelector("video")?.pause();
  };
  function review({ revision, clips, assets }) {
    openOutput("Export · v" + revision);
    const used = new Set(clips.map(c => c.asset_id));
    const sounds = assets.filter(a => a.kind === "audio" && used.has(a.id));
    const warning = hint("");
    const checks = sounds.map(sound => {
      const check = el("input", { type: "checkbox", value: sound.id, onchange: warn });
      choices.append(el("label", {}, el("strong", { text: sound.name }), check, "This is my own reading"));
      return check;
    });
    function warn() {
      const silent = sounds.filter((_, i) => !checks[i].checked);
      warning.textContent = silent.length ? "Preview plays these files, but they'll be silent in the exported video: " +
        silent.map(a => a.name).join(", ") : "";
    }
    warn();
    const send = button("Export video", () => {
      if (exportButton.disabled) { errors.textContent = "Save your changes first."; return; }
      submit("export", revision, checks.filter(c => c.checked).map(c => c.value));
    }, "primary");
    choices.append(warning, send);
    (checks[0] || send).focus();
  }
  async function submit(kind, revision = state.revision, own_audio = []) {
    if (posting) return;
    openOutput((kind === "preview" ? "Preview" : "Export") + " · v" + revision);
    posting = true;
    indicate();
    choices.append(hint("Requesting video…"));
    try {
      const record = await api(path, { json: { revision, kind, own_audio }, signal: life.signal });
      if (life.signal.aborted) return;
      display([record], false);
      listRenders();
    } catch (error) {
      errors.textContent = error.message;
      if (!dialog.open) notice.textContent = error.message;
    } finally {
      choices.replaceChildren();
      posting = false;
      indicate();
    }
  }
  async function retry(r) {
    if (preview.disabled) { errors.textContent = "Save your changes first."; return; }
    if (r.kind === "preview") return submit(r.kind, r.revision);
    try {
      const doc = await api(basePath + "/revisions/" + r.revision, { signal: life.signal });
      if (dialog.open) review({ ...doc, clips: doc.tracks[0].clips });
    } catch (error) { errors.textContent = error.message; }
  }
  function display(records, full = true) {
    const active = records.find(r => ["queued", "running"].includes(r.state));
    videos.hidden = !records.length;
    videos.textContent = active ? progress(active) : "Videos";
    if (full) {
      for (const node of [...results.children]) {
        if (!records.some(r => r.id === node.dataset.id)) node.remove();
      }
    }
    for (const r of records) {
      let item = [...results.children].find(node => node.dataset.id === r.id);
      if (!item) {
        item = el("section", { "data-id": r.id });
        results.append(item);
      }
      if (item.dataset.state === "done") continue;
      item.dataset.state = r.state;
      const title = (r.kind === "preview" ? "Preview" : "Export") + " · v" + r.revision;
      item.replaceChildren(el("h3", { text: title }));
      if (r.state === "done") {
        if (r.kind === "preview") {
          item.append(el("video", { controls: true, playsinline: true, preload: "none", src: r.url }));
        } else {
          item.append(el("a", { href: r.url + "?download=1", download: true, text: "Download MP4" }));
          if (r.silenced.length) item.append(hint("Silent in this export: " +
            r.silenced.map(id => state.assets.find(a => a.id === id)?.name || id).join(", ")));
        }
      } else if (r.state === "error" || r.state === "interrupted") {
        item.append(hint(r.state === "error" ? "Error: " + r.error : "Interrupted when the studio closed."),
          button("Retry", () => retry(r)));
      } else item.append(hint(progress(r)));
    }
  }
  function progress(r) {
    return (r.kind === "preview" ? "Preview" : "Export") +
      (r.state === "queued" ? " queued" : " running · " + Math.round(r.share * 100) + "%");
  }
  async function listRenders() {
    if (!limits.render) return;
    const mine = ++generation;
    try {
      const records = await api(path, { signal: life.signal });
      if (mine === generation && !life.signal.aborted) display(records);
    } catch (error) {
      if (mine !== generation || life.signal.aborted) return;
      videos.hidden = false;
      errors.textContent = notice.textContent = error.message;
    }
  }
  const projectBar = el("div", { class: "ws-project" }, link("← Projects", "workspace"), status, conflict, saveButton, output);
  function content() {
    return { name: state.name, ratio: state.ratio, tracks: [{ id: state.track_id, kind: "sequence", clips: state.clips }] };
  }
  let baseline = JSON.stringify(content());
  function indicate() {
    if (assistant) assistant.update();
    saveButton.disabled = busy || saving || !state.dirty || !!remoteRevision;
    preview.disabled = exportButton.disabled = saving || busy || posting || state.dirty || !!remoteRevision || !state.clips.length;
    conflict.hidden = !remoteRevision || saving || busy;
    status.textContent = saving ? "Saving…" : busy ? "Importing…" : remoteRevision ?
      "Another device saved v" + remoteRevision + ". Your changes are still here." :
      (state.dirty ? "Unsaved changes · " : "Saved · ") + "v" + state.revision;
  }
  function changedCut() {
    state.dirty = JSON.stringify(content()) !== baseline;
    indicate();
  }
  function load(doc) {
    pause(); readProject(doc); name.value = state.name; loaded = null; aiPanels.clear();
    baseline = JSON.stringify(content()); remoteRevision = 0;
    notice.textContent = "";
    renderCut();
  }
  function handleError(error) {
    if (error.status === 409 && error.currentRevision) remoteRevision = error.currentRevision;
    else notice.textContent = error.message;
  }
  async function save(revision = state.revision) {
    if (busy || saving || !state.dirty) return;
    saving = true; checking++; indicate();
    const sent = JSON.stringify(content());
    try {
      const doc = await api(basePath, { method: "PUT", json: { base_revision: revision, ...content() } });
      state.revision = doc.revision; baseline = sent; remoteRevision = 0;
      notice.textContent = "Saved to the studio.";
    } catch (error) { handleError(error); }
    finally {
      saving = false; changedCut(); refresh();
      if (pane === "History") showInspector();
    }
  }
  async function refresh(force = false) {
    if (busy || saving || life.signal.aborted) return;
    const mine = ++checking;
    try {
      const doc = await api(basePath, { signal: life.signal });
      if (mine !== checking || life.signal.aborted || doc.revision < state.revision) return;
      if (force && state.dirty && !confirm("Discard your unsaved changes and open v" + doc.revision + "?")) return;
      if (force || (doc.revision > state.revision && !state.dirty)) return load(doc);
      if (doc.revision > state.revision) remoteRevision = doc.revision;
      if (JSON.stringify(state.assets) !== JSON.stringify(doc.assets)) {
        const before = selected() && asset(selected());
        state.assets = doc.assets;
        showBin();
        if (before && before.status !== asset(selected()).status) {
          pause(); loaded = null; paint(); showInspector();
        }
      }
      indicate();
    } catch (error) { if (!life.signal.aborted) handleError(error); }
  }
  root.refreshProjects = () => {
    assistant?.list();
    listRenders();
    clearTimeout(timer);
    timer = setTimeout(() => refresh(), 200);
  };
  root.canLeave = () => {
    if (saving || busy) { notice.textContent = "Wait for the current request to finish."; return false; }
    return !state.dirty || confirm("Leave without saving this sequence?");
  };
  window.addEventListener("beforeunload", event => {
    if (state.dirty || saving || busy) { event.preventDefault(); event.returnValue = true; }
  }, { signal: life.signal });
  async function restoreVersion(n) {
    if (saving || busy || !confirm("Restore v" + n + " as a new revision?" +
      (state.dirty ? " Unsaved changes will be discarded." : ""))) return;
    saving = true; checking++; root.inert = true; indicate();
    try {
      load(await api(basePath + "/revisions/" + n + "/restore", { json: { base_revision: state.revision } }));
    } catch (error) { handleError(error); }
    finally { saving = false; root.inert = false; indicate(); refresh(); }
  }
  async function historyList(container) {
    try {
      const versions = await api(basePath + "/revisions", { signal: life.signal });
      container.replaceChildren(...versions.map(v => {
        const action = button((v.revision === state.revision ? "Current · " : "Restore · ") + projectSummary(v),
          () => restoreVersion(v.revision));
        action.disabled = v.revision === state.revision;
        return action;
      }));
    } catch (error) { container.textContent = error.message; }
  }
  root.append(dialog, projectBar, modesBar, stage, tabs, library, tools, timeline);
  switchTab("library");
  for (const text of modes) modesBar.append(button(text, () => {
    state.mode = text; pane = "Inspect"; switchTab("tools"); showInspector();
  }));
  function snapshot() {
    return { clips: structuredClone(state.clips), selected: state.selected, time: state.time, ratio: state.ratio };
  }
  function remember() {
    pause(); state.undo.push(snapshot());
    if (state.undo.length > 60) state.undo.shift();
    state.redo.length = 0;
  }
  function restore(from, to) {
    if (!from.length) return;
    pause(); to.push(snapshot()); Object.assign(state, from.pop()); renderCut();
  }
  function appendClip(item) {
    if (state.clips.length >= limits.max_clips) { notice.textContent = "This sequence is full."; return; }
    remember();
    state.selected = state.clips.length;
    state.time = total();
    state.clips.push({ id: newClipId(), asset_id: item.id, in_ms: 0, out_ms: item.duration_ms ?? 5000,
      props: Object.fromEntries(Object.entries(limits.props).map(([key, spec]) => [key, spec.default])) });
    renderCut();
  }
  function addCard() {
    state.mode = "Design"; pane = "Inspect"; appendClip(card); switchTab("tools");
    inspector.querySelector("textarea")?.focus();
  }
  async function ingest(items) {
    if (busy || saving) { notice.textContent = "Wait for the current request to finish."; return; }
    busy = true; checking++; indicate();
    const errors = [];
    try {
      for (const entry of items) {
        if (life.signal.aborted) break;
        notice.textContent = "Adding " + entry.name;
        try {
          if (entry.size > limits.max_import_bytes) throw new Error("File exceeds the studio import limit.");
          const item = entry instanceof File ?
            await api(basePath + "/assets?name=" + enc(entry.name), { method: "POST", body: entry }) :
            await api(basePath + "/assets/reference", { json: entry.reference });
          if (!state.assets.some(a => a.id === item.id)) state.assets.push(item);
          appendClip(item);
        } catch (error) { errors.push(entry.name + " — " + error.message); }
      }
    } finally {
      busy = false; indicate(); showBin();
      notice.textContent = errors.join(" ") || "Media added. Save the sequence to keep your timeline changes.";
      refresh();
    }
  }
  function importFiles(files) {
    if (files.length) ingest(files);
  }
  function showBin() {
    const items = state.assets.map(item => {
      const add = button("+", () => appendClip(item));
      add.disabled = item.status === "missing";
      add.setAttribute("aria-label", "Append " + item.name);
      const choose = button((add.disabled ? "Missing · " : "") + item.name, () => {
        const index = state.clips.findIndex(c => c.asset_id === item.id);
        if (index >= 0) seek(offset(index));
        else if (!add.disabled) appendClip(item);
      });
      choose.title = choose.textContent;
      return row(choose, add);
    });
    const recordings = sources.map(job => row(button(job.title, () => ingest([{ name: job.title,
      reference: { job: job.slug } }])), link("Edit", "job/" + enc(job.slug))));
    const videos = shelf.map(v => button(v.name, () => ingest([{ name: v.name, reference: { video: v.id } }])));
    bin.replaceChildren(hint("Imports copy files to the host and use disk space. Recordings and folder videos link to their originals."),
      el("h3", { text: "Project media · " + items.length }), ...items, button("+ Title card", addCard),
      el("h3", { text: "Studio recordings" }), hint(sourceError || "Select a recording to add its source."),
      ...recordings, link("Browse posts →", "library"), el("h3", { text: "Folder videos" }),
      ...videos, link("Manage folders →", "videos"));
  }
  let shelf = [];
  if (!previewOnly) api("/api/videos", { signal: life.signal }).then(result => {
    shelf = result.videos || []; showBin();
  }).catch(() => { if (!life.signal.aborted) notice.textContent = "Could not load folder videos."; });
  if (!previewOnly) api("/api/jobs", { signal: life.signal }).then(jobs => {
    sources = jobs.filter(j => j.content_type === CLIP && !j.from && !["queued","running","error"].includes(j.state));
    if (!sources.length) sourceError = "No processed recordings yet.";
    showBin();
  }).catch(() => { sourceError = "Projects unavailable. Check your host connection."; showBin(); });

  function pause() {
    playing = false; cancelAnimationFrame(raf); media.pause(); play.textContent = "Play";
  }
  function seek(value, resume = false) {
    pause();
    if (!selected()) return;
    state.time = Math.min(total(), Math.max(0, value));
    let index = 0, end = length(state.clips[0]);
    while (index + 1 < state.clips.length && state.time >= end) end += length(state.clips[++index]);
    const changed = state.selected !== index;
    state.selected = index;
    paint();
    if (changed && !previewOnly) { showInspector(); showTracks(); }
    if (resume && !play.disabled && state.time < total()) toggle();
  }
  ruler.oninput = () => seek(+ruler.value);
  function toggle() {
    if (playing) return pause();
    if (!selected() || play.disabled) return;
    if (state.time >= total()) seek(0);
    playing = true; play.textContent = "Pause"; lastTick = performance.now();
    if (loaded?.kind === "video" || loaded?.kind === "audio") media.play().catch(error => {
      if (error.name !== "AbortError") { pause(); notice.textContent = "Playback unavailable. Check the source file."; }
    });
    raf = requestAnimationFrame(tick);
  }
  function tick(now) {
    if (!playing) return;
    const clip = selected(), start = offset(state.selected);
    const timed = ["video","audio"].includes(loaded.kind);
    const time = timed ? start + Math.max(0, media.currentTime - clip.in_ms / 1000) : state.time + (now - lastTick) / 1000;
    lastTick = now;
    if (time >= start + length(clip) || (timed && media.ended)) {
      const next = state.clips[state.selected + 1];
      if (timed && !media.ended && next?.asset_id === clip.asset_id && next.in_ms === clip.out_ms) {
        // Adjacent halves of one shot share the decoder and the playback clock.
        state.selected++;
        state.time = time;
        stylePreview(); showTracks(); showInspector();
        raf = requestAnimationFrame(tick);
        return;
      }
      return seek(start + length(clip), true);
    }
    state.time = time; updateClock(); raf = requestAnimationFrame(tick);
  }
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); }, { signal: life.signal });
  function updateClock() {
    const c = selected(), t = state.time - offset(state.selected);
    readout.textContent = clock(state.time) + " / " + clock(total());
    ruler.value = state.time;
    tracks.style.setProperty("--head-number", total() ? state.time / total() : 0);
    split.disabled = !c || state.clips.length >= limits.max_clips || t < 0.05 || length(c) - t < 0.05;
    if (!c) return;
    const factor = Math.max(0, Math.min(1, t / (c.props.fade_ms / 1000), (length(c) - t) / (c.props.fade_ms / 1000)));
    title.style.opacity = c.props.motion === "None" ? 1 : factor;
    title.style.transform = "translateY(" + (-50 + (c.props.motion === "Rise" ? 45 * (1 - factor) : 0)) + "%)";
  }
  function stylePreview() {
    const c = selected();
    if (!c) return;
    const picture = loaded.kind === "image" ? image : media;
    media.volume = c.props.volume / 100;
    picture.style.objectFit = c.props.fit;
    picture.style.transform = "scale(" + c.props.scale / 100 + ")";
    picture.style.filter = "brightness(" + c.props.brightness + "%) contrast(" + c.props.contrast + "%) saturate(" + c.props.saturation + "%)";
    canvas.style.backgroundColor = c.props.background;
    title.textContent = c.props.text;
    title.style.color = c.props.color; title.style.fontSize = c.props.size + "cqw"; title.style.top = c.props.y + "%";
    updateClock();
  }
  function paint() {
    const c = selected();
    ratio.value = state.ratio;
    canvas.style.setProperty("--ratio", state.ratio.split(":").reduce((a,b) => a / b));
    play.disabled = ruler.disabled = !c;
    ruler.max = total() || 1;
    if (!c) {
      loaded = null; media.removeAttribute("src"); media.load(); canvas.style.backgroundColor = "";
      canvas.replaceChildren(empty); updateClock(); return;
    }
    const item = asset(c);
    if (item.status === "missing") {
      media.removeAttribute("src"); media.load();
      loaded = item; play.disabled = true;
      canvas.style.backgroundColor = "#202844";
      canvas.replaceChildren(el("strong", { text: "Missing media · " + item.name }));
      updateClock(); return;
    }
    if (loaded !== item) {
      loaded = item;
      canvas.replaceChildren();
      if (item.kind === "image") {
        image.onerror = () => { notice.textContent = "Could not preview the image. Check the original or reconnect."; };
        image.src = item.url; canvas.append(image);
      }
      if (["video","audio"].includes(item.kind)) {
        media.src = item.url; media.hidden = item.kind === "audio"; canvas.append(media);
        if (media.hidden) canvas.append(el("strong", { text: "Audio" }));
      }
      canvas.append(title);
    }
    if (["video","audio"].includes(item.kind)) media.currentTime = c.in_ms / 1000 + state.time - offset(state.selected);
    stylePreview();
  }
  function splitHere() {
    if (split.disabled) return;
    remember();
    const c = selected(), cut = c.in_ms + Math.round((state.time - offset(state.selected)) * 1000);
    state.clips.splice(state.selected + 1, 0, { ...structuredClone(c), id: newClipId(), in_ms: cut }); c.out_ms = cut;
    state.selected++; state.time = offset(state.selected); renderCut();
  }
  function reorder(from, to) {
    remember();
    const [c] = state.clips.splice(from, 1);
    if (to !== null) { state.selected = to; state.clips.splice(to, 0, c); }
    state.selected = Math.max(0, Math.min(state.selected, state.clips.length - 1));
    state.time = offset(state.selected); renderCut();
  }
  function showTracks() {
    tracks.replaceChildren();
    if (!selected()) { tracks.append(hint("Add media or a title card to begin.")); return; }
    for (const track of ["Title","Picture","Sound"]) {
      const lane = el("div", { class: "ws-lane", "aria-label": track });
      state.clips.forEach((c, i) => {
        const item = asset(c);
        const label = track === "Title" ? c.props.text : track === "Sound" ?
          (["audio","video"].includes(item.kind) ? c.props.volume + "%" : "") : item.name;
        const film = track === "Picture" && ["video","image"].includes(item.kind);
        const segment = button(film ? "" : label || "—", () => {
          seek(offset(i)); state.mode = track === "Title" ? "Design" : track === "Sound" ? "Audio" : "Video";
          pane = "Inspect"; switchTab("tools"); showInspector();
        });
        segment.style.flex = length(c) + " 1 0px";
        if (film) {
          const frames = Math.max(1, Math.round(24 * length(c) / total()));
          segment.classList.add("ws-film");
          for (let n = 0; n < frames; n++) segment.append(el("img", { alt: "", draggable: "false", src: item.kind === "image" ?
            item.url : item.url.replace(/media$/, "thumb?at_ms=" + Math.round(c.in_ms + (c.out_ms - c.in_ms) * (n + .5) / frames)) }));
        }
        segment.title = track + " " + (i + 1) + " · " + (label || "Empty") + " · " + clock(length(c));
        segment.setAttribute("aria-label", segment.title);
        segment.setAttribute("aria-pressed", String(i === state.selected));
        segment.draggable = true;
        segment.ondragstart = event => {
          pause();
          event.dataTransfer.setData("application/x-ink-segment", String(i));
        };
        segment.ondrop = event => {
          const from = event.dataTransfer.getData("application/x-ink-segment");
          if (!/^\d+$/.test(from)) return;
          event.stopPropagation(); event.preventDefault();
          if (+from !== i && state.clips[+from]) reorder(+from, i);
        };
        segment.classList.toggle("vacant", !label);
        lane.append(segment);
      });
      tracks.append(row(el("span", { text: track }), lane));
    }
  }
  function field(label, key, options) {
    const c = selected();
    const timed = key === "in_ms" || key === "out_ms";
    const props = timed ? c : c.props;
    const value = timed || key === "fade_ms" ? props[key] / 1000 : props[key];
    const control = Array.isArray(options) ? el("select", {}, options.map(text => el("option", { text }))) :
      key === "text" ? el("textarea", { rows: 3, placeholder: "Type a title" }) : el("input", options);
    control.value = value;
    const output = el("span", { text: control.type === "range" ? value : "" });
    let saved = false;
    control.oninput = () => {
      if (control.type === "number") return;
      if (!saved) remember();
      saved = true;
      props[key] = key === "fade_ms" ? Math.round(+control.value * 1000) :
        control.type === "range" ? +control.value : control.value;
      changedCut();
      if (control.type === "range") output.textContent = control.value;
      undo.disabled = false; redo.disabled = true; stylePreview(); showTracks();
    };
    control.onchange = () => {
      saved = false;
      if (control.type !== "number") return;
      if (!control.value || !control.checkValidity()) { control.value = value; return; }
      remember(); props[key] = Math.round(+control.value * 1000); state.time = offset(state.selected); renderCut();
    };
    return el("label", {}, row(label, output), control);
  }
  function timelineAssistant() {
    const url = basePath + "/proposals";
    const { signal } = life;
    const who = el("select", { "aria-label": "Timeline editor", onchange: models });
    const model = el("select", { "aria-label": "Timeline model" });
    const request = el("textarea", { rows: 3, placeholder: "Trim the opening by one second." });
    const send = button("Ask for changes", ask, "primary");
    const message = el("p", { role: "alert" });
    const progress = el("p", { role: "status" });
    const cards = el("div", { class: "ws-ai" });
    const disclosure = "Your request, timeline (order, times, settings and clip text), each file’s kind and length, " +
      "the words heard in your videos and sounds with their timings, and up to 16 small still frames from the videos. The video and sound files, file names and project name stay on the laptop.";
    const panel = el("div", { class: "ws-ai ws-proposals" },
      el("h3", { text: "Change this timeline" }), hint("Review each proposal before applying it to the timeline on screen."),
      row(who, model), el("label", {}, "What should change?", request), hint(disclosure), progress, send, message, cards);
    let editors = [], records = [], pending = false, serial = 0, poll, shownRevision;
    function models() {
      const editor = editors.find(e => e.id === who.value);
      model.replaceChildren(...(editor?.models || []).map(m => el("option", { value: m.id, text: m.name || m.label || m.id })));
      if (editor?.model) model.value = editor.model;
      model.hidden = !model.length;
    }
    api("/api/editors", { signal }).then(data => {
      editors = data.editors;
      who.replaceChildren(...editors.map(e => el("option", { value: e.id, text: EDITORS[e.id] || e.name })));
      models(); update();
    }).catch(error => { message.textContent = error.message; });

    function update() {
      const blocked = saving || busy || state.dirty || !!remoteRevision;
      send.disabled = blocked || pending || !who.value;
      progress.textContent = blocked ? "Save or resolve changes first." : pending ? "Sending…" :
        !who.value ? "No editor available yet." : "Saved timeline · v" + state.revision;
      for (const b of cards.querySelectorAll("[data-revision]")) {
        b.disabled = blocked || Number(b.dataset.revision) !== state.revision;
      }
    }
    function retry(p) {
      request.value = p.request;
      if (editors.some(e => e.id === p.who)) {
        who.value = p.who; models();
        if ([...model.options].some(o => o.value === p.model)) model.value = p.model;
      }
      message.textContent = "";
      request.focus();
    }
    async function ask() {
      const text = request.value.trim();
      if (!text) return request.focus();
      if (send.disabled || !confirm("Send to " + who.selectedOptions[0].text + " for v" + state.revision +
        "?\n\n" + disclosure + "\n\nRequest: " + text)) return;
      pending = true; update(); message.textContent = "";
      try {
        const p = await api(url, { signal, json: { base_revision: state.revision, who: who.value, request: text, model: model.value || undefined } });
        if (request.value.trim() === text) request.value = "";
        display([p, ...records.filter(r => r.id !== p.id)]);
        list();
      } catch (error) { problem(error); }
      finally { pending = false; update(); }
    }
    function problem(error) {
      message.textContent = error.status === 409 ? "Timeline changed. Review the latest version and ask again." : error.message;
      if (error.status === 409) refresh();
    }
    async function decide(p, action) {
      if (saving || busy || (action === "apply" && (state.dirty || remoteRevision || p.base_revision !== state.revision))) return;
      saving = true; checking++; root.inert = true; indicate();
      message.textContent = "";
      try {
        const reply = await api(url + "/" + enc(p.id) + "/" + action, { method: "POST" });
        if (signal.aborted) return;
        if (action === "apply") load(reply.project);
        display(records.map(r => r.id === p.id ? reply.proposal : r));
      } catch (error) { problem(error); }
      finally {
        saving = false; root.inert = false; indicate(); list(); refresh();
        if (panel.isConnected) panel.focus();
      }
    }
    function look(p) {
      pause();
      const player = workspaceScreen({ ...project, assets: state.assets, ...p.result }, limits, true);
      signal.addEventListener("abort", player.dispose, { once: true });
      const modal = el("dialog", { class: "ws-output ws-look", "aria-label": "Proposed timeline" },
        row(el("h3", { text: "Proposal · read only" }), button("Close", () => modal.close())), player);
      modal.onclose = () => {
        signal.removeEventListener("abort", player.dispose);
        player.dispose(); modal.remove();
      };
      // Keys and dropped files in the preview must not reach the timeline behind it.
      modal.onkeydown = event => event.stopPropagation();
      modal.ondragover = modal.ondrop = event => { event.preventDefault(); event.stopPropagation(); };
      root.append(modal); modal.showModal();
    }
    function differences(c) {
      const lines = [];
      for (const key of ["name", "ratio"]) if (c[key]) lines.push(key + ": " + c[key].join(" → "));
      const label = clip => state.assets.find(a => a.id === clip.asset_id)?.name || (clip.asset_id ? "Media" : "Title card");
      const range = clip => clock(clip.in_ms / 1000) + "–" + clock(clip.out_ms / 1000);
      for (const clip of c.added) lines.push("Added " + label(clip) + " · " + range(clip));
      for (const clip of c.removed) lines.push("Removed " + label(clip) + " · " + range(clip));
      for (const { before, after } of c.changed) {
        const edits = [];
        if (before.in_ms !== after.in_ms || before.out_ms !== after.out_ms) edits.push(range(before) + " → " + range(after));
        for (const [key, value] of Object.entries(after.props)) {
          if (before.props[key] !== value) edits.push(key + ": " + before.props[key] + " → " + value);
        }
        lines.push(label(after) + " · " + edits.join(", "));
      }
      const order = c.order_after.map(id => c.order_before.indexOf(id) + 1);
      if (order.some((n, i) => n && order.slice(0, i).some(m => m > n))) {
        lines.push("New order by original position: " + order.map(n => n || "new").join(" → "));
      }
      return el("ul", {}, lines.map(text => el("li", { text })));
    }
    function cardFor(p) {
      const card = el("article", { class: "ws-ai" },
        el("strong", { text: (p.sent?.to || EDITORS[p.who] || "Proposal") + " · v" + p.base_revision + " · " + p.state }),
        hint(p.request || p.summary));
      if (p.state === "working") card.append(hint(p.activity?.at(-1) || "Working…"));
      if (p.state === "failed" || p.state === "interrupted") {
        card.append(hint(p.error || "The request was interrupted."), button("Retry", () => retry(p)));
      }
      if (p.state === "ready") {
        const apply = button("Apply", () => decide(p, "apply"), "primary");
        apply.dataset.revision = p.base_revision;
        card.append(hint(p.summary), differences(p.changes), button("Preview proposal", () => look(p)),
          row(apply, button("Reject", () => decide(p, "reject"))));
        if (p.base_revision !== state.revision && p.request) card.append(hint("Timeline changed."), button("Ask again", () => retry(p)));
      }
      if (p.state === "applied" && state.revision === p.base_revision + 1) {
        const back = button("Undo · restore v" + p.base_revision, () => restoreVersion(p.base_revision));
        back.dataset.revision = state.revision;
        card.append(back);
      }
      return card;
    }
    function display(items) {
      shownRevision = state.revision;
      records = items;
      const focused = cards.contains(document.activeElement);
      cards.replaceChildren(...items.filter(p => p.state !== "rejected").map(cardFor));
      update();
      if (focused) panel.focus();
    }
    async function list() {
      const mine = ++serial;
      clearTimeout(poll);
      try {
        const items = await api(url, { signal });
        if (mine !== serial || signal.aborted) return;
        if (shownRevision !== state.revision || JSON.stringify(items) !== JSON.stringify(records)) display(items);
        if (items.some(p => p.state === "working")) poll = setTimeout(list, 3000);
      } catch (error) {
        if (!signal.aborted && mine === serial) message.replaceChildren(error.message, button("Reload proposals", list));
      }
    }
    panel.tabIndex = -1;
    signal.addEventListener("abort", () => clearTimeout(poll));
    list();
    return { panel, list, update };
  }
  const aiPanels = new Map();
  function recordingAssistant(item) {
    if (aiPanels.has(item.source.slug)) return aiPanels.get(item.source.slug);
    const base = "/api/jobs/" + enc(item.source.slug);
    const status = el("p", { role: "status", text: "Checking available editors…" });
    const panel = el("div", { class: "ws-ai" }, status);
    aiPanels.set(item.source.slug, panel);
    const { signal } = life;
    api(base, { signal }).then(job => {
      if (!job.clip || job.clip.only_clips || !["planned", "ready"].includes(job.state)) {
        status.textContent = "Open the source project to check its status or select a shorter clip.";
        return;
      }
      const ask = async (who, text, model) => {
        if (!confirm("Send the request, transcript and stills to " + EDITORS[who] +
          " and update the studio recording “" + job.title + "”? Timeline edits are excluded.")) return;
        panel.inert = true;
        try {
          const current = await api(base, { signal });
          if (current.state !== job.state || current.changed !== job.changed) throw new Error("The source changed. Reopen it before editing.");
          await api(base + "/edit", { json: { who, text, model }, signal });
          panel.replaceChildren(hint("Request queued."), link("View progress →", "job/" + enc(item.source.slug)));
        } catch (error) { status.textContent = error.message; }
        finally { panel.inert = false; }
      };
      status.textContent = "No editor available? Check the host’s editor settings.";
      const editor = clipEditor(job.clip, ask, null, signal);
      panel.append(editor);
      new MutationObserver(() => { if (!editor.hidden) status.textContent = ""; })
        .observe(editor, { attributes: true, attributeFilter: ["hidden"] });
    }).catch(error => { status.textContent = error.message; });
    return panel;
  }
  function showInspector() {
    const c = selected(), item = c && asset(c);
    for (const b of modesBar.children) b.setAttribute("aria-pressed", String(state.mode === b.textContent));
    for (const b of paneBar.children) b.setAttribute("aria-pressed", String(pane === b.textContent));
    inspector.replaceChildren();
    if (pane === "History") {
      const revisions = el("div", { class: "ws-versions" });
      inspector.append(el("h3", { text: "Saved revisions" }), revisions);
      historyList(revisions);
      inspector.append(hint(state.undo.length + " undo steps · " + state.redo.length + " redo steps"),
        ...state.undo.slice(-8).reverse().map((s, i) => button("Restore · " + s.clips.length + " clips · " + clock(s.time), () => {
          const n = i + 1;
          for (let step = 0; step < n; step++) restore(state.undo, state.redo);
        })));
      return;
    }
    if (pane === "AI Editor") {
      if (assistant) inspector.append(assistant.panel);
      inspector.append(el("h3", { text: "Change a source recording" }),
        hint(item?.source?.type === "job" ? "Editing the source project “" + item.name + "”. This request excludes timeline edits." :
          "Select a studio recording from Media or upload a video to enable AI editing. Imported files are separate from recording jobs."),
        item?.source?.type === "job" && recordingAssistant(item),
        item?.source?.type === "job" ? link("Open source editor →", "job/" + enc(item.source.slug) + "/plan") : link("Upload a recording →", "upload"),
        link("Editor preference", "settings"));
      return;
    }
    inspector.append(el("h3", { text: item?.name || state.mode }));
    if (!c) {
      inspector.append(hint("Import media to adjust the selected clip."), importButton(), button("Add title card", addCard));
      return;
    }
    const range = (label,key,min,max,step=1) => field(label,key,{ type:"range", min, max, step });
    const number = (label,key,min,max) => field(label,key,{ type:"number", min, max, step:"any" });
    const still = ["image","card"].includes(item.kind);
    if (["Video","Clipping"].includes(state.mode)) {
      inspector.append(still ? number("End · seconds","out_ms",(c.in_ms + 50)/1000,limits.longest_still_ms/1000) :
        row(number("In · s","in_ms",0,(c.out_ms - 50)/1000), number("Out · s","out_ms",(c.in_ms + 50)/1000,item.duration_ms/1000)));
      if (state.mode === "Video") inspector.append(field("Framing","fit",["contain","cover"]),range("Scale %","scale",100,220),
        field("Subtitles","captions",["Off","On"]),hint("Subtitles show in Preview and Export, not while editing."));
      else inspector.append(hint("Position the playhead and split to isolate a passage."), link("Find transcript highlights →","videos"));
    }
    if (state.mode === "Photo") {
      if (["video","image"].includes(item.kind)) inspector.append(range("Brightness","brightness",0,200),
        range("Contrast","contrast",0,200),range("Saturation","saturation",0,200));
      else inspector.append(hint("Select a photo or video for color adjustments."));
    }
    if (state.mode === "Audio") inspector.append(still ? hint("This item is silent. Import an audio file to add a separate segment.") : range("Preview level %","volume",0,100));
    if (["Design","Motion"].includes(state.mode)) {
      inspector.append(field("Title","text"));
      if (state.mode === "Design") inspector.append(range("Size","size",2,18),range("Position","y",10,90),
        row(field("Text","color",{type:"color"}),field("Canvas","background",{type:"color"})),link("Create carousel →","compose"));
      else inspector.append(field("Entrance & exit","motion",["None","Fade","Rise"]),
        range("Transition · seconds","fade_ms",.1,3,.1),hint("Play the sequence to preview title timing."),link("Open scene planner →","reel/generate"));
    }
    const left = button("Earlier", () => reorder(state.selected, state.selected - 1));
    const right = button("Later", () => reorder(state.selected, state.selected + 1));
    left.disabled = !state.selected; right.disabled = state.selected === state.clips.length - 1;
    inspector.append(row(left,right,button("Remove", () => reorder(state.selected, null))));
  }
  function renderCut() {
    changedCut();
    undo.disabled = !state.undo.length; redo.disabled = !state.redo.length;
    paint(); showTracks(); showInspector(); showBin();
  }
  root.onkeydown = event => {
    if (event.target.closest("textarea,input,select") || event.altKey) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
      event.preventDefault();
      (event.shiftKey ? redo : undo).click();
    }
  };
  root.dispose = () => { clearTimeout(timer); pause(); life.abort(); media.onerror = null; media.removeAttribute("src"); media.load(); };
  if (previewOnly) {
    stage.firstElementChild.replaceChildren(hint(state.name + " · " + state.ratio));
    stage.append(ruler);
    root.replaceChildren(stage);
    paint();
    return root;
  }
  const assistant = limits.proposals && timelineAssistant();
  listRenders();
  renderCut();
  return root;
}
