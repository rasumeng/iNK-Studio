"use strict";

const PROJECTS = "/api/projects";
function projectSummary(p) {
  return p.ratio + " · " +
    duration(p.duration_ms / 1000) + " · " + new Date(p.saved_at).toLocaleDateString(undefined, { month:"short", day:"numeric", year:"numeric" });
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
  const list = el("div", { class:"types", "aria-label":"Saved projects" });
  const picker = el("input", { type:"file", hidden:true, accept:"video/*", onchange:() => {
    if (picker.files.length) start(picker.files[0]);
  } });
  const create = el("button", { class: "btn", text: "Choose video", onclick: () => picker.click() });
  const maxSize = limits.max_import_bytes >= 1e9 ? (limits.max_import_bytes / 1e9) + " GB" : (limits.max_import_bytes / 1e6) + " MB";
  const status = el("p", { role: "alert" });
  const summary = el("summary");
  const rows = el("div");
  const bin = el("details", { class:"project-bin", hidden:true }, summary, rows);
  const undo = el("div", { class:"project-undo", hidden:true });
  const message = el("span", { role:"status" });
  const error = el("span", { role:"alert" });
  const heading = el("h2", { id:"erase-title" });
  const warning = el("p", { role:"alert" });
  const cancel = el("button", { class:"chip", text:"Cancel", autofocus:true, onclick:() => dialog.close() });
  const erase = el("button", { class:"erase", text:"Delete for good" });
  const dialog = el("dialog", { class:"project-confirm", "aria-labelledby":"erase-title", "aria-describedby":"erase-copy" },
    heading, el("p", { id:"erase-copy", text:"Its edits, the copies of files you imported into it and the videos made from it are removed. Videos you downloaded and recordings in your folders stay. This cannot be undone." }),
    warning, el("div", { class:"project-actions" }, cancel, erase));

  const name = p => p.name || "Untitled project";
  const size = bytes => bytes >= 1e9 ? (bytes / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(bytes / 1e6)) + " MB";
  const act = (p, text, run) => el("button", { type:"button", class:"chip", text,
    "data-action":text + p.id, "aria-label":text + " " + name(p), onclick:run });
  function focusAction(key) {
    const target = [...root.querySelectorAll("[data-action]")].find(node => node.dataset.action === key);
    if (target?.getClientRects().length) target.focus();
    else (bin.hidden ? search : summary).focus();
  }
  let pending = false, disposed = false, selected;
  function dismiss() {
    undo.hidden = true;
    message.textContent = error.textContent = "";
    if (undo.dataset.id) focusAction("Open" + undo.dataset.id);
    else search.focus();
    delete undo.dataset.id;
  }
  const close = el("button", { class:"project-icon", text:"×", "aria-label":"Dismiss message", onclick:dismiss });
  function notice(action) {
    undo.replaceChildren(el("div", {}, message, error), ...(action ? [action] : []), close);
    undo.hidden = false;
  }
  async function change(p, mode) {
    if (pending || disposed) return;
    pending = true;
    const restore = mode === "restore";
    const path = mode === "delete" ? p.id : "deleted/" + p.id + (restore ? "/restore" : "");
    error.textContent = warning.textContent = "";
    try {
      await api(PROJECTS + "/" + path, { method:restore ? "POST" : "DELETE" });
      if (disposed) return;
      if (mode === "delete") {
        const back = act(p, "Undo", () => change(p, "restore"));
        undo.dataset.id = p.id;
        notice(back);
        message.textContent = "Deleted “" + name(p) + "”.";
        back.focus({ preventScroll:true });
      } else {
        if (mode === "erase") dialog.close();
        if (undo.dataset.id === p.id || !undo.dataset.id) {
          undo.hidden = true;
          delete undo.dataset.id;
          message.textContent = "";
        }
      }
    } catch (err) {
      if (dialog.open) warning.textContent = err.message;
      else {
        if (undo.hidden) notice();
        error.textContent = err.message;
      }
      return;
    } finally {
      pending = false;
    }
    // Undo must be available even while the list requests are in flight.
    await root.refreshProjects();
    if (!disposed && restore && document.activeElement === document.body) focusAction("Open" + p.id);
  }
  function confirmErase(p) {
    if (pending) return;
    selected = p;
    heading.textContent = "Delete “" + name(p) + "” for good?";
    erase.setAttribute("aria-label", "Delete for good “" + name(p) + "”");
    warning.textContent = "";
    dialog.showModal();
  }
  erase.onclick = () => change(selected, "erase");
  dialog.onclose = () => {
    if (!disposed && !dialog.open) focusAction("Delete for good" + selected.id);
  };
  function discard(p) {
    const button = act(p, "Delete", () => change(p, "delete"));
    button.className = "project-icon";
    button.title = "Delete project";
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7");
    svg.append(path);
    button.replaceChildren(svg);
    return button;
  }
  function showBin(gone) {
    bin.hidden = !gone.length;
    summary.textContent = "Recently deleted (" + gone.length + ")";
    rows.replaceChildren(...gone.map(p => el("div", { class:"project-gone" },
      el("span", {}, el("strong", { text:name(p) }), el("span", { class:"small", text:size(p.bytes) + " · " + projectSummary(p) })),
      el("div", { class:"project-actions" }, act(p, "Restore", () => change(p, "restore")),
        act(p, "Delete for good", () => confirmErase(p))))));
  }
  const progress = el("progress", { hidden:true, "aria-label":"Creating project" });
  const search = el("input", { type:"search", class:"text", placeholder:"Search projects", "aria-label":"Search projects" });
  const count = el("p", { class:"muted", role:"status" });
  function filter() {
    const term = search.value.trim().toLocaleLowerCase();
    let found = 0;
    for (const entry of list.children) {
      entry.hidden = !entry.querySelector("strong").textContent.toLocaleLowerCase().includes(term);
      if (!entry.hidden) found++;
    }
    count.textContent = found ? "" : term ? "No matching projects." : "Your saved projects will appear here.";
  }
  search.oninput = filter;
  async function start(file) {
    if (create.disabled) return;
    if (file && ((!file.type.startsWith("video/") && !/\.(mp4|webm|mov|m4v|avi|mkv)$/i.test(file.name)) || file.size > limits.max_import_bytes)) {
      status.textContent = "Choose a video up to " + maxSize + " for the timeline.";
      picker.value = "";
      return;
    }
    create.disabled = true;
    progress.hidden = false;
    status.textContent = "Creating project…";
    let doc;
    try {
      doc = await api(PROJECTS, { json: { name: file?.name.replace(/\.[^.]+$/, "").slice(0, limits.max_name || 80) || "Untitled project" } });
      if (file) {
        status.textContent = "Importing " + file.name + " · Keep this page open.";
        const item = await api(PROJECTS + "/" + doc.id + "/assets?name=" + enc(file.name), { method:"POST", body:file });
        doc.tracks.find(t => t.kind === "sequence").clips.push({ asset_id:item.id, in_ms:0, out_ms:item.duration_ms ?? 5000, props:{} });
        await api(PROJECTS + "/" + doc.id, { method:"PUT", json:{ base_revision:doc.revision, name:doc.name,
          ratio:nearestRatio(item, limits, doc.ratio), tracks:doc.tracks } });
      }
      create.disabled = false;
      location.hash = "#/workspace/" + doc.id;
    } catch (error) {
      status.textContent = (doc ? "Project created. " : "") + error.message;
      picker.value = "";
      create.disabled = false;
    } finally {
      progress.hidden = true;
    }
  }
  const root = el("section", { class: "project-picker overview", ondragover:e => e.preventDefault(),
    ondrop:e => { e.preventDefault(); if (e.dataTransfer.files.length) start(e.dataTransfer.files[0]); } },
    el("div", { class:"studio-heading" }, el("h1", { text:"Projects" }), picker,
      el("div", { class:"project-start" }, create,
        el("button", { class:"btn secondary", text:"Empty project", onclick:() => start() }))),
    progress, status,
    el("div", { class:"intake" },
      el("div", {}, el("h2", { text:"Working with a long recording?" }),
        el("p", { text:"Choose or drop a video up to " + maxSize + " for the timeline." +
          (limits.moments ? " Open Words to find moments and save each one as a new project." : "") })),
      el("a", { href:"#/upload", text:"Upload for clips" }), el("a", { href:"#/videos", text:"Browse videos" })),
    el("div", { class:"studio-heading" }, el("h2", { text:"Saved projects" }), search), count, list, bin, undo, dialog);

  let request = 0;
  root.refreshProjects = async () => {
    const mine = ++request;
    try {
      const [projects, gone] = await Promise.all([api(PROJECTS), api(PROJECTS + "/deleted")]);
      if (mine !== request) return;
      const active = document.activeElement;
      const focus = (list.contains(active) || rows.contains(active)) && active.dataset.action;
      showBin(gone);
      list.replaceChildren(...projects.map(p => el("div", { class:"project-row" }, el("a", { class: "type", "data-action":"Open" + p.id, href: "#/workspace/" + p.id, title:new Date(p.saved_at).toLocaleString() },
        el("span", { class:"project-format", "aria-hidden":"true" }, el("span", { style:"aspect-ratio:" + (limits.ratios.includes(p.ratio) ? p.ratio.replace(":", "/") : "1") })),
        el("span", { class: "t" }, el("strong", { text: p.name || "Untitled project" }),
          el("span", { class: "small", text: projectSummary(p) }))), discard(p))));
      filter();

      if (focus) focusAction(focus);
      if (active === summary && bin.hidden) search.focus();
    } catch (error) {
      if (error instanceof NotPaired) { if (!root.isConnected) throw error; }
      status.textContent = error.message;
    }
  };
  root.canLeave = () => !create.disabled;
  root.dispose = () => { disposed = true; request++; dialog.close(); };
  await root.refreshProjects();
  return root;
}

function nearestRatio(item, limits, fallback) {
  if (!item.width || !item.height) return fallback;
  const distance = ratio => {
    const [x,y] = ratio.split(":");
    return Math.abs(x / y - item.width / item.height);
  };
  return limits.ratios.reduce((a,b) => distance(a) <= distance(b) ? a : b);
}

function layerStart(clips, layer) {
  const { asset_id, at_ms } = layer.over;
  let time = 0;
  for (const c of clips) {
    if (c.asset_id === asset_id && c.out_ms > at_ms && c.in_ms < at_ms + layer.out_ms - layer.in_ms)
      return (time + Math.max(0, at_ms - c.in_ms)) / 1000;
    time += c.out_ms - c.in_ms;
  }
  return null;
}

const listening = data => typeof data.share === "number" ? "Listening… " + Math.round(data.share * 100) + "%" : "Listening…";

function workspaceScreen(project, limits, previewOnly = false) {
  const state = { project_id: project.id };
  const basePath = PROJECTS + "/" + state.project_id;
  function readProject(doc) {
    const track = doc.tracks.find(t => t.kind === "sequence");
    Object.assign(state, { revision: doc.revision, track_id: track.id, name: doc.name, ratio: doc.ratio,
      pieces:doc.tracks.find(t => t.kind === "captions") ?? null, cue:null,
      music:doc.tracks.find(t => t.kind === "music") ?? null, musicSelected:false,
      layers:doc.tracks.find(t => t.kind === "layers") ?? null, layerId:null, style:doc.style ?? "calm", assets: doc.assets, clips: track.clips, selected: 0, time: 0, dirty: false, undo: [], redo: [] });
  }
  readProject(project);

  const root = el("section", { class: "workspace", tabindex:-1 });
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
  // A style may play the whole video slower. The timeline keeps its own times, so words and graphics stay in time.
  const speed = () => limits.styles?.find(s => s.id === state.style)?.speed || 1;
  // About what GRADES in style.py does to the footage in an export, without the grain.
  const grades = { documentary:" saturate(.8) contrast(1.08)", slowed:" saturate(.35) contrast(1.08)",
    camcorder:" saturate(.75) contrast(.92) brightness(1.05) sepia(.15)" };
  const colours = p => "brightness(" + p.brightness + "%) contrast(" + p.contrast + "%) saturate(" + p.saturation + "%)" +
    (grades[state.style] || "");
  const notice = el("div", { class: "ws-note", role: "status" });
  const canvas = el("div", { class: "ws-canvas" });
  const title = el("div", { class: "ws-title" });
  const play = button("Play", toggle, "primary");
  const readout = el("output");
  const ruler = previewOnly && el("input", { type:"range", min:0, step:"any", "aria-label":"Preview position" });
  const tracks = el("div", { class: "ws-tracks", tabindex:0, role:"group", "aria-label":"Timeline" });
  const bin = el("div", { class: "ws-bin" });
  const inspector = el("div", { class: "ws-inspector" });

  const undo = button("↶", () => restore(state.undo, state.redo));
  const redo = button("↷", () => restore(state.redo, state.undo));
  const split = button("Split", splitHere);
  let naming = false;
  const name = el("input", { value: state.name, maxlength: limits.max_name || 80, "aria-label": "Project name",
    oninput: e => {
      if (!naming) remember();
      naming = true;
      state.name = e.target.value;
      undo.disabled = false;
      redo.disabled = true;
      changedCut();
    }, onchange:() => { naming = false; } });
  const ratio = el("select", { "aria-label": "Canvas aspect ratio", onchange: () => {
    remember(); state.ratio = ratio.value; renderCut();
  } }, limits.ratios.map(text => el("option", { text })));
  const input = el("input", { type: "file", multiple: true, hidden: true,
    accept: "video/*,image/png,image/jpeg,image/webp,audio/*", onchange: () => {
      importFiles([...input.files]); input.value = "";
    } });
  const importButton = () => button("+ Import", () => input.click(), "primary");
  const player = () => el("video", { playsinline:true, preload:"auto", "aria-label":"Selected media" });
  let media = player(), spare = player(), prepared;
  function sourceError() {
    pause();
    notice.textContent = "Could not load the source. Check your host connection or import a supported file.";
  }
  media.onerror = sourceError;
  const image = el("img", { alt: "Selected photograph" });
  const empty = el("div", { class: "ws-empty" }, el("strong", { text: "Drop files here" }), importButton());
  let debounce, dragging = false;
  let playing = false, raf, lastTick, loaded, pane = "Clip", busy = false;
  const panes = ["Clip", (limits.words || limits.pauses || limits.moments) && "Words",
    limits.props.captions && "Captions", (limits.proposals || limits.pauses) && "AI"].filter(Boolean);
  function openPane(text) {
    pane = text;
    if (text === "Clip" || text === "Captions") state.cue = null;
    showInspector();
    tools.scrollTop = inspector.scrollTop = 0;
  }
  const paneBar = row(...panes.map(text => button(text, () => openPane(text))));
  const caption = el("div", { class:"ws-caption", hidden:true });
  const captions = new Map();
  const frames = new Map();
  const frameNote = el("small", { role:"status" });
  let shownLine, spoken, refreshSplit;
  const frame = 1 / 30;
  const step = direction => seek(state.time + direction * frame);
  const previous = button("‹", () => step(-1));
  const next = button("›", () => step(1));
  const library = el("section", { class: "ws-library" },
    row(el("h2", { text: "Media" }), importButton()), input, bin);
  const backSecond = button("−1s", () => seek(state.time - 1));
  const forwardSecond = button("+1s", () => seek(state.time + 1));
  const stage = el("section", { class: "ws-stage" },
    el("div", { class: "ws-mat" }, canvas),
    row(backSecond, previous, play, next, forwardSecond, readout), notice);
  const tools = el("section", { class: "ws-tools" }, paneBar, inspector);
  let zoom = 1;
  const scroll = el("div", { class:"ws-scroll" }, tracks);
  function magnify(value) {
    zoom = Math.max(1, Math.min(512, value));
    tracks.style.width = zoom * 100 + "%";
    showTracks();
    scroll.scrollLeft = tracks.clientWidth * state.time / (total() || 1) - scroll.clientWidth / 2;
  }
  const removeClip = button("Remove", () => state.musicSelected ? removeMusic() : activeLayer() ? removeLayer(activeLayer()) : selected() && reorder(state.selected, null));
  const zoomOut = button("−", () => magnify(zoom / 2));
  const zoomIn = button("+", () => magnify(zoom * 2));
  const fit = button("Fit", () => magnify(1));
  const hiddenLayers = el("div");
  const trackLabels = el("div", { class:"ws-track-labels", "aria-hidden":true });
  const timeline = el("section", { class:"ws-timeline", "aria-label":"Timeline" },
    row(el("h2", { text:"Timeline" }), undo, redo, split, removeClip,
      el("small", { text:"Space · Play    S · Split    Ctrl/⌘ Z · Undo" }), zoomOut, zoomIn, fit),
    trackLabels, scroll, hiddenLayers);
  const phone = matchMedia("(max-width:719px)");
  const tabs = el("div", { class:"ws-tabs" }, ...[...panes, "Media"].map(text => {
    const control = button(text, () => {
      if (text !== "Media") openPane(text);
      switchTab(text === "Media" ? "library" : "tools");
    });
    control.dataset.tool = text;
    control.prepend(document.getElementById("tool-" + text).content.cloneNode(true));
    return control;
  }));
  const sheetTitle = el("h2");
  const sheetBar = row(sheetTitle, button("Done", () => {
    const index = root.dataset.tab === "library" ? panes.length : panes.indexOf(pane);
    switchTab("");
    tabs.children[index]?.focus({ preventScroll:true });
  }));
  sheetBar.classList.add("ws-sheet");
  function sheetName() {
    let title = pane;
    if (pane === "Clip") {
      if (state.cue) title = "Caption";
      else if (state.musicSelected) title = "Music";
      else if (state.layerId) title = "Layer";
    }
    sheetTitle.textContent = root.dataset.tab === "library" ? "Media" : title;
  }
  function switchTab(id) {
    root.dataset.tab = id;
    sheetName();
    if (phone.matches && id) {
      (id === "tools" ? tools : library).scrollTop = 0;
      sheetBar.lastChild.focus({ preventScroll:true });
    }
  }
  let saving = false, checking = 0, remoteRevision = 0, timer;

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

  async function afterSave(action) {
    if (!await flush()) {
      dialog.close();
      notice.textContent ||= "Resolve the save before continuing.";
      return;
    }
    if (!life.signal.aborted) return action();
  }
  const exportButton = button("Export", () => afterSave(() => review(state)), "primary");
  exportButton.hidden = !limits.render;
  const videos = button("Videos made", () => openOutput("Videos made"));
  const menu = el("dialog", { class:"ws-output", "aria-label":"Project menu" },
    row(button("History", () => {
      menu.close();
      openOutput("History");
      results.hidden = true;
      historyList(choices);
    }), videos, button("Close", () => menu.close())));
  videos.hidden = true;
  let posting = false, generation = 0;
  function openOutput(title) {
    pause();
    if (menu.open) menu.close();
    results.hidden = false;
    heading.textContent = title;
    choices.replaceChildren();
    errors.textContent = "";
    if (!dialog.open) dialog.showModal();
  }
  dialog.onclose = () => {
    choices.replaceChildren();
    results.querySelector("video")?.pause();
  };
  function review({ revision, clips, assets, music, tracks }) {
    openOutput("Export · v" + revision);
    const used = new Set(clips.map(c => c.asset_id));
    const songId = (tracks?.find(t => t.kind === "music") ?? music)?.clips[0]?.asset_id;
    if (limits.music && songId) used.add(songId);
    const audio = assets.filter(a => a.kind === "audio" && used.has(a.id));
    if (audio.some(credited)) choices.append(hint("Your music is included. Put its credit in the caption or description when you post. You can copy it after export."));
    const sounds = audio.filter(a => !credited(a));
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
    const mark = el("input", { type:"checkbox", checked:localStorage.inkMark !== "off",
      onchange: () => { localStorage.inkMark = mark.checked ? "on" : "off"; } });
    if (limits.mark) choices.append(el("label", {}, mark, 'Add a small "Edited by iNK Studio" at the top'));
    const send = button("Export video", () => {
      if (posting) return;
      if (state.dirty || saving || revision !== state.revision) {
        return afterSave(() => review(state));
      }
      submit("export", revision, checks.filter(c => c.checked).map(c => c.value), limits.mark && mark.checked);
    }, "primary");
    choices.append(warning, send);
    (checks[0] || send).focus();
  }
  async function submit(kind, revision = state.revision, own_audio = [], mark = false) {
    if (posting) return;
    openOutput((kind === "preview" ? "Preview" : "Export") + " · v" + revision);
    posting = true;
    indicate();
    choices.append(hint("Requesting video…"));
    try {
      const record = await api(path, { json: { revision, kind, own_audio, ...(mark ? { mark } : {}) }, signal: life.signal });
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
    if (posting) { errors.textContent = "Save your changes first."; return; }

    try {
      const doc = await api(basePath + "/revisions/" + r.revision, { signal: life.signal });
      if (dialog.open) review({ ...doc, assets:state.assets, clips: doc.tracks.find(t => t.kind === "sequence").clips });
    } catch (error) { errors.textContent = error.message; }
  }
  function display(records, full = true) {
    const active = records.find(r => ["queued", "running"].includes(r.state));
    videos.hidden = !limits.render;
    videos.textContent = active ? progress(active) : "Videos made";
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
          if (limits.music?.library && r.credits?.length) item.append(creditBlock(r.credits.join("\n\n")));
          if (r.silenced.length) item.append(hint("Silent in this export: " +
            r.silenced.map(id => state.assets.find(a => a.id === id)?.name || id).join(", ")));
        }
      } else if (r.state === "error" || r.state === "interrupted") {
        item.append(hint(r.state === "error" ? "Error: " + r.error : "Interrupted when the studio closed."),
          button("Retry", () => retry(r)));
      } else {
        item.append(hint(progress(r)));
        if (limits.cancel) item.append(button("Cancel", async () => {
          try {
            await api(path + "/" + enc(r.id), { method:"DELETE" });
            await listRenders();
          } catch (error) { errors.textContent = error.message; }
        }));
      }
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
  const more = button("…", () => menu.showModal());
  const back = link("← Projects","workspace");
  back.setAttribute("aria-label","Back to projects");
  const themeSwitch = button("◐", () => document.getElementById("theme").click());
  themeSwitch.setAttribute("aria-label", "Switch light or dark mode");
  const projectBar = el("div", { class:"ws-project" }, back, name, status, themeSwitch, ratio, more, exportButton);
  const ratioRow = row(hint("Aspect ratio"));
  menu.prepend(ratioRow);
  const menuActions = menu.lastChild;
  const historyButton = menuActions.firstChild;
  function arrangeHeader() {
    ratioRow.hidden = !phone.matches;
    more.hidden = !phone.matches;
    if (phone.matches) {
      ratioRow.append(ratio, themeSwitch);
      menuActions.prepend(historyButton, videos);
    }
    else {
      if (menu.open) menu.close();
      projectBar.insertBefore(historyButton, more);
      projectBar.insertBefore(videos, more);
      projectBar.insertBefore(themeSwitch, more);
      projectBar.insertBefore(ratio, more);
    }
  }
  arrangeHeader();
  phone.addEventListener("change", arrangeHeader, { signal:life.signal });
  const retrySave = button("Retry save", () => flush());
  retrySave.hidden = true;
  const alerts = row(conflict, retrySave);
  alerts.classList.add("ws-alerts");
  function content() {
    const tracks = [{ id: state.track_id, kind: "sequence", clips: state.clips }];
    if (state.layers) tracks.push(state.layers);
    if (state.pieces) tracks.push(state.pieces);
    if (state.music) tracks.push(state.music);
    return { name: state.name, ratio: state.ratio, tracks, ...(limits.styles ? { style:state.style } : {}) };
  }
  let baseline = JSON.stringify(content());
  function indicate() {
    if (assistant) assistant.update();
    exportButton.disabled = busy || posting || !state.clips.length;
    conflict.hidden = !remoteRevision || saving || busy;
    status.textContent = saving ? "Saving…" : busy ? "Importing…" : remoteRevision ? "Conflict" :
      state.dirty ? "Unsaved" : "Saved";

  }
  function changedCut() {
    state.dirty = JSON.stringify(content()) !== baseline;
    clearTimeout(debounce);
    if (!state.dirty || remoteRevision) retrySave.hidden = true;
    if (state.dirty && !saving && !busy && !remoteRevision && !dragging && retrySave.hidden) {
      debounce = setTimeout(() => save(), 1000);
    }
    indicate();
  }
  function load(doc) {
    captions.clear();
    frames.clear();
    pause(); readProject(doc); name.value = state.name; loaded = null;
    baseline = JSON.stringify(content()); remoteRevision = 0;
    notice.textContent = "";
    renderCut();
  }
  function handleError(error) {
    if (error.status === 409 && error.currentRevision) remoteRevision = error.currentRevision;
    else notice.textContent = error.message;
  }
  let pendingSave;
  async function flush() {
    while (saving || state.dirty) {
      if (busy || dragging || remoteRevision || (saving && !pendingSave)) return false;
      if (!await (pendingSave || save())) return false;
    }
    return true;
  }
  function save(revision = state.revision) {
    if (busy || dragging || saving || !state.dirty || life.signal.aborted) return;
    clearTimeout(debounce);
    saving = true;
    checking++;
    indicate();
    retrySave.hidden = true;
    const sent = JSON.stringify(content());
    pendingSave = api(basePath, { method:"PUT", json:{ base_revision:revision, ...content() } }).then(doc => {
      state.revision = doc.revision;
      baseline = sent;
      remoteRevision = 0;
      notice.textContent = "";
      return true;
    }).catch(error => {
      handleError(error);
      retrySave.hidden = !!remoteRevision;
      return false;
    }).finally(() => {
      saving = false;
      pendingSave = null;
      changedCut();
      refresh();
    });
    return pendingSave;
  }
  async function refresh(force = false) {
    if (busy || dragging || saving || life.signal.aborted) return;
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
    for (const [url, data] of frames) {
      if (["queued","running"].includes(data.state)) requestFrame(url);
    }
    assistant?.list();
    listRenders();
    clearTimeout(timer);
    timer = setTimeout(() => refresh(), 200);
  };
  root.working = () => state.dirty || saving || busy || dragging || playing;
  root.canLeave = () => {
    if (saving || busy || dragging) { notice.textContent = "Wait for the current request to finish."; return false; }
    return !state.dirty || confirm("Leave without saving this project?");
  };
  window.addEventListener("beforeunload", event => {
    if (state.dirty || saving || busy || dragging) { event.preventDefault(); event.returnValue = true; }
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
  root.append(dialog, menu, projectBar, alerts, stage, timeline, tabs, sheetBar, library, tools);
  switchTab("");

  // Internal drops use the same actions and eligibility checks as the media buttons.
  let mediaDrag;
  root.ondragover = e => {
    e.preventDefault();
    if (!mediaDrag) return;
    const lane = e.target.closest(".ws-lane");
    const action = lane?.classList.contains("ws-layers") ? mediaDrag.over : mediaDrag.add;
    e.dataTransfer.dropEffect = lane && action && !action.disabled ? "copy" : "none";
  };
  root.ondrop = e => {
    e.preventDefault();
    if (mediaDrag) {
      const lane = e.target.closest(".ws-lane");
      if (lane) (lane.classList.contains("ws-layers") ? mediaDrag.over : mediaDrag.add)?.click();
      mediaDrag = null;
      return;
    }
    importFiles([...e.dataTransfer.files]);
  };
  function snapshot() {
    const { name, clips, selected, time, ratio, style } = state;
    return { name, style, pieces:structuredClone(state.pieces), cue:structuredClone(state.cue), music:structuredClone(state.music), musicSelected:state.musicSelected, layers:structuredClone(state.layers), layerId:state.layerId, clips:structuredClone(clips), selected, time, ratio };
  }
  function remember() {
    pause(); state.undo.push(snapshot());
    if (state.undo.length > 60) state.undo.shift();
    state.redo.length = 0;
  }
  function restore(from, to) {
    if (!from.length) return;
    pause(); to.push(snapshot()); Object.assign(state, from.pop()); name.value = state.name; renderCut();
  }
  function appendClip(item) {
    if (state.clips.length >= limits.max_clips) { notice.textContent = "This sequence is full."; return; }
    remember();
    if (!state.clips.length) state.ratio = nearestRatio(item, limits, state.ratio);
    state.selected = state.clips.length;
    state.time = total();
    const props = Object.fromEntries(Object.entries(limits.props).map(([key, spec]) => [key, spec.default]));
    const captioned = ["video","audio"].includes(item.kind) && spokenClips().find(c => c.props.captions === "On");
    if (captioned) for (const key of captionKeys()) props[key] = captioned.props[key];
    state.clips.push({ id: newClipId(), asset_id: item.id, in_ms: 0, out_ms: item.duration_ms ?? 5000, props });
    renderCut();
  }
  function addCard() {
    pane = "Clip"; appendClip(card); switchTab("tools");
    inspector.querySelector("textarea")?.focus();
  }
  async function ingest(items) {
    if (busy || (saving && !await flush())) return;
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
      busy = false; changedCut(); showBin();
      notice.textContent = errors.join(" ") || "";
      refresh();
    }
  }
  function importFiles(files) {
    if (files.length) ingest(files);
  }
  const layers = () => limits.places ? state.layers?.clips ?? [] : [];
  const activeLayer = () => layers().find(l => l.id === state.layerId);
  const maxLength = l => asset(l).kind === "image" ? 60000 : asset(l).duration_ms;
  function anchor(time) {
    let best = null, distance = Infinity, start = 0;
    for (const c of state.clips) {
      const end = start + c.out_ms - c.in_ms;
      if (["audio","video"].includes(asset(c).kind)) {
        const point = Math.max(start, Math.min(end - 1, Math.round(time * 1000)));
        const gap = Math.abs(point - time * 1000);
        if (gap < distance) {
          best = { asset_id:c.asset_id, at_ms:c.in_ms + point - start };
          distance = gap;
        }
      }
      start = end;
    }
    return best;
  }
  function song() {
    return limits.music && state.music?.clips[0];
  }
  function songLength() {
    return Math.min(total(), (asset(song()).duration_ms - song().in_ms) / 1000 * speed());  // a song is never slowed
  }
  function selectMusic() {
    state.cue = null;
    state.layerId = null;
    state.musicSelected = true;
    pane = "Clip";
    switchTab("tools");
    showInspector();
    showTracks();
    tracks.querySelector(".ws-song")?.focus({ preventScroll:true });
  }
  function removeMusic() {
    remember();
    state.music = null;
    state.musicSelected = false;
    renderCut();
    tracks.focus();
  }
  function selectLayer(l) {
    state.cue = null;
    state.musicSelected = false;
    state.layerId = l.id;
    pane = "Clip";
    switchTab("tools");
    showInspector();
    showTracks();
    tracks.querySelector('[aria-pressed=true][data-layer]')?.focus({ preventScroll:true });
  }
  function removeLayer(l) {
    remember();
    state.layers.clips.splice(layers().indexOf(l), 1);
    if (!layers().length) state.layers = null;
    state.layerId = null;
    renderCut();
    tracks.focus();
  }
  function putOver(item, duration = 4000) {
    const over = limits.places && anchor(state.time);
    if (!over || layers().length >= limits.max_layers || item.kind === "video" && item.duration_ms < 500) {
      showBin();
      notice.textContent = "Added to the library only. " + (!over ? "Add a recording first to put media over it." :
        layers().length >= limits.max_layers ? "The timeline has too many layers." : "The clip is too short.");
      return;
    }
    remember();
    state.layers ??= { id:"t_" + crypto.randomUUID().replaceAll("-", ""), kind:"layers", clips:[] };
    const l = { id:newClipId(), asset_id:item.id, over, in_ms:0, place:"Full" };
    l.out_ms = Math.min(maxLength(l), Math.max(500, duration));
    layers().push(l);
    renderCut();
    selectLayer(l);
    seek(layerStart(state.clips, l) + .001);  // its first picture, not the one just before it
  }
  function picker(title, ...children) {
    const close = button("Close", () => modal.close());
    const modal = el("dialog", { class:"ws-output ws-picker", "aria-label":title },
      row(el("h3", { text:title }), close), ...children);
    modal.onclose = () => modal.remove();
    root.append(modal);
    modal.showModal();
    return modal;
  }
  const credited = item => limits.music?.library && item.source?.credit;
  function creditBlock(credit) {
    const copy = button("Copy credit", async () => {
      try {
        await navigator.clipboard.writeText(credit);
        copy.textContent = "Copied";
      } catch {
        feedback.textContent = "Select the credit above and copy it manually.";
      }
    });
    const feedback = el("small", { role:"status" });
    return el("div", { class:"ws-credit" }, hint("Include this credit in your caption or description."),
      el("div", { text:credit }), copy, feedback,
      hint("On YouTube, an automatic claim can appear. It’s released when the credit is in the description."));
  }
  function placeMusic(item, volume) {
    remember();
    state.music ??= { id:"t_" + crypto.randomUUID().replaceAll("-", ""), kind:"music", clips:[] };
    state.music.clips = [{ id:newClipId(), asset_id:item.id, in_ms:0, volume }];
    renderCut();
    selectMusic();
  }
  function findMusic() {
    pause();
    const moods = el("div", { class:"ws-moods", role:"group", "aria-label":"Mood" });
    const status = el("p", { role:"status" });
    const list = el("div");
    const more = button("More songs", () => search(current, page + 1));
    more.hidden = true;
    const modal = picker("Find music", moods, status, list, more,
      hint("Songs by Kevin MacLeod (incompetech.com) are free to use, even on posts that earn money, as long as you include the credit in your caption or description."));
    modal.classList.add("ws-music-picker");
    const controller = new AbortController();
    const { signal } = controller;
    let current, page, request = 0, playing, adding = false;
    function stop() {
      if (!playing) return;
      const { audio, label } = playing;
      playing = null;
      audio.onended = audio.onerror = null;
      release(audio);
      label("Listen");
    }
    function cleanup() {
      controller.abort();
      stop();
    }
    modal.addEventListener("close", cleanup, { once:true });
    life.signal.addEventListener("abort", () => modal.close(), { signal });

    function track(song) {
      const message = el("small", { role:"status" });
      const listen = button("", async () => {
        const same = playing?.listen === listen;
        stop();
        if (same || adding) return;
        pause();
        message.textContent = "Loading…";
        label("Stop");
        const audio = new Audio();
        playing = { audio, label, listen };
        audio.onended = stopIfCurrent;
        function stopIfCurrent() {
          if (playing?.audio === audio) stop();
        }
        try {
          audio.src = song.url;  // played at once: an iPhone refuses a sound that starts long after the tap
          await audio.play();
          if (playing?.audio === audio) message.textContent = "Playing";
          audio.onerror = () => failed("Couldn’t play this song. Try again.");
        } catch {  // the sound element does not say what the server answered
          const answer = await fetch(song.url, { signal }).then(r => r.ok ? {} : r.json()).catch(() => ({}));
          failed(answer.detail || "Couldn’t play this song. Try again.");
        }
        function failed(text) {
          if (playing?.audio !== audio) return;
          stop();
          message.textContent = text;
        }
      });
      function label(action) {
        listen.textContent = action;
        listen.setAttribute("aria-label", action + " " + song.title);
        message.textContent = "";
      }
      label("Listen");
      const use = button("Use", async () => {
        if (adding) return;
        adding = true;
        stop();
        message.textContent = "Adding music…";
        try {
          const { asset:item, volume } = await api(basePath + "/music", { json:{ song:song.id }, signal });
          if (!modal.open || signal.aborted) return;
          if (!state.assets.some(a => a.id === item.id)) state.assets.push(item);
          modal.close();
          placeMusic(item, volume);
        } catch (error) { message.textContent = error.message; }
        finally { adding = false; }
      }, "primary");
      use.setAttribute("aria-label", "Use " + song.title);
      const description = [...song.feel, ...song.instruments.slice(0, 2)];
      if (song.bpm) description.push(song.bpm + " bpm");
      return el("div", { class:"ws-tune" },
        el("div", {}, el("strong", { text:song.title }), " · " + duration(song.seconds),
          song.short && el("small", { text:"Ends before the video" }),
          el("small", { text:description.join(", ") }), message), listen, use);
    }
    function mark(mood) {
      for (const choice of moods.children) choice.setAttribute("aria-pressed", String(choice.textContent === mood));
    }
    async function search(mood, number = 1) {
      if (adding) return;
      const token = ++request;
      stop();
      mark(mood);
      if (number === 1) list.replaceChildren();
      more.hidden = true;
      status.textContent = mood ? "Finding " + mood + " songs…" :
        "Matching music to what you said… This can take a minute or more. You can pick a mood now.";
      try {
        const query = new URLSearchParams({ page:number });
        if (mood) query.set("mood", mood);
        const data = await api(basePath + "/music?" + query, { signal });
        if (!modal.open || token !== request) return;
        current = data.mood;
        page = number;
        if (data.moods.join() !== [...moods.children].map(b => b.textContent).join()) setMoods(data.moods);
        mark(current);
        status.textContent = data.by === "start" ? current + " is a starting point. Listen to the video first for a better match." :
          data.by === "author" ? current + " songs" : current + " fits the words in your video.";
        const rows = data.songs.map(track);
        list.append(...rows);
        more.hidden = !data.more;
        if (number > 1) rows[0]?.querySelector("button").focus();
      } catch (error) {
        if (token !== request || !modal.open) return;
        status.textContent = error.message;
        status.append(button("Retry", () => search(mood, number)));
        status.scrollIntoView({ block:"nearest" });
      }
    }
    function setMoods(names) {
      moods.replaceChildren(...names.map(name => button(name, () => search(name))));
    }
    setMoods(["Hopeful", "Calm", "Playful", "Driven", "Thoughtful", "Dramatic"]);
    search();
  }
  function findStock(suggestion, replace) {  // replace: the layer whose picture is swapped for the one picked
    pause();
    const words = el("input", { type:"search", maxlength:100, "aria-label":"Search words",
      placeholder:"Search Pixabay", value:suggestion?.words.slice(0,100) });
    const kind = el("select", { "aria-label":"Media type" },
      el("option", { value:"picture", text:"Pictures" }), el("option", { value:"clip", text:"Clips" }));
    kind.value = suggestion?.kind || "picture";
    const form = el("form", { class:"ws-row" }, words, kind, el("button", { class:"primary", text:"Search" }));
    const results = el("div", { class:"ws-stock" }), status = el("p", { role:"status", tabindex:-1 });
    const more = button("More", () => search(page + 1));
    more.hidden = true;
    const modal = picker("Find free pictures and clips", form, hint("Only your search words are sent to Pixabay."),
      status, results, more);
    words.focus();
    let page = 0, downloading = false;
    modal.oncancel = e => { if (downloading) e.preventDefault(); };
    function lock(value) {
      if (value) status.focus({ preventScroll:true });
      for (const control of modal.querySelectorAll("input,select,button"))
        control.disabled = value && (downloading || control !== modal.querySelector("button"));
    }
    function reset() {
      results.replaceChildren();
      more.hidden = true;
      status.textContent = "";
    }
    form.oninput = reset;
    form.onsubmit = e => { e.preventDefault(); search(1); };
    async function search(next) {
      if (next === 1) reset();
      if (!words.value.trim()) { status.textContent = "Enter search words first."; words.focus(); return; }
      status.textContent = "Searching…";
      lock(true);
      try {
        const data = await api("/api/stock/search", { signal:life.signal,
          json:{ kind:kind.value, words:words.value.trim(), page:next } });
        if (!modal.open) return;
        page = next;
        let first;
        for (const hit of data.hits) {
          const pick = button("", () => download(hit));
          pick.append(el("img", { src:hit.preview, alt:hit.alt || "Pixabay " + hit.kind,
            loading:"lazy", referrerpolicy:"no-referrer" }));
          if (hit.kind === "clip") pick.append(el("span", { text:hit.seconds + "s" }));
          results.append(pick);
          first ??= pick;
        }
        more.hidden = !data.more;
        status.textContent = results.childElementCount ? "" : "No matches. Try other words.";
        first?.focus();
      } catch (error) { status.textContent = error.message; }
      finally { lock(false); }
    }
    async function download({ kind, id }) {
      if (downloading) return;
      downloading = true;
      status.textContent = "Downloading… This can take a few seconds.";
      lock(true);
      status.scrollIntoView({ block:"nearest" });
      let item;
      try {
        item = await api(basePath + "/assets/stock", { json:{ kind, id }, signal:life.signal });
      } catch (error) {
        status.textContent = error.message;
        downloading = false;
        lock(false);
        return;
      }
      state.assets.push(item);
      modal.close();
      if (replace && layers().includes(replace)) return swap(replace, item);
      putOver(item, suggestion && suggestion.end_ms - suggestion.start_ms);
    }
  }
  function swap(layer, item) {
    remember();
    const length = layer.out_ms - layer.in_ms;
    Object.assign(layer, { asset_id:item.id, in_ms:0 });
    layer.out_ms = Math.min(maxLength(layer), length);
    renderCut();
    selectLayer(layer);
    seek(layerStart(state.clips, layer) + .001);
  }
  const swapStock = layer => findStock({ words:asset(layer).source.words || "", kind:asset(layer).kind === "video" ? "clip" : "picture" }, layer);
  // Reuse the timeline's decoded strips. Opening a project needn't fetch every source.
  const thumbnails = new Map();
  function showBin() {
    const over = limits.places && anchor(state.time);
    const items = state.assets.filter(item => !graphic(item)).map(item => {
      const add = button("+", () => appendClip(item));
      add.disabled = item.status === "missing";
      add.setAttribute("aria-label", "Append " + item.name);
      const choose = button((add.disabled ? "Missing · " : "") + item.name, () => {
        const index = state.clips.findIndex(c => c.asset_id === item.id);
        if (index >= 0) seek(offset(index));
        else if (!add.disabled) appendClip(item);
      });
      choose.title = choose.textContent;
      if (item.kind === "video" && item.status !== "missing") {
        if (!thumbnails.has(item.id)) thumbnails.set(item.id, el("span", { class:"ws-thumb" }));
        choose.prepend(el("span", { class:"ws-thumb-frame" }, thumbnails.get(item.id)));
      } else if (item.kind === "image" && item.status !== "missing") {
        choose.prepend(el("span", { class:"ws-thumb-frame" },
          el("img", { class:"ws-thumb", src:item.url, alt:"", loading:"lazy" })));
      }
      if (limits.music && item.kind === "audio") {
        const music = button("Music", () => placeMusic(item, limits.music.volume.default));
        music.title = "Play under the whole video";
        music.setAttribute("aria-label", "Music: " + item.name);
        music.disabled = add.disabled || item.duration_ms < 1000;
        return row(choose, add, music);
      }
      if (!limits.places || !["video","image"].includes(item.kind)) return row(choose, add);
      const put = button("Over", () => putOver(item));
      put.disabled = add.disabled || !over || item.kind === "video" && item.duration_ms < 500 || layers().length >= limits.max_layers;
      put.title = "Put over the video";
      put.setAttribute("aria-label", "Over: put " + item.name + " over the video");
      choose.draggable = !add.disabled;
      choose.ondragstart = e => {
        mediaDrag = { add, over:put };
        e.dataTransfer.effectAllowed = "copy";
        e.dataTransfer.setData("application/x-ink-media", "media");
      };
      choose.ondragend = () => { mediaDrag = null; };
      choose.title += " · Drag to Video to append or Layers to place at the playhead";
      return row(choose, add, put);
    });
    const recordings = jobs.map(job => button(job.title, () => ingest([{ name:job.title, reference:{ job:job.slug } }])));
    const videos = shelf.map(v => button(v.name, () => ingest([{ name:v.name, reference:{ video:v.id } }])));
    const reason = limits.places && !over && state.assets.some(a => !graphic(a) && ["image","video"].includes(a.kind))
      ? [hint("Add a recording first to put media over it.")] : [];
    const stock = limits.stock ? [button("Pixabay", () => findStock())] : [];
    if (stock.length) stock[0].title = "Find free pictures and clips";
    bin.replaceChildren(...(limits.music?.library ? [button("Find music", findMusic)] : []),
      hint("Imports copy files to the studio."), el("h3", { text:"My files" }),
      ...reason, el("div", { class:"ws-assets" }, ...items), ...recordings,
      row(button("+ Title card", addCard), ...stock),
      el("h3", { text:"From your folders" }), ...videos);
  }
  let shelf = [], jobs = [];
  if (!previewOnly && limits.references?.includes("job")) api("/api/jobs", { signal:life.signal }).then(items => {
    jobs = items.filter(j => j.content_type === CLIP && !j.from && !["queued","running","error"].includes(j.state));
    showBin();
  }).catch(error => { if (!life.signal.aborted) notice.textContent = error.message; });
  if (!previewOnly && limits.references?.includes("video")) api("/api/videos", { signal: life.signal }).then(result => {
    shelf = result.videos || []; showBin();
  }).catch(() => { if (!life.signal.aborted) notice.textContent = "Could not load folder videos."; });

  function release(video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
  function clearSpare() {
    prepared = null;
    if (spare.hasAttribute("src")) release(spare);
  }
  function prepareCut() {
    // Look through continuous splits so even a short final half has time to buffer.
    let index = state.selected;
    let next = state.clips[index + 1];
    while (next && next.asset_id === selected().asset_id && next.in_ms === state.clips[index].out_ms) {
      index++;
      next = state.clips[index + 1];
    }
    const item = next && asset(next);
    if (!item || item.status === "missing" || !["video","audio"].includes(item.kind)) return;
    prepared = next;
    spare.muted = true;
    spare.src = item.url;
    spare.currentTime = next.in_ms / 1000;
  }
  let behind = false;  // the Words panel still shows the clip before a cut
  function crossed() {
    if (previewOnly) { updateClock(); return; }
    showTracks();
    if (pane === "Words") behind = true;  // a long transcript is too slow to draw again at every cut
    else showInspector();
  }
  function pause() {
    soundtrack?.pause();
    for (const node of players.values()) (node.decoder || node).pause?.();
    clearSpare();
    playing = false; cancelAnimationFrame(raf); media.pause(); play.textContent = "Play";
    play.removeAttribute("data-playing");
    if (behind) showInspector();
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
    if (state.cue && !previewOnly) showInspector();
    if (changed && !previewOnly) { showInspector(); showTracks(); }
    if (resume && !play.disabled && state.time < total()) toggle();
  }
  if (previewOnly) ruler.oninput = () => seek(+ruler.value);
  function toggle() {
    if (playing) return pause();
    if (!selected() || play.disabled) return;
    if (state.time >= total()) seek(0);
    playing = true; play.textContent = "Pause"; lastTick = performance.now();
    play.setAttribute("data-playing", "");
    if (loaded?.kind === "video" || loaded?.kind === "audio") {
      startMedia();
      prepareCut();
    }
    raf = requestAnimationFrame(tick);
  }
  function startMedia() {
    const current = media;
    current.play().catch(error => {
      if (current !== media || !playing) return;
      if (error.name !== "AbortError") { pause(); notice.textContent = "Playback unavailable. Check the source file."; }
    });
  }
  function tick(now) {
    if (!playing) return;
    const clip = selected(), start = offset(state.selected);
    const timed = ["video","audio"].includes(loaded.kind);
    const time = timed ? start + Math.max(0, media.currentTime - clip.in_ms / 1000) : state.time + (now - lastTick) / 1000 * speed();
    lastTick = now;
    if ((timed ? media.currentTime >= clip.out_ms / 1000 : time >= start + length(clip)) || (timed && media.ended)) {
      const next = state.clips[state.selected + 1];
      if (limits.captions && timed && loaded.kind === "video" && softEligible(clip,next) && next.props.join === "Soft" && media.readyState >= 2) {
        const still = el("canvas", { width:media.videoWidth, height:media.videoHeight });
        still.getContext("2d").drawImage(media,0,0);
        still.className = media.className;
        still.style.cssText = media.style.cssText;
        still.style.translate = getComputedStyle(media).translate;
        requestAnimationFrame(() => {
          if (!playing || !canvas.isConnected) return;
          canvas.insertBefore(still,overlay);
          const fade = still.animate([{opacity:1},{opacity:0}],130);
          fade.onfinish = () => still.remove();
        });
      }
      if (timed && !media.ended && next?.asset_id === clip.asset_id && next.in_ms === clip.out_ms) {
        // Adjacent halves of one shot share the decoder and the playback clock.
        state.selected++;
        state.time = time;
        stylePreview();
        crossed();
        raf = requestAnimationFrame(tick);
        return;
      }
      if (next && next === prepared && !spare.seeking && !spare.error && spare.readyState >= 2 &&
          Math.abs(spare.currentTime - next.in_ms / 1000) < 0.01) {
        media.pause();
        media.onerror = null;
        [media, spare] = [spare, media];
        prepared = null;
        loaded = asset(next);
        state.selected++;
        state.time = start + length(clip);
        media.onerror = sourceError;
        media.hidden = loaded.kind === "audio";
        stylePreview();
        canvas.replaceChildren(media, overlay, title, caption);
        if (media.hidden) canvas.prepend(el("strong", { text:"Audio" }));
        startMedia();
        release(spare);
        prepareCut();
        crossed();
        raf = requestAnimationFrame(tick);
        return;
      }
      return seek(start + length(clip), true);
    }
    state.time = time; updateClock(); raf = requestAnimationFrame(tick);
  }
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); }, { signal: life.signal });
  const frameUrl = c => basePath + "/assets/" + c.asset_id + "/framing?ratio=" + state.ratio;
  async function requestFrame(url) {
    const pending = { state:"loading", share:frames.get(url)?.share };
    frames.set(url, pending);
    const signal = life.signal;
    try {
      let data = await api(url, { signal });
      if (signal.aborted || frames.get(url) !== pending) return;
      if (data.state === "none") data = await api(url, { method:"POST", signal });
      if (frames.get(url) !== pending) return;
      frames.set(url, data);
      if (["queued","running"].includes(data.state)) setTimeout(() => {
        if (!signal.aborted && frames.get(url) === data) requestFrame(url);
      }, 1500);
    } catch (error) {
      if (signal.aborted || frames.get(url) !== pending) return;
      frames.set(url, { state:"error", error:error.message });
    }
    if (selected() && frameUrl(selected()) === url) stylePreview();
    if (stands.some(s => s.url === url)) {
      updateClock();
      refreshStand?.();
    }
  }
  function speakerX(data, time) {
    if (!data?.moves?.length || data.found === false) return .5;
    let x = data.moves[0][1];
    for (let i = 1; i < data.moves.length; i++) {
      const [at, target] = data.moves[i];
      if (time < at) break;
      const delta = target - data.moves[i-1][1];
      const s = Math.abs(delta) < data.jump && data.ease_ms ? Math.min(1, (time-at)/data.ease_ms) : 1;
      x += delta * s * s * (3 - 2*s);
    }
    return x;
  }
  const overlay = el("div", { class:"ws-overlay" });
  const players = new Map();
  const graphic = item => limits.graphics && item.source?.type === "graphic";
  let warned = false;
  function alphaPlayer(item) {
    const surface = el("canvas", { width:item.width, height:item.height });
    const gl = surface.getContext("webgl", { premultipliedAlpha:true, alpha:true });
    if (!gl) {
      if (!warned) notice.textContent = "WebGL is unavailable. Transparent graphics are hidden.";
      warned = true;
      return surface;
    }
    const program = gl.createProgram();
    function shader(type, source) {
      const part = gl.createShader(type);
      gl.shaderSource(part, source);
      gl.compileShader(part);
      gl.attachShader(program, part);
      gl.deleteShader(part);
    }
    shader(gl.VERTEX_SHADER, "attribute vec2 point; varying vec2 uv; void main(){gl_Position=vec4(point,0.,1.); uv=vec2(.25+.25*point.x,.5-.5*point.y);}");
    shader(gl.FRAGMENT_SHADER, "precision highp float; varying vec2 uv; uniform sampler2D frame; void main(){gl_FragColor=vec4(texture2D(frame,uv).rgb,texture2D(frame,uv+vec2(.5,0.)).r);}");
    gl.linkProgram(program);
    gl.useProgram(program);
    const pos = gl.getAttribLocation(program,"point");
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1,1,1]),gl.STATIC_DRAW);
    gl.enableVertexAttribArray(pos);
    gl.vertexAttribPointer(pos,2,gl.FLOAT,false,0,0);
    gl.bindTexture(gl.TEXTURE_2D,gl.createTexture());
    for (const key of [gl.TEXTURE_WRAP_S,gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D,key,gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);
    const video = surface.decoder = player();
    video.muted = true;
    let frame;
    function draw() {
      if (video.readyState < 2 || !surface.decoder) return;
      gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,video);
      gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
    }
    function refreshFrame() {
      draw();
      if (!surface.decoder) return;
      if (video.requestVideoFrameCallback) frame = video.requestVideoFrameCallback(refreshFrame);
      else if (!video.paused) frame = requestAnimationFrame(refreshFrame);
    }
    video.onloadeddata = video.onseeked = draw;
    if (video.requestVideoFrameCallback) refreshFrame();
    else video.onplaying = () => { cancelAnimationFrame(frame); refreshFrame(); };
    surface.dispose = () => {
      surface.decoder = null;
      if (video.cancelVideoFrameCallback) video.cancelVideoFrameCallback(frame);
      else cancelAnimationFrame(frame);
      release(video);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    };
    return surface;
  }
  let schedule = [];
  function scheduleLayers() {
    schedule = layers().map((l,index) => ({ l, index, start:layerStart(state.clips, l), item:asset(l) }))
      .filter(({start,item}) => start !== null && item.status !== "missing");
    // As projects.eased has it: what changes the whole picture comes and goes gently, unless another one is there too.
    const ms = s => Math.round(s * 1000);
    const whole = schedule.filter(({l,item}) => l.place === "Top" || l.place === "Full" && graphic(item) && !item.alpha);
    for (const v of whole) {
      const from = ms(v.start), to = Math.min(ms(total()), from + ms(length(v.l)));
      const others = whole.filter(o => o !== v).map(o => [ms(o.start), ms(o.start) + ms(length(o.l))]);
      v.comes = from > 0 && !others.some(([a,b]) => a < from && from <= b);
      v.goes = to < ms(total()) && !others.some(([a,b]) => a <= to && to < b);
    }
    // The speaker once more, cut out, over each layer that is behind them: a stretch of its own for every clip it crosses.
    stands = [];
    if (limits.behind) for (const v of schedule.filter(({l}) => l.behind)) {
      let at = 0;
      for (const [n,c] of state.clips.entries()) {
        const from = Math.max(at, v.start), to = Math.min(at + length(c), v.start + length(v.l)), item = asset(c);
        if (item.kind === "video" && item.status !== "missing" && to - from > .01) {
          const source = time => c.in_ms + (time - at) * 1000;  // whole seconds, so that a small trim needs no new cut-out
          const begin = Math.floor(source(from) / 1000) * 1000;
          const end = Math.min(item.duration_ms, Math.ceil(source(to) / 1000) * 1000, begin + 60000);
          const url = basePath + "/assets/" + c.asset_id + "/cutout?from_ms=" + begin + "&to_ms=" + end;
          stands.push({ n, c, item, from, to, begin, url, at, index:v.index });
          if (!frames.has(url)) requestFrame(url);
        }
        at += length(c);
      }
    }
  }
  let stands = [];
  const speakers = new Map();
  const paper = ["1","-1"].flatMap(d => [d + "px 0", "0 " + d + "px"])
    .map(d => "drop-shadow(" + d.replace(/-?1px/, n => parseInt(n) * .4 + "cqh") + " 0 #fbf8f1)").join(" ");
  function syncSpeakers(time) {
    const wanted = stands.filter(s => s.from <= time + 1 && time < s.to && frames.get(s.url)?.state === "ready").slice(0, 2);
    const key = s => s.url + s.n + ":" + s.index;
    for (const [id,node] of speakers) if (!wanted.some(s => key(s) === id)) {
      node.dispose?.();
      node.remove();
      speakers.delete(id);
    }
    for (const s of wanted) {
      let node = speakers.get(key(s));
      if (!node) {
        const small = Math.min(1, 960 / s.item.height);
        node = alphaPlayer({ width:Math.round(s.item.width * small), height:Math.round(s.item.height * small) });
        if (node.decoder) node.decoder.src = frames.get(s.url).url;
        node.className = "ws-speaker";
        speakers.set(key(s), node);
        overlay.append(node);
      }
      // laid out as stylePreview lays out the video
      const p = s.c.props, follow = p.fit === "follow" && limits.framing;
      node.classList.toggle("ws-follow", !!follow);
      node.style.zIndex = 2 * s.index + 1;
      node.style.objectFit = p.fit === "follow" ? "cover" : p.fit;
      node.style.transform = follow ? "" : "scale(" + p.scale / 100 + ")";
      node.style.setProperty("--aspect", s.item.width / s.item.height);
      node.style.setProperty("--magnify", p.scale / 100);
      const ms = s.c.in_ms + (Math.max(time, s.from) - s.at) * 1000;
      if (follow) node.style.setProperty("--speaker", speakerX(frames.get(frameUrl(s.c)), ms) * 100 + "%");
      node.style.filter = colours(p) +
        (state.style === "collage" ? " " + paper : "");
      const now = s.from <= time;
      if (node.hidden === now) node.hidden = !now;
      const video = node.decoder;
      if (!video) continue;
      const target = (now && playing && loaded === s.item ? media.currentTime : ms / 1000) - s.begin / 1000;
      const late = target - video.currentTime;
      if (Math.abs(late) > (playing && now ? .2 : .0001)) video.currentTime = target;
      // a seek for every small drift would stutter, and a drift shows as a double edge
      video.playbackRate = speed() * (playing ? 1 + Math.max(-.2, Math.min(.2, late * 4)) : 1);
      if (playing && now && video.paused) video.play().catch(() => {});
      if (!playing || !now) video.pause();
    }
  }
  // How much of a layer is there, from 0 to 1.
  function presence({l,start,comes,goes}, time) {
    const e = limits.ease;
    return e ? Math.max(0, Math.min(1, comes ? (time - start) / e : 1, goes ? (start + length(l) - time) / e : 1)) : 1;
  }
  const gently = u => u * u * (3 - 2 * u);
  function splitAt(time) {
    return Math.max(0, ...schedule.filter(({start,l}) => l.place === "Top" && start <= time && time < start + length(l))
      .map(v => gently(presence(v, time))));
  }
  function syncLayers(time) {
    const visible = schedule.filter(({start,l}) => time >= start && time < start + length(l));
    const videos = visible.filter(v => v.item.kind === "video").slice(-2);
    const wanted = visible.filter(v => v.item.kind === "image" || videos.includes(v));
    const next = schedule.filter(v => v.item.kind === "video" && v.start > time && v.start <= time + 1)
      .sort((a,b) => a.start - b.start)[0];
    if (next && videos.length < 2) wanted.push(next);
    for (const [id,node] of players) {
      if (wanted.some(v => v.l.id === id && v.item.url === node.dataset.url)) continue;
      node.dispose?.();
      if (node.localName === "video") release(node);
      node.remove();
      players.delete(id);
    }
    for (const entry of wanted) {
      const {l,start,item,index} = entry;
      let node = players.get(l.id);
      if (!node) {
        node = graphic(item) && item.alpha ? alphaPlayer(item) : document.createElement(item.kind === "video" ? "video" : "img");
        if (item.kind === "video") node.muted = node.playsInline = true;
        else node.alt = "";
        node.dataset.url = item.url;
        if (node.decoder || node.localName !== "canvas") (node.decoder || node).src = item.url;
        players.set(l.id,node);
        overlay.append(node);
      }
      const [x,y,w,h] = limits.places[l.place];
      const box = `left:${100*x}%;top:${100*y}%;width:${100*w}%;height:${100*h}%;z-index:${2 * index}`;
      if (node.dataset.box !== box) node.style.cssText = node.dataset.box = box;
      const there = presence(entry, time);
      if (l.place === "Top") node.style.transform = `translateY(${-100 * (1 - gently(there))}%)`;
      else node.style.opacity = there;
      if (node.hidden !== (time < start)) node.hidden = time < start;
      if (item.kind !== "video") continue;
      const video = node.decoder || node;
      if (video.localName !== "video") continue;
      const target = l.in_ms/1000 + Math.max(0,time-start);
      if (video.playbackRate !== speed()) video.defaultPlaybackRate = video.playbackRate = speed();
      if (Math.abs(video.currentTime-target) > (playing ? .15 : .0001)) video.currentTime = target;
      if (playing && !node.hidden && video.paused) video.play().catch(error => {
        if (error.name !== "AbortError") notice.textContent = "Could not play " + item.name;
      });
      if (!playing || node.hidden) video.pause();
    }
  }
  let soundtrack;
  function syncMusic() {
    const clip = song();
    if (!clip || asset(clip).status === "missing") {
      if (soundtrack) release(soundtrack);
      soundtrack = null;
      return;
    }
    soundtrack ??= new Audio();
    if (soundtrack.dataset.id !== clip.asset_id) {
      soundtrack.dataset.id = clip.asset_id;
      soundtrack.src = asset(clip).url;
    }
    const remaining = (songLength() - state.time) / speed();
    if (remaining <= 0) { soundtrack.pause(); return; }
    const target = state.time / speed() + clip.in_ms / 1000;
    if (Math.abs(soundtrack.currentTime - target) > (playing ? .2 : .001)) soundtrack.currentTime = target;
    soundtrack.volume = clip.volume / 100 * Math.min(1, remaining * 1000 / limits.music.fade_ms);
    if (playing && soundtrack.paused && !soundtrack.error) soundtrack.play().catch(error => {
      if (error.name !== "AbortError") notice.textContent = "Could not play the music.";
    });
    if (!playing) soundtrack.pause();
  }
  function topAt(time) {
    return limits.split && schedule.some(({start,l}) => l.place === "Top" && start <= time && time < start + length(l));
  }
  function updateClock() {
    refreshSplit?.();
    if (limits.music) syncMusic();
    if (limits.split) {
      const shift = limits.split * 100 * splitAt(state.time) + "cqh";
      if (canvas.dataset.shift !== shift) {
        canvas.dataset.shift = shift;
        canvas.style.setProperty("--split", shift);
      }
    }
    if (schedule.length || players.size) syncLayers(state.time);
    if (stands.length || speakers.size) syncSpeakers(state.time);
    const c = selected(), t = state.time - offset(state.selected);
    readout.textContent = clock(state.time) + " / " + clock(total()) + (speed() < 1 ? " · slowed to " + clock(total() / speed()) : "");
    if (previewOnly) ruler.value = state.time;
    tracks.style.setProperty("--head-number", total() ? state.time / total() : 0);
    removeClip.disabled = !c && !state.musicSelected;
    const ms = c ? Math.min(c.out_ms - c.in_ms - 1, Math.round(t * 1000)) : 0;
    split.disabled = !c || state.clips.length >= limits.max_clips || ms < 50 || c.out_ms - c.in_ms - ms < 50;
    if (!c) { caption.hidden = true; return; }
    if (c.props.fit === "follow" && loaded?.kind === "video") {
      const x = speakerX(frames.get(frameUrl(c)), c.in_ms + ms);
      media.style.setProperty("--speaker", x * 100 + "%");
    }
    const run = captionRun(c), said = c.in_ms + ms - run.in_ms;
    const line = c.props.captions === "On" && captions.get(captionKey(c))?.find(l => l.start_ms <= said && said < l.end_ms);
    const look = line?.props ? { ...c.props, ...line.props } : c.props;
    // One that was given a place of its own stays there; the others go above the seam.
    const seam = !!(line && line.props?.caption_place !== "Free" && topAt(state.time));
    if (limits.captions && line) styleLine(seam ? { ...look, caption_place:"Low" } : look, line);
    if (caption.classList.contains("ws-seam") !== seam) caption.classList.toggle("ws-seam", seam);
    // What is left of a caption after a graphic that hid it, when that is too short to read: SCRAP in sequence.py.
    const scrap = end => {
      if (!line) return false;
      const from = state.time - (said - line.start_ms) / 1000, to = state.time + (line.end_ms - said) / 1000;
      return from < end && end < to && to < end + .5;
    };
    const suppressed = limits.graphics && schedule.some(({start,l}) =>
      l.captions === false && state.time >= start && (state.time < start + length(l) || scrap(start + length(l))));
    caption.hidden = !line || look.captions === "Off" || !!suppressed;
    if (line !== shownLine) {
      shownLine = line;
      spoken = null;

      if (line && look.caption_style === "Highlight") {
        caption.replaceChildren(...line.words.flatMap(w => [el("span", { text:w.text }), " "]));
      } else caption.textContent = line?.text || "";
    }
    if (line && look.caption_style === "Highlight") {
      const index = line.words.findLastIndex(w => w.start_ms <= said);
      const word = caption.children[index];
      if (spoken !== word) {
        spoken?.classList.remove("now");
        word?.classList.add("now");
        spoken = word;
      }
    }
    if (playing && !previewOnly && zoom > 1) {
      const x = state.time / total() * tracks.clientWidth;
      if (x > scroll.scrollLeft + scroll.clientWidth || x < scroll.scrollLeft) scroll.scrollLeft = x;
    }
    const factor = Math.max(0, Math.min(1, t / (c.props.fade_ms / 1000), (length(c) - t) / (c.props.fade_ms / 1000)));
    title.style.opacity = c.props.motion === "None" ? 1 : factor;
    title.style.transform = "translateY(" + (-50 + (c.props.motion === "Rise" ? 45 * (1 - factor) : 0)) + "%)";
  }
  function stylePreview() {
    const c = selected();
    if (!c) return;
    const picture = loaded.kind === "image" ? image : media;
    media.volume = c.props.volume / 100;
    media.muted = c.props.volume === 0;
    const follow = c.props.fit === "follow" && loaded.kind === "video" && limits.framing;
    picture.classList.toggle("ws-follow", !!follow);
    picture.style.objectFit = c.props.fit === "follow" ? "cover" : c.props.fit;
    picture.style.transform = follow ? "" : "scale(" + c.props.scale / 100 + ")";
    frameNote.hidden = !follow;
    if (follow) {
      const url = frameUrl(c);
      if (!frames.has(url)) requestFrame(url);
      const data = frames.get(url);
      frameNote.textContent = data.state === "ready" ? (data.found === false ? "No face was found, so the middle is shown." : "") :
        data.state === "error" ? data.error || "Framing unavailable." :
        "Finding the speaker…" + (data.share == null ? "" : " " + Math.round(data.share * 100) + "%");
      frameNote.hidden = !frameNote.textContent;
      picture.style.setProperty("--aspect", loaded.width / loaded.height);
      picture.style.setProperty("--magnify", c.props.scale / 100);
    }
    caption.dataset.style = c.props.caption_style || "Clean";
    caption.dataset.place = c.props.caption_place || "Low";
    if (previewOnly && limits.words && c.props.captions === "On") fetchLines(c);
    picture.style.filter = colours(c.props);
    canvas.dataset.look = state.style || "";
    for (const video of [media, spare]) video.defaultPlaybackRate = video.playbackRate = speed();
    canvas.style.backgroundColor = c.props.background;
    title.textContent = c.props.text;
    title.style.color = c.props.color; title.style.fontSize = c.props.size + "cqw"; title.style.top = c.props.y + "%";
    updateClock();
  }
  function paint() {
    scheduleLayers();
    const c = selected();
    ratio.value = state.ratio;
    canvas.classList.toggle("portrait", ["9:16","4:5"].includes(state.ratio));
    canvas.style.setProperty("--ratio", state.ratio.split(":").reduce((a,b) => a / b));
    play.disabled = !c;
    if (previewOnly) {
      ruler.disabled = !c;
      ruler.max = total() || 1;
    }
    if (!c) {
      loaded = null; release(media); canvas.style.backgroundColor = "";
      canvas.replaceChildren(empty); updateClock(); return;
    }
    const item = asset(c);
    if (item.status === "missing") {
      release(media);
      loaded = item; play.disabled = true;
      canvas.style.backgroundColor = "#202844";
      canvas.replaceChildren(el("strong", { text: "Missing media · " + item.name }));
      updateClock(); return;
    }
    if (loaded !== item) {
      loaded = item;
      canvas.replaceChildren();
      if (!["video","audio"].includes(item.kind)) release(media);
      if (item.kind === "image") {
        image.onerror = () => { notice.textContent = "Could not preview the image. Check the original or reconnect."; };
        image.src = item.url; canvas.append(image);
      }
      if (["video","audio"].includes(item.kind)) {
        media.src = item.url; media.hidden = item.kind === "audio"; canvas.append(media);
        if (media.hidden) canvas.append(el("strong", { text: "Audio" }));
      }
      canvas.append(overlay, title, caption);
    }
    if (["video","audio"].includes(item.kind)) {
      const localMs = Math.round((state.time - offset(state.selected)) * 1000);
      media.currentTime = Math.min(c.out_ms - 1, c.in_ms + localMs) / 1000;
    }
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
  // The unbroken stretch of the recording around a clip, as words.run: a split alone does not end a caption.
  function softEligible(a,b) {
    return a && b && a.asset_id === b.asset_id && a.out_ms < b.in_ms;
  }
  function captionRun(c) {
    const joined = (a, b) => a && b && a.asset_id === b.asset_id && a.out_ms === b.in_ms &&
      captionKeys().every(key => a.props[key] === b.props[key]);
    let first = state.clips.indexOf(c), last = first;
    if (first < 0) return c;
    while (joined(state.clips[first - 1], state.clips[first])) first--;
    while (joined(state.clips[last], state.clips[last + 1])) last++;
    return { in_ms:state.clips[first].in_ms, out_ms:state.clips[last].out_ms };
  }
  function pieces(c) {
    return state.pieces?.clips.filter(p => p.asset_id === c.asset_id) || [];
  }
  function captionKey(c) {
    const run = captionRun(c);
    const edits = limits.captions && pieces(c).filter(p => p.from_ms < run.out_ms && p.to_ms > run.in_ms);
    return JSON.stringify([c.asset_id,run.in_ms,run.out_ms,c.props.caption_style || "Clean",edits]);
  }
  const lookKeys = () => captionKeys().filter(k => k.startsWith("caption_"));
  function styleLine(p, line = shownLine) {
    caption.dataset.style = p.caption_style;
    caption.dataset.place = p.caption_place;
    const wide = Math.min(84, 2*Math.min(p.caption_x,100-p.caption_x)-4);
    const dark = [1,3,5].reduce((n,i) => n + parseInt(p.caption_color.slice(i,i+2),16), 0) < 150;  // as in sequence.html
    const css = "color:" + p.caption_color + ";--mark:" + p.caption_mark + ";--size:" + p.caption_size/100 +
      (dark ? ";text-shadow:0 0 .3em #fff,0 0 .15em #fff,0 0 .08em #fff" : "") +
      (p.caption_place === "Free" ? ";left:" + (p.caption_x-wide/2) + "%;right:auto;width:" + wide + "%;top:" + p.caption_y + "%;bottom:auto;transform:translateY(-50%)" : "");
    if (caption.dataset.look !== css) caption.style.cssText = caption.dataset.look = css;
    caption.classList.toggle("editable", !playing && !previewOnly);
    caption.classList.toggle("picked", !!state.cue && state.cue.from_ms === line?.from_ms);
  }
  function linesOnTrack() {
    const result = [];
    let time = 0;
    for (const c of state.clips) {
      const run = captionRun(c);
      if (c.in_ms === run.in_ms && c.props.captions === "On") {
        for (const line of captions.get(captionKey(c)) || [])
          result.push({ ...line, asset_id:c.asset_id, clipId:c.id, at:time + line.start_ms/1000 });
      }
      time += length(c);
    }
    return result;
  }
  function chooseLine(line, jump = true) {
    pause();
    state.layerId = null;
    state.musicSelected = false;
    state.cue = line;
    pane = "Clip";
    if (jump) seek(line.at);
    switchTab("tools");
    showInspector();
    showTracks();
  }
  if (limits.captions && !previewOnly) {
    caption.tabIndex = 0;
    caption.setAttribute("aria-label","Move caption");
    const clamp = (key,value) => Math.round(Math.max(limits.props[key].min, Math.min(limits.props[key].max,value)));
    function currentLine() {
      return linesOnTrack().find(l => l.at <= state.time && state.time < l.at + (l.end_ms-l.start_ms)/1000);
    }
    caption.onpointerdown = e => {
      const line = currentLine();
      if (!line || playing || e.button || !e.isPrimary) return;
      const box = canvas.getBoundingClientRect(), rect = caption.getBoundingClientRect();
      const resize = state.cue && e.clientX >= rect.right-22 && e.clientY >= rect.bottom-22;
      const base = { ...selected().props, ...line.props };
      const x = (rect.left+rect.width/2-box.left)*100/box.width;
      const y = (rect.top+rect.height/2-box.top)*100/box.height;
      caption.setPointerCapture(e.pointerId);
      caption.focus({preventScroll:true});
      let patch;
      caption.onpointermove = move => {
        const dx = move.clientX-e.clientX, dy = move.clientY-e.clientY;
        if (!patch && Math.hypot(dx,dy)<3) return;
        const across = x + dx*100/box.width;
        const snap = !resize && Math.abs(across-50)<2;
        canvas.classList.toggle("ws-guide", snap);
        patch = resize ? { caption_size:clamp("caption_size",base.caption_size*(1+2*dx/rect.width)) } :
          { caption_place:"Free", caption_x:clamp("caption_x",snap ? 50 : across), caption_y:clamp("caption_y",y+dy*100/box.height) };
        caption.classList.remove("ws-seam");
        styleLine({ ...base, ...patch });
      };
      caption.onlostpointercapture = () => {
        caption.onpointermove = caption.onlostpointercapture = null;
        canvas.classList.remove("ws-guide");
        chooseLine(line,false);
        if (patch) editLine(line,patch);
        caption.focus({preventScroll:true});
      };
    };
    caption.ondblclick = () => inspector.querySelector("textarea")?.focus();
    caption.onkeydown = e => {
      if (playing || !state.cue || !e.key.startsWith("Arrow")) return;
      e.preventDefault(); e.stopPropagation();
      const rect = caption.getBoundingClientRect(), box = canvas.getBoundingClientRect();
      const step = e.shiftKey ? 5 : 1;
      const p = { ...selected().props,...state.cue.props };
      const x = p.caption_place === "Free" ? p.caption_x : 50;
      const y = p.caption_place === "Free" ? p.caption_y : (rect.top+rect.height/2-box.top)*100/box.height;
      editLine(state.cue,{ caption_place:"Free",
        caption_x:clamp("caption_x",x + (e.key === "ArrowRight" ? step : e.key === "ArrowLeft" ? -step : 0)),
        caption_y:clamp("caption_y",y + (e.key === "ArrowDown" ? step : e.key === "ArrowUp" ? -step : 0)) });
    };
  }
  function drawLane() {
    const lane = tracks.querySelector(".ws-subs");
    if (!lane) return;
    lane.replaceChildren();
    for (const line of linesOnTrack()) {
      const block = button(line.text, () => chooseLine(line), "ws-line");
      block.style.left = line.at/total()*100 + "%";
      block.style.width = (line.end_ms-line.start_ms)/1000/total()*100 + "%";
      block.title = line.text;
      block.classList.toggle("custom", !!line.piece);
      block.classList.toggle("muted", line.props.captions === "Off");
      block.setAttribute("aria-pressed", String(line.clipId === state.cue?.clipId && line.from_ms === state.cue.from_ms));
      block.onkeydown = e => {
        if (e.key !== "Delete") return;
        e.preventDefault(); e.stopPropagation();
        chooseLine(line);
        editLine(line,{ captions:"Off" });
      };
      lane.append(block);
    }
  }
  function pieceFor(line) {
    state.pieces ??= { id:"t_" + crypto.randomUUID().replaceAll("-",""), kind:"captions", clips:[] };
    let p = pieces(line).find(p => p.id === line.piece);
    if (!p) {
      p = { id:newClipId(), asset_id:line.asset_id, from_ms:line.from_ms, to_ms:line.to_ms, props:{} };
      line.piece = p.id;
      state.pieces.clips.push(p);
    }
    return p;
  }
  function editLine(line, changes, wording) {
    remember();
    const p = pieceFor(line);
    const base = state.clips.find(c => c.id === line.clipId).props;
    for (const [key,value] of Object.entries(changes)) {
      if (base[key] === value) delete p.props[key];
      else p.props[key] = value;
    }
    if (wording !== undefined) {
      if (wording) p.text = wording;
      else delete p.text;
    }
    line.props = { ...p.props };
    renderCut();
  }
  function lookControls(box, props, change) {
    function add(label,key,type) {
      const spec = limits.props[key];
      const input = type === "select" ? el("select", {}, spec.choices.map(text => el("option",{text}))) :
        el("input",{ type, min:spec.min, max:spec.max });
      input.value = props[key] ?? spec.default;
      input.onchange = () => change({ [key]:type === "range" ? +input.value : input.value });
      box.append(el("label", {}, label,input));
    }
    add("Style","caption_style","select");
    add("Size","caption_size","range");
    add("Colour","caption_color","color");
    if (props.caption_style === "Highlight") add("Highlight colour","caption_mark","color");
    add("Position","caption_place","select");
    if (props.caption_place === "Free") {
      add("Across","caption_x","range");
      add("Down","caption_y","range");
    }
  }
  function inspectLine(line) {
    const piece = pieces(line).find(p => p.id === line.piece);
    const base = state.clips.find(c => c.id === line.clipId);
    if (!base) { state.cue = null; return showInspector(); }
    const props = { ...base.props, ...line.props };
    const input = el("textarea",{ rows:3, maxlength:limits.captions.max_text, placeholder:line.text, "aria-label":"Caption wording" });
    input.value = piece?.text || "";
    input.onchange = () => editLine(line,{},input.value.trim());
    inspector.append(el("label", {}, "Wording", input));
    if (piece?.text) inspector.append(button("Back to what was said", () => editLine(line,{},"")));
    lookControls(inspector,props,changes => editLine(line,changes));
    const hide = el("input",{ type:"checkbox" });
    hide.checked = props.captions === "Off";
    hide.onchange = () => editLine(line,{ captions:hide.checked ? "Off" : "On" });
    inspector.append(el("label", {}, hide,"Hide"));
    function boundary() {
      const at = Math.round((state.time-line.at)*1000) + line.start_ms;
      if (at < line.start_ms || at >= line.end_ms) return -1;
      return line.words.findIndex((word,i) => i > 0 && word.start_ms > at);
    }
    const splitLine = button("Split at playhead", () => {
      remember();
      const index = boundary();
      const left = pieceFor(line);
      const right = structuredClone(left);
      right.id = newClipId();
      left.to_ms = right.from_ms = line.words[index].at_ms;
      if (left.text) {
        const words = left.text.split(/\s+/);
        left.text = words.slice(0,index).join(" ");
        right.text = words.slice(index).join(" ");
        if (!right.text) delete right.text;
      }
      state.pieces.clips.push(right);
      state.cue = null;
      renderCut();
    });
    refreshSplit = () => { splitLine.disabled = boundary() < 1; };
    refreshSplit();
    inspector.append(splitLine);
    const lines = linesOnTrack();
    const next = lines[lines.findIndex(l => l.clipId === line.clipId && l.from_ms === line.from_ms)+1];
    if (next?.asset_id === line.asset_id && next.from_ms >= line.to_ms) inspector.append(button("Join with next", () => {
      remember();
      const first = pieceFor(line), second = pieces(next).find(p => p.id === next.piece);
      first.to_ms = next.to_ms;
      if (first.text && second?.text) first.text += " " + second.text;
      else delete first.text;
      state.pieces.clips = state.pieces.clips.filter(p => p !== second);
      state.cue = null;
      renderCut();
    }));
    inspector.append(button("Use this look for all captions", () => {
      remember();
      for (const c of spokenClips()) for (const k of lookKeys()) c.props[k] = props[k] ?? limits.props[k].default;
      const all = state.pieces?.clips || [];
      for (const p of all) for (const k of lookKeys()) delete p.props[k];
      if (state.pieces) {
        state.pieces.clips = all.filter(p => p.text || Object.keys(p.props).length ||
          all.some(q => q.asset_id === p.asset_id && (q.from_ms === p.to_ms || q.to_ms === p.from_ms)));
        if (!state.pieces.clips.length) state.pieces = null;
      }
      state.cue = null;
      renderCut();
    }), button("Reset", () => {
      if (!piece) return;
      remember();
      state.pieces.clips = state.pieces.clips.filter(p => p !== piece);
      if (!state.pieces.clips.length) state.pieces = null;
      state.cue = null;
      renderCut();
    }));
  }
  function captionText(c, lines) {
    const from = c.in_ms - captionRun(c).in_ms, to = from + c.out_ms - c.in_ms;
    return lines.flatMap(l => l.words).filter(w => from <= w.start_ms && w.start_ms < to).map(w => w.text).join(" ");
  }
  async function fetchLines(c) {
    const key = captionKey(c), run = captionRun(c);
    if (captions.has(key) || dragging) return;
    captions.set(key, []);
    try {
      const file = basePath + "/assets/" + c.asset_id;
      const style = limits.props.caption_style ? "&style=" + encodeURIComponent(c.props.caption_style || "Clean") : "";
      const data = limits.captions ? await api(file + "/captions", { signal:life.signal, json:{
        in_ms:run.in_ms, out_ms:run.out_ms, style:c.props.caption_style || "Clean", pieces:pieces(c)
      } }) : await api(file + "/captions?in_ms=" + run.in_ms + "&out_ms=" + run.out_ms + style, { signal:life.signal });
      if (data.state === "none") data.state = (await api(file + "/words", { method:"POST", signal:life.signal })).state;
      if (data.state === "ready") captions.set(key, data.lines);
      else {
        captions.delete(key);
        if (data.state === "error") notice.textContent = data.error || "Captions unavailable.";
        if (["queued","running"].includes(data.state)) setTimeout(() => {
          if (!life.signal.aborted && state.clips.includes(c)) fetchLines(c);
        }, 2500);
      }
      updateClock();
      if (limits.captions) {
        if (data.state !== "ready" || !state.clips.includes(c) || captionKey(c) !== key) return;
        drawLane();
        if (state.cue && state.cue.asset_id === c.asset_id) {
          const updated = linesOnTrack().find(l => l.clipId === state.cue.clipId && l.from_ms === state.cue.from_ms);
          if (updated) state.cue = updated;
        }
        return;
      }
      for (const slot of tracks.querySelectorAll("[data-caption]")) {
        if (slot.dataset.caption !== key) continue;
        const clip = state.clips.find(one => one.id === slot.dataset.clip);
        slot.textContent = clip && captionText(clip, data.lines) ||
          (data.state === "ready" ? "No speech" : data.state === "error" ? "Captions unavailable" : listening(data));
      }
    } catch (error) {
      captions.delete(key);
      if (!life.signal.aborted) notice.textContent = error.message;
    }
  }
  // Keep the strips of a source across trims, splits and undo, even with the HTTP cache disabled.
  const strips = new Map();
  function stripFor(id, every, part) {
    const key = [id, every, part].join(":");
    if (!strips.has(key)) {
      const request = fetch(basePath + "/assets/" + enc(id) + "/strip?every_ms=" + every + "&part=" + part, { signal: life.signal })
        .then(response => {
          if (!response.ok) throw new Error("Could not load the video strip.");
          return response.blob();
        })
        .then(blob => life.signal.aborted ? null : URL.createObjectURL(blob))
        .catch(error => {
          strips.delete(key); // Allow a later paint to recover from a failed first request.
          if (!life.signal.aborted) notice.textContent = error.message;
          return null;
        });
      strips.set(key, request);
    }
    return strips.get(key);
  }
  // Whole frames side by side, each from its own moment of the recording, and only where the timeline is in view.
  function fillFilms() {
    const view = scroll.getBoundingClientRect();
    for (const film of tracks.querySelectorAll(".ws-film")) {
      const c = state.clips[film.parentElement.dataset.index], item = c && asset(c), box = film.getBoundingClientRect();
      if (!item || !box.width) continue;
      const { frames, steps } = limits.strip;
      const wide = Math.max(8, Math.round(box.height * (item.width / item.height || 1)));
      const shows = (c.out_ms - c.in_ms) * wide / box.width;  // ms of the clip one frame stands for
      const every = steps.findLast(s => s <= shows) || steps[0];
      const first = Math.max(0, Math.floor((view.left - box.left) / wide) - 4);
      const last = Math.min(Math.ceil(box.width / wide), Math.ceil((view.right - box.left) / wide) + 4);
      const tiles = [];
      for (let k = first; k < last; k++) {
        const at = Math.min(c.in_ms + (k + .5) * shows, c.out_ms, item.duration_ms - 1);
        const n = Math.floor(at / every), tile = el("span");
        tile.style.cssText = "left:" + k * wide + "px;width:" + wide + "px;background-size:" + frames * wide + "px 100%;background-position:-" + n % frames * wide + "px 0";
        stripFor(item.id, every, Math.floor(n / frames)).then(url => {
          if (!url) return;
          tile.style.backgroundImage = 'url("' + url + '")';
          const thumb = thumbnails.get(item.id);
          if (thumb && !thumb.style.backgroundImage) {
            thumb.style.backgroundImage = tile.style.backgroundImage;
            thumb.style.backgroundSize = frames * 100 + "% 100%";
            thumb.style.backgroundPositionX = (n % frames) / Math.max(1, frames - 1) * 100 + "%";
            thumb.style.aspectRatio = (item.width / item.height || 1);
          }
        });
        tiles.push(tile);
      }
      film.replaceChildren(...tiles);
    }
  }
  let filling;
  scroll.addEventListener("scroll", () => { cancelAnimationFrame(filling); filling = requestAnimationFrame(fillFilms); });
  function handles(segment) {
    for (const edge of ["in_ms","out_ms"]) segment.append(el("span", { "data-edge":edge, title:"Trim " + edge.split("_")[0] }));
  }
  function showTracks() {
    scheduleLayers();
    const focused = tracks.querySelector(":focus")?.dataset;
    const focusIndex = focused?.index;
    const lane = el("div", { class:"ws-lane" });
    const subs = el("div", { class:"ws-subs" });
    const ticks = el("div", { class:"ws-ticks", "aria-hidden":true });
    tracks.replaceChildren(ticks, lane);
    trackLabels.replaceChildren();
    hiddenLayers.replaceChildren();
    const overlays = el("div", { class:"ws-lane ws-layers" });
    for (const l of layers()) {
      const start = layerStart(state.clips, l), item = asset(l);
      if (start === null) {
        hiddenLayers.append(row(hint("Hidden: " + item.name + ". The part it belongs to was cut."), button("Remove", () => removeLayer(l))));
        continue;
      }
      const block = button("", () => selectLayer(l), "ws-segment");
      block.dataset.layer = l.id;
      if (graphic(item)) block.classList.add("ws-graphic");
      block.title = item.name;
      block.setAttribute("aria-label", "Layer " + item.name + " at " + clock(start));
      block.setAttribute("aria-pressed", String(l === activeLayer()));
      block.style.left = start / total() * 100 + "%";
      block.style.width = Math.min(length(l), total()-start) / total() * 100 + "%";
      if (item.kind === "image") block.style.backgroundImage = 'url("' + item.url + '")';
      block.append(el("span", { class:"ws-label", text:item.name }));
      if (l === activeLayer()) handles(block);
      overlays.append(block);
    }
    if (layers().length || (!phone.matches && limits.places)) tracks.append(overlays);
    if (song()) {
      const name = asset(song()).name;
      const bar = button(name, selectMusic, "ws-song");
      bar.dataset.music = song().id;
      bar.title = name;
      bar.setAttribute("aria-label", "Music: " + name);
      bar.setAttribute("aria-pressed", String(state.musicSelected));
      bar.style.width = (total() ? songLength() / total() * 100 : 100) + "%";
      tracks.append(bar);
      if (focused?.music) bar.focus({ preventScroll:true });
    } else if (limits.music?.library && selected()) {
      const find = button("+ Find music", findMusic, "ws-song");
      find.dataset.music = "empty";
      tracks.append(find);
      if (focused?.music) find.focus({ preventScroll:true });
    }
    if (!selected()) return;
    const seconds = total();
    const pixels = (scroll.clientWidth || 390) * zoom;
    const room = seconds * 80 / pixels;  // seconds that 80 pixels show
    const every = [.1, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800].find(s => s >= room) || 3600;
    for (let i = 0; i * every < seconds && i < 1500; i++) {
      const tick = el("span", { text:every < 1 ? clock(i * every) : duration(i * every) });
      tick.style.width = Math.min(every, seconds - i * every) / seconds * 100 + "%";
      ticks.append(tick);
    }

    const soundLane = el("div", { class:"ws-sound" });
    for (const [index,c] of state.clips.entries()) {
      const item = asset(c);
      const width = length(c) / seconds * 100 + "%";
      if (!phone.matches) {
        const timed = ["video","audio"].includes(item.kind);
        const level = timed ? button("Volume " + c.props.volume + "%", () => {
          state.layerId = null;
          state.musicSelected = false;
          seek(offset(index));
          openPane("Clip");
          showTracks();
          const controls = inspector.querySelectorAll("input[type=range]");
          controls[controls.length - 1]?.focus();
        }) : el("span", { text:"Still" });
        level.style.width = width;
        soundLane.append(level);
      }
      const segment = button("", e => { if (!e.detail) { state.musicSelected = false; state.layerId = null; seek(offset(index)); showInspector(); showTracks(); } }, "ws-segment");
      segment.dataset.index = index;
      segment.style.width = width;
      segment.title = item.name + " · " + clock(length(c));
      segment.setAttribute("aria-label", segment.title);
      segment.setAttribute("aria-pressed", String(!state.musicSelected && !activeLayer() && index === state.selected));
      if (item.kind === "video" && limits.strip?.steps && item.status !== "missing") {
        segment.append(el("span", { class:"ws-film" }));
      } else if (item.kind === "image") segment.style.backgroundImage = 'url("' + item.url + '")';
      const marks = (c.props.text ? "T · " : "") + (c.props.volume === 0 ? "Muted · " : "");
      if (pixels * length(c) / seconds > 60) segment.append(el("span", { class:"ws-label", text:marks + item.name }));
      if (index === state.selected && !state.musicSelected && !activeLayer()) handles(segment);
      lane.append(segment);
      const on = limits.words && c.props.captions === "On";
      const slot = el("span", { "data-caption":captionKey(c), "data-clip":c.id });
      slot.style.width = width;
      if (on) {
        if (!limits.captions) slot.textContent = captionText(c, captions.get(captionKey(c)) || []) || "Captions";
        if (limits.words && item.status !== "missing") fetchLines(c);
      }
      subs.append(slot);

    }
    fillFilms();
    if (limits.words && (!phone.matches || state.clips.some(c => c.props.captions === "On"))) {
      lane.after(subs);
      if (limits.captions) drawLane();
    }
    if (!phone.matches) {
      tracks.append(soundLane);
      for (const [node, text] of [[lane,"Video"], [subs,"Captions"], [overlays,"Layers"],
        [tracks.querySelector(".ws-song"),"Music"], [soundLane,"Sound"]]) {
        if (node?.parentNode === tracks) trackLabels.append(el("span", { text, class:text === "Music" ? "music-label" : "" }));
      }
    }
    if (focused?.layer) [...overlays.children].find(b => b.dataset.layer === focused.layer)?.focus({ preventScroll:true });
    if (focusIndex !== undefined) lane.children[state.selected]?.focus({ preventScroll:true });
    updateClock();
  }
  tracks.onpointerdown = event => {
    if (event.target.closest(".ws-line,.ws-sound button")) return;
    if (state.cue && event.target.closest("[data-index]")) { state.cue = null; showInspector(); }
    if (event.target.closest(".ws-song") || event.button || !selected() || !event.isPrimary) return;
    const segment = event.target.closest("[data-index]");
    const index = segment ? +segment.dataset.index : -1;
    const edge = event.target.dataset.edge;
    const clip = state.clips[index];
    const start = event.clientX;
    const bounds = tracks.getBoundingClientRect();
    const scale = total() / bounds.width;
    const layer = layers().find(l => l.id === event.target.closest("[data-layer]")?.dataset.layer);
    if (layer) {
      event.preventDefault();
      const original = structuredClone(layer), at = layerStart(state.clips, layer);
      let editing = false;
      pause();
      tracks.setPointerCapture(event.pointerId);
      tracks.onpointermove = e => {
        const dx = e.clientX - start;
        if (!editing && Math.abs(dx) < 4) return;
        if (!editing) {
          dragging = editing = true;
          clearTimeout(debounce);
          remember();
          state.musicSelected = false;
          state.layerId = layer.id;
        }
        const delta = Math.round(dx * scale * 1000);
        if (!edge) layer.over = anchor(at + dx * scale);
        else if (edge === "in_ms" && asset(layer).kind === "video") {
          layer.in_ms = Math.max(0, Math.min(layer.out_ms - 500, original.in_ms + delta));
          layer.over = anchor(at + (layer.in_ms - original.in_ms)/1000);
        } else {
          const change = edge === "in_ms" ? -delta : delta;
          layer.out_ms = Math.max(layer.in_ms + 500, Math.min(maxLength(layer), original.out_ms + change));
        }
        showTracks();
      };
      tracks.onlostpointercapture = () => {
        tracks.onpointermove = tracks.onlostpointercapture = null;
        dragging = false;
        if (editing) renderCut();
        selectLayer(layer);
      };
      return;
    }
    if (activeLayer() || state.musicSelected) { state.musicSelected = false; state.layerId = null; showInspector(); showTracks(); }
    const original = clip?.[edge];
    let moved = false, target = index;
    pause();
    tracks.setPointerCapture(event.pointerId);
    tracks.focus({ preventScroll:true });
    const position = e => (e.clientX - bounds.left) * scale;
    if (!clip) seek(position(event));
    tracks.onpointermove = e => {
      if (!clip) return seek(position(e));
      const dx = e.clientX - start;
      if (!moved && Math.abs(dx) < 4) return;
      if (!moved && edge) {
        dragging = true;
        clearTimeout(debounce);
        remember();
        state.selected = index;
      }
      moved = true;
      if (!edge) {
        const x = e.clientX - bounds.left;
        let end = 0;
        target = state.clips.findIndex(c => {
          end += length(c);
          return end >= x * scale;
        });
        if (target < 0) target = state.clips.length - 1;

        segment.style.transform = "translateX(" + dx + "px)";
        segment.style.zIndex = 2;
        return;
      }
      const min = edge === "in_ms" ? 0 : clip.in_ms + 50;
      const max = edge === "in_ms" ? clip.out_ms - 50 : asset(clip).duration_ms ?? limits.longest_still_ms;
      clip[edge] = Math.max(min, Math.min(max, original + Math.round(dx * scale * 1000)));
      state.time = offset(index) + (edge === "in_ms" ? 0 : length(clip) - .001);
      paint();
      showTracks();
    };

    tracks.onlostpointercapture = () => {
      tracks.onpointermove = tracks.onlostpointercapture = null;
      dragging = false;
      if (moved && edge) {
        if (clip[edge] === original) state.undo.pop();
        renderCut();
      }
      else if (moved) {
        if (target !== index) reorder(index,target);
        else showTracks();
      } else if (clip) seek(position(event));
    };
  };
  function field(label, key, options) {
    const c = selected();
    const timed = key === "in_ms" || key === "out_ms";
    const props = timed ? c : c.props;
    const value = timed || key === "fade_ms" ? props[key] / 1000 : props[key];
    const control = Array.isArray(options) ? el("select", {}, options.map(text => el("option", { text }))) :
      key === "text" ? el("textarea", { rows: 3, placeholder: "Type a title" }) : el("input", options);
    if (key === "fit") {
      control.options[0].value = "contain";
      control.options[1].value = "cover";
      if (limits.framing && limits.props.fit?.choices?.includes("follow") && asset(c).kind === "video")
        control.add(new Option("Follow the speaker", "follow"));
    }
    control.value = value ?? limits.props[key]?.default;
    const output = el("span", { text: control.type === "range" ? value : "" });
    let saved = false;
    control.oninput = () => {
      if (control.type === "number") return;
      if (!saved) remember();
      saved = true;
      const made = key === "fade_ms" ? Math.round(+control.value * 1000) :
        control.type === "range" ? +control.value : control.value;
      // Captions are for the whole video: a cut talk is many clips, and words must not stop at the first cut.
      if (key.startsWith("caption") && !onlyThis.checked) for (const clip of spokenClips()) {
        for (const k of captionKeys()) clip.props[k] = props[k] ?? limits.props[k].default;
        clip.props[key] = made;
      }
      props[key] = made;
      if (key === "captions") captionOptions.hidden = props.captions !== "On";
      if (key === "fit" && props.fit === "follow" && frames.get(frameUrl(c))?.state === "error")
        frames.delete(frameUrl(c));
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
  function swatch(id) {
    return el("span", { class:"ws-swatch", "data-style":id, "aria-hidden":"true" }, el("i"));
  }
  function chooseStyle() {
    const group = el("div", { class:"ws-styles", role:"radiogroup", "aria-label":"Style" });
    for (const style of limits.styles) {
      const current = style.id === state.style;
      const card = button("", () => {
        if (!current) {
          remember();
          state.style = style.id;
          renderCut();
        }
        modal.close();
        styleButton.focus();
      });
      card.setAttribute("role", "radio");
      card.setAttribute("aria-checked", String(current));
      card.disabled = style.ready === false;
      card.tabIndex = -1;
      card.append(swatch(style.id), el("b", { text:style.name }), el("span", { text:style.about }));
      if (style.needs.includes("stock")) card.append(el("small", { text:"Works best with pictures you add from Pixabay." }));
      if (style.needs.includes("cutout")) card.append(el("small", { text:"Cuts you out of the background on this laptop." }));
      if (card.disabled) card.append(el("b", { text:"Not ready yet" }));
      group.append(card);
    }
    const choices = [...group.querySelectorAll("button:enabled")];
    const selected = group.querySelector("[aria-checked=true]:enabled") || choices[0];
    if (selected) selected.tabIndex = 0;
    group.onkeydown = e => {
      const step = { ArrowRight:1, ArrowDown:1, ArrowLeft:-1, ArrowUp:-1 }[e.key];
      if (!step) return;
      e.preventDefault();
      const next = choices[(choices.indexOf(e.target) + step + choices.length) % choices.length];
      e.target.tabIndex = -1;
      next.tabIndex = 0;
      next.focus();
    };
    const modal = picker("Choose a style", group);
    selected?.focus();
  }
  const styleButton = button("", chooseStyle, "ws-style-button");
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
    const disclosure = "Sends your request, timeline settings and text, file types and lengths, timed speech and up to 16 stills.";
    let animated = !!limits.graphics;
    const mode = el("select", { "aria-label":"Edit type", onchange: update });
    for (const text of ["Animated edit","Quick change"]) mode.append(el("option", { text }));
    const description = hint(""), about = hint(""), privacy = hint(disclosure);
    const originalHint = request.placeholder;
    const consent = "Sends your request, the words that were heard and small stills of the video, and the graphics when you change them. When you ask for real pictures, it searches Pixabay with words it chooses. The video and its sound stay on this laptop.";
    function explain() {
      about.textContent = editors.find(e => e.id === who.value)?.models?.find(m => m.id === model.value)?.about || "";
    }
    model.onchange = explain;
    const panel = el("div", { class: "ws-ai ws-proposals" },
      el("h3", { text: "Change this timeline" }),
      limits.graphics ? [mode, description] : [], row(who, model), limits.graphics ? about : [], el("label", {}, "What should change?", request), progress, send, privacy, message, cards);
    let editors = [], records = [], pending = false, serial = 0, poll, shownRevision;
    function models() {
      const editor = editors.find(e => e.id === who.value);
      model.replaceChildren(...(editor?.models || []).map(m => el("option", { value: m.id, text: m.name || m.label || m.id })));
      if (editor?.model) model.value = editor.model;
      model.hidden = !model.length; explain();
    }
    if (!limits.proposals) panel.replaceChildren(message, cards);
    else api("/api/editors", { signal }).then(data => {
      editors = data.editors;
      who.replaceChildren(...editors.map(e => el("option", { value: e.id, text: EDITORS[e.id] || e.name })));
      models(); update();
    }).catch(error => { message.textContent = error.message; });

    if (limits.styles?.length) panel.prepend(styleButton, hint("The next animated edit follows this style."));
    function update() {
      if (limits.styles?.length && styleButton.dataset.style !== state.style) {
        styleButton.dataset.style = state.style;
        styleButton.replaceChildren(swatch(state.style), limits.styles.find(s => s.id === state.style)?.name || "Choose a style");
      }
      const blocked = busy || !!remoteRevision;
      animated = limits.graphics && mode.selectedIndex === 0;
      const changing = animated && layers().some(l => graphic(asset(l)));
      const tooLong = animated && total() > 270;
      if (limits.graphics) {
        send.textContent = animated ? changing ? "Change the animated edit" : "Animated edit" : "Ask for changes";
        description.textContent = animated ? "Cuts the talk, draws moving graphics for what you say and adds captions. Up to 3 minutes of video; takes a few minutes." : "Trims, order, look and captions.";
        privacy.textContent = animated ? consent : disclosure;
        request.placeholder = animated ? "Optional: a mood, or what to show. Like: put a city at night behind me when I talk about the crowd." : originalHint;
      }
      send.disabled = blocked || pending || !who.value || tooLong || !!(changing && !request.value.trim());
      progress.textContent = blocked ? "Save or resolve changes first." : pending ? "Sending…" :
        !who.value ? "No editor available yet." : "";
      if (tooLong) progress.textContent = "Too long for an animated edit. Under Words, find the best moments and open one as its own project.";
      for (const b of cards.querySelectorAll("[data-revision]")) {
        b.disabled = blocked || saving || state.dirty || Number(b.dataset.revision) !== state.revision;
      }
    }
    function retry(p) {
      mode.selectedIndex = p.animate ? 0 : 1;
      request.value = p.request || "";
      if (editors.some(e => e.id === p.who)) {
        who.value = p.who; models();
        if ([...model.options].some(o => o.value === p.model)) model.value = p.model;
      }
      message.textContent = "";
      explain(); update(); request.focus();
    }
    async function ask() {
      const text = request.value.trim();
      if (!text && !animated) return request.focus();
      if (send.disabled || !await flush() || !confirm("Send to " + who.selectedOptions[0].text + " for v" + state.revision +
        "?\n\n" + privacy.textContent + "\n\nRequest: " + text)) return;
      pending = true; update(); message.textContent = "";
      try {
        const p = await api(url, { signal, json: { base_revision: state.revision, who: who.value, animate:animated || undefined, request: text, model: model.value || undefined } });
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
      if (saving || busy || (action === "apply" && (state.dirty || remoteRevision))) return;
      const over = action === "apply" && p.base_revision !== state.revision;
      if (over && !confirm("This was made from v" + p.base_revision + ". Use it in place of the timeline you have now? That one stays as v" + state.revision + " in History.")) return;
      saving = true; checking++; root.inert = true; indicate();
      message.textContent = "";
      try {
        const reply = await api(url + "/" + enc(p.id) + "/" + action, over ? { json:{ base_revision:state.revision } } : { method: "POST" });
        if (signal.aborted) return;
        if (action === "apply") load(reply.project);
        display(records.map(r => r.id === p.id ? reply.proposal : r));
      } catch (error) { problem(error); }
      finally {
        saving = false; root.inert = false; indicate(); list(); refresh();
        if (panel.isConnected) panel.focus();
      }
    }
    async function look(p) {
      pause();
      let assets = state.assets;
      try {
        if (p.animate) assets = (await api(basePath, { signal })).assets;
      } catch (error) { problem(error); return; }
      if (signal.aborted) return;
      const proposed = [...p.result.tracks];
      if (state.pieces && !proposed.some(t => t.kind === "captions")) proposed.push(state.pieces);
      const player = workspaceScreen({ ...project, ...p.result, tracks:proposed, assets }, limits, true);
      signal.addEventListener("abort", player.dispose, { once: true });
      const modal = el("dialog", { class: "ws-output ws-look", "aria-label": "Proposed timeline" },
        row(el("h3", { text: "Proposal · read only" }), button("Close", () => modal.close())), player,
        p.who !== "studio" ? refineBox(p, () => modal.close()) : []);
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
    async function pauses() {
      try {
        if (!await flush()) return;
        const proposal = await api(basePath + "/tools/pauses", { signal, json:{ base_revision:state.revision } });
        display([proposal, ...records.filter(p => p.id !== proposal.id)]);
        list();
      } catch (error) { notice.textContent = error.message; }
    }
    const drafts = new Map();  // what is typed under each suggestion: the cards are drawn again while an editor works
    function refineBox(p, sent = () => {}) {
      const input = el("textarea", { rows:2, maxlength:2000, placeholder:"A small change: bigger captions, another picture at 0:05…", "data-refine":p.id });
      input.value = drafts.get(p.id) || "";
      input.oninput = () => drafts.set(p.id, input.value);
      return el("div", { class:"ws-refine" }, el("label", {}, "Change this suggestion", input),
        button("Ask for this change", async () => {
          const text = input.value.trim();
          if (!text) return input.focus();
          if (await refine(p, text, p.id)) { drafts.delete(p.id); sent(); list(); }
        }));
    }
    async function refine(p, text, from) {
      if (pending || !await flush() || !confirm("Send to " + (p.sent?.to || p.who) + "?\n\n" + (p.animate ? consent : disclosure) + "\n\nRequest: " + text)) return false;
      pending = true; update(); message.textContent = "";
      try {
        const made = await api(url, { signal, json:{ base_revision:p.base_revision, who:p.who, model:p.model || undefined, animate:p.animate || undefined, request:text, from } });
        display([made, ...records.filter(r => r.id !== made.id)]);
        list();
        return true;
      } catch (error) { problem(error); return false; }
      finally { pending = false; update(); }
    }
    function cardFor(p) {
      const card = el("article", { class: "ws-ai" },
        el("strong", { text: (p.sent?.to || EDITORS[p.who] || "Studio") + " · " + p.state }),
        hint(p.request || (p.state === "ready" ? "" : p.summary)));
      if (p.state === "working") card.append(hint(p.activity?.at(-1) || "Working…"));
      if (limits.graphics && p.animate && p.state === "working") {
        if (typeof p.share === "number") card.append(el("progress", { max:1, value:p.share, "aria-label":"Animated edit" }));
        card.append(button("Stop", () => decide(p,"reject")));
      }
      if (p.state === "failed" || p.state === "interrupted") {
        card.append(hint(p.error || "The request was interrupted."), button("Retry", () => p.from ? refine(p, p.request, p.from) : p.who === "studio" ? pauses() : retry(p)));
      }
      if (p.state === "ready") {
        const apply = button("Apply", () => decide(p, "apply"), "primary");
        if (p.base_revision !== state.revision) apply.textContent = "Use this version";
        apply.dataset.revision = state.revision;
        if (limits.graphics && p.animate) {
          const drawings = p.graphics || [];
          const list = el("ul", { class:"ws-ideas" });
          for (const g of drawings) list.append(el("li", {}, clock(g.start_ms/1000) + " to " + clock(g.end_ms/1000),
            el("span", { text:g.idea })));
          apply.className = "";
          card.append(hint(p.summary), el("strong", { text:drawings.length + (drawings.length === 1 ? " graphic" : " graphics") }), list);
          if (p.unsaid?.length) card.append(hint("Words in the graphics that were not said: " + p.unsaid.join(", ")));
          card.append(button("Preview", () => look(p), "primary"), row(apply, button("Reject", () => decide(p,"reject"))));
        } else card.append(hint(p.summary), p.who === "studio" ? "" : differences(p.changes), button("Preview", () => look(p)),
          row(apply, button("Reject", () => decide(p, "reject"))));
        if (p.who !== "studio") card.append(refineBox(p));
        if (p.base_revision !== state.revision && p.request) card.append(hint("Timeline changed."), button("Ask again", () => p.who === "studio" ? pauses() : retry(p)));
      }
      if (["ready","applied"].includes(p.state) && p.pictures?.length) {
        card.append(el("strong", { text:"Pictures it chose from Pixabay" }));
        if (p.state === "ready") card.append(hint("Apply the edit to swap one, or ask for another below."));
        for (const one of p.pictures) {
          const swapped = () => layers().find(l => l.id === one.layer);
          const other = button("Swap", () => swapStock(swapped()));
          other.setAttribute("aria-label", "Swap " + one.words);
          other.disabled = !limits.stock || p.state !== "applied" || !swapped();
          card.append(row(hint(clock(Math.floor(one.start_ms / 1000)).split(".")[0] + " · " + one.words + (one.behind ? " · behind you" : "")), other));
        }
      }
      if (limits.stock && ["ready","applied"].includes(p.state) && p.stock?.length) {
        card.append(el("strong", { text:"Pictures that would fit" }));
        if (p.state === "ready") card.append(hint("Apply the edit first, then pick."));
        for (const idea of p.stock) {
          const time = idea.start_ms / 1000;
          const pick = button(clock(Math.floor(time)).split(".")[0] + " · " + idea.words, () => {
            seek(time);
            findStock(idea);
          });
          pick.disabled = p.state !== "applied";
          card.append(pick);
        }
      }
      if (["ready","applied"].includes(p.state) && p.misheard?.length) {
        card.append(el("strong", { text:"Did you say this?" }), ...p.misheard.map(word => {
          const answer = text => correct(word, text);
          return el("div", {}, hint("The captions say “" + word.heard + "”"),
            row(button("Change to “" + word.maybe + "”", () => answer(word.maybe)), button("Keep it", () => answer(word.heard))));
        }));
      }
      if (p.state === "applied" && state.revision === p.base_revision + 1) {
        const back = button("Undo · restore v" + p.base_revision, () => restoreVersion(p.base_revision));
        back.dataset.revision = state.revision;
        card.append(back);
      }
      return card;
    }
    async function correct(word, text) {
      try {
        await api(basePath + "/assets/" + word.asset_id + "/words", { method:"PUT", signal, json:{ i:word.i, text } });
        captions.clear();
        showTracks();
        updateClock();
        list();
      } catch (error) { if (!signal.aborted) message.replaceChildren(error.message); }
    }
    function display(items) {
      shownRevision = state.revision;
      records = items;
      if (limits.graphics && pane === "Clip" && !inspector.contains(document.activeElement) && !signal.aborted) showInspector();
      const active = document.activeElement, focused = cards.contains(active);
      const typing = focused && active.dataset.refine, at = typing && active.selectionStart;
      cards.replaceChildren(...items.filter(p => p.state !== "rejected").map(cardFor));
      update();
      const box = typing && [...cards.querySelectorAll("[data-refine]")].find(b => b.dataset.refine === typing);
      if (box) { box.focus({ preventScroll:true }); box.setSelectionRange(at, at); }
      else if (focused) panel.focus();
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
    request.oninput = update;
    panel.tabIndex = -1;
    signal.addEventListener("abort", () => clearTimeout(poll));
    list();
    return { panel, list, update, pauses, fresh:() => shownRevision !== undefined && !records.length };
  }
  const madeProjects = new Map();  // moment -> the project made from it, so a redraw keeps its link
  function showMoments(c) {
    const path = basePath + "/assets/" + c.asset_id + "/moments";
    const box = el("div", { class:"ws-moments", "aria-live":"polite" });
    inspector.append(box);
    const find = button("Find the best moments", () => check("POST"), "primary");
    box.append(find);

    function result({ start_ms, end_ms, why, text }) {
      const first = text.trim().split(/\s+/).slice(0, 10).join(" ");
      const index = state.clips.findIndex(clip => clip.asset_id === c.asset_id &&
        clip.in_ms <= start_ms && start_ms < clip.out_ms);
      const jump = button("Play", () => {
        if (index < 0) return;
        seek(offset(index) + (start_ms - state.clips[index].in_ms) / 1000, true);
      });
      jump.disabled = index < 0;
      if (jump.disabled) jump.title = "This start is outside the timeline.";
      const keep = button("Keep only this", () => {
        remember();
        state.clips = [{ ...c, in_ms:start_ms, out_ms:end_ms }];
        state.selected = state.time = 0;
        renderCut();
      });
      const status = hint("");
      const key = [c.asset_id, start_ms, end_ms].join(":");
      const make = madeProjects.has(key) ? link("Open project", "workspace/" + madeProjects.get(key)) : button("Make a new project", async () => {
        const focusedAtClick = document.activeElement === make;
        make.disabled = true;
        status.textContent = "Creating project…";
        try {
          const doc = await api(basePath + "/tools/extract", { json:{ asset_id:c.asset_id,
            in_ms:start_ms, out_ms:end_ms, ratio:"9:16", name:(first || "Moment").slice(0, limits.max_name || 80) } });
          madeProjects.set(key, doc.id);
          const open = link("Open project", "workspace/" + doc.id);
          const focused = focusedAtClick && document.activeElement === document.body && make.isConnected;
          make.replaceWith(open);
          status.remove();
          if (focused) open.focus();
        } catch (error) {
          make.disabled = false;
          status.textContent = error.message;
        }
      });
      return el("div", { class:"moment" },
        el("small", { text:duration(start_ms / 1000) + " – " + duration(end_ms / 1000) + " · " + duration((end_ms - start_ms) / 1000) }),
        el("strong", { text:first }), why && hint(why), row(jump, keep), make, status);
    }
    async function check(method = "GET") {
      find.disabled = true;
      try {
        const data = await api(path, { method, signal:life.signal });
        if (!box.isConnected) return;
        if (["queued","running"].includes(data.state)) {
          box.replaceChildren(hint(data.state === "queued" ? "Queued…" : "Finding moments…"),
            el("progress", { max:1, value:data.share, "aria-label":"Finding moments" }));
          setTimeout(() => { if (box.isConnected) check(); }, 1500);
          return;
        }
        box.replaceChildren(find);
        if (data.state === "error") box.append(hint(data.error || "Could not find moments."));
        if (data.state === "ready") {
          if (!data.moments.length) box.append(hint("No separate moments were found."));
          else box.replaceChildren(el("h3", { text:"Best moments (" + data.moments.length + ")" }),
            hint("Make a new project to keep this timeline intact. Keep only this replaces the current cut."),
            ...data.moments.map(result), find);
        }
      } catch (error) {
        box.replaceChildren(find, hint(error.message));
      } finally { find.disabled = false; }
    }
    check();
  }
  function showWords(c) {
    const path = basePath + "/assets/" + c.asset_id + "/words";
    const box = el("div", { class:"ws-words" }, hint("Loading…"));
    inspector.append(box);
    async function words(options = {}) {
      try {
        const data = await api(path, { ...options, signal:life.signal });
        if (data.state === "ready" && (options.method === "PUT" || state.clips.some(clip => clip.asset_id === c.asset_id && clip.props.captions === "On" && !captions.has(captionKey(clip))))) {
          captions.clear();
          showTracks();
          updateClock();
        }
        if (!box.isConnected || life.signal.aborted) return;
        if (data.state === "queued" || data.state === "running") {
          box.replaceChildren(hint(data.state === "queued" ? "Queued…" : listening(data)));
          setTimeout(() => { if (box.isConnected) words(); }, 2000);
          return;
        }
        if (data.state !== "ready") {
          box.replaceChildren(hint(data.error || ""), button("Listen to this video", () => words({ method:"POST" })));
          return;
        }
        box.replaceChildren(...data.words.map(word => {
          const wordButton = button(word.text || "…", () => {
            const time = Math.min(c.out_ms - 1, Math.max(c.in_ms, word.start_ms));
            seek(offset(state.selected) + (time - c.in_ms) / 1000);
            if (phone.matches) edit();
          });
          if (word.start_ms < c.in_ms || word.start_ms >= c.out_ms) wordButton.className = "outside";
          wordButton.title = "Double-click or press F2 to correct";
          function edit() {
            const input = el("input", { value:word.text, "aria-label":"Correct " + word.heard });
            const save = text => words({ method:"PUT", json:{ i:word.i, text } });
            const editor = row(input, button("OK", () => save(input.value)), button("Reset", () => save(null)));
            input.onkeydown = e => {
              if (e.key === "Enter") save(input.value);
              if (e.key === "Escape") {
                e.stopPropagation();
                editor.replaceWith(wordButton);
                wordButton.focus();
              }
            };
            wordButton.replaceWith(editor);
            input.select();
          }
          wordButton.ondblclick = edit;
          wordButton.oncontextmenu = event => { event.preventDefault(); edit(); };
          wordButton.onkeydown = e => { if (e.key === "F2") edit(); };
          return wordButton;
        }));
        box.prepend(hint(phone.matches ? "Tap a word to correct it." : "Double-click, hold or press F2 to correct a word."));
      } catch (error) { box.prepend(hint(error.message)); }
    }
    words();
  }
  const captionOptions = el("div", { class:"ws-caption-options" });
  const captionKeys = () => limits.captions ? limits.captions.props : ["captions","caption_style","caption_place"].filter(key => limits.props[key]?.choices);
  const spokenClips = () => state.clips.filter(c => ["video","audio"].includes(asset(c).kind));
  const onlyThis = el("input", { type:"checkbox" });
  let refreshStand;
  function showInspector() {
    refreshSplit = refreshStand = null;
    if (state.cue && !state.clips.some(c => c.id === state.cue.clipId)) state.cue = null;
    sheetName();
    if (state.cue && pane === "Clip") {
      inspector.replaceChildren();
      for (const b of paneBar.children) b.setAttribute("aria-pressed", String(b.textContent === pane));
      inspectLine(state.cue);
      return;
    }
    behind = false;
    const c = selected(), item = c && asset(c);
    for (const b of paneBar.children) b.setAttribute("aria-pressed", String(pane === b.textContent));
    inspector.replaceChildren();
    const layer = activeLayer();
    if (state.musicSelected && song() && pane === "Clip") {
      const clip = song(), sound = asset(clip);
      function control(label, key, min, max, factor) {
        const input = el("input", { type:"number", min, max, step:1/factor, value:clip[key]/factor });
        input.onchange = () => {
          if (!input.value || !input.checkValidity()) { input.value = clip[key]/factor; return; }
          remember();
          clip[key] = Math.round(input.value * factor);
          renderCut();
        };
        inspector.append(el("label", {}, label, input));
      }
      inspector.append(el("h3", { text:sound.name }));
      control("Volume", "volume", limits.music.volume.min, limits.music.volume.max, 1);
      control("Starts at (seconds)", "in_ms", 0, (sound.duration_ms-1000)/1000, 1000);
      if (limits.music?.library) inspector.append(button("Change song", findMusic));
      inspector.append(button("Remove", removeMusic), credited(sound) ? creditBlock(sound.source.credit) :
        hint("Songs stay out of the exported video unless you mark them there."));
      return;
    }
    if (layer && pane === "Clip") {
      const place = el("select", { "aria-label":"Place" });
      for (const value of Object.keys(limits.places))
        place.append(el("option", { value, text:value === "Top" ? "Top half" : value }));
      place.value = layer.place;
      place.onchange = () => {
        remember();
        layer.place = place.value;
        if (layer.place !== "Full") delete layer.behind;
        renderCut();
      };
      inspector.append(el("h3", { text:asset(layer).name }));
      const page = asset(layer).source?.page;
      if (typeof page === "string" && page.startsWith("https://pixabay.com/"))
        inspector.append(el("a", { text:"From Pixabay", href:page, target:"_blank", rel:"noopener noreferrer" }));
      if (graphic(asset(layer))) {
        const hide = el("input", { type:"checkbox" });
        hide.checked = layer.captions === false;
        hide.onchange = () => {
          remember();
          if (hide.checked) layer.captions = false;
          else delete layer.captions;
          renderCut();
        };
        inspector.append(el("label", {}, hide, "Hide captions while it shows"), hint("To change what it draws, ask for it under AI."));
      } else inspector.append(el("label", {}, "Place", place));
      if (limits.behind && layer.place === "Full") {
        const stand = el("input", { type:"checkbox" }), about = hint(""), get = button("Get it", async () => {
          get.disabled = true;
          try {
            await api("/api/cutout/model", { method:"POST" });
            for (const s of stands) requestFrame(s.url);
          } catch (error) { notice.textContent = error.message; get.disabled = false; }
        });
        stand.checked = !!layer.behind;
        stand.onchange = () => {
          remember();
          if (stand.checked) layer.behind = true;
          else delete layer.behind;
          renderCut();
        };
        refreshStand = () => {
          const mine = stands.filter(s => s.index === layers().indexOf(layer)).map(s => frames.get(s.url));
          const data = mine.find(d => d?.state !== "ready");
          get.hidden = data?.state !== "missing";
          get.disabled = false;
          about.textContent = !layer.behind ? "" : !mine.length ? "There is no video under this to stand in front." :
            !data ? "" : data.state === "missing" ? "This needs a free tool on the laptop (" + data.megabytes + " MB). Until then it shows in front." :
            data.state === "error" ? data.error || "You could not be cut out." :
            "Cutting you out…" + (data.share == null ? "" : " " + Math.round(data.share * 100) + "%");
          about.hidden = !about.textContent;
        };
        refreshStand();
        inspector.append(el("label", { class:"ws-only" }, stand, "Behind the speaker"), about, get);
      }
      function seconds(label, value, min, max, apply) {
        const input = el("input", { type:"number", step:.001, min:min/1000, max:max/1000, value:value/1000 });
        input.onchange = () => {
          if (!input.value || !input.checkValidity()) { input.value = value/1000; return; }
          remember();
          apply(Math.round(input.value * 1000));
          renderCut();
        };
        inspector.append(el("label", {}, label, input));
      }
      if (limits.stock && asset(layer).source?.page) inspector.append(button("Swap this picture", () => swapStock(layer)));
      const duration = layer.out_ms - layer.in_ms;
      if (!graphic(asset(layer)) && asset(layer).kind === "video") seconds("Starts at (seconds)", layer.in_ms, 0, maxLength(layer)-duration,
        ms => { layer.in_ms = ms; layer.out_ms = ms + duration; });
      seconds("Length (seconds)", duration, 500, maxLength(layer)-layer.in_ms, ms => layer.out_ms = layer.in_ms + ms);
      inspector.append(button("Remove", () => removeLayer(layer)));
      return;
    }
    if (pane === "AI") return inspector.append(assistant.panel);
    if (limits.graphics && pane === "Clip" && assistant?.fresh() && !layers().some(l => graphic(asset(l))) &&
        state.clips.some(c => ["audio","video"].includes(asset(c).kind) && !graphic(asset(c))))
      inspector.append(row(hint("Want it edited for you?"), button("Open AI", () => { pane = "AI"; showInspector(); })));
    if (!c) return inspector.append(hint("Select a clip."));
    inspector.append(el("h3", { text:item.name }));
    const timed = ["audio","video"].includes(item.kind);
    const hasMoments = limits.moments && timed && item.status !== "missing" && item.duration_ms > 120000;
    if (pane === "Clip" && hasMoments) {
      inspector.prepend(button("Open moments in Words", () => openPane("Words"), "primary"));
    }
    if (pane === "Words") {
      if (timed && item.status !== "missing") {
        if (hasMoments) showMoments(c);
        if (limits.words) showWords(c);
      }
      else if (!timed) inspector.append(hint("Select a video or sound file."));
      if (limits.pauses) inspector.append(button("Cut pauses and ums", () => {
        pane = "AI"; showInspector(); assistant.pauses();
      }));
      return;
    }
    if (pane === "Captions") {
      if (!timed) return inspector.append(hint("Select a video or sound file."));
      showCaptions(c);
      return;
    }
    const range = (label,key,min,max,step=1) => field(label,key,{ type:"range", min, max, step });
    const group = (text,...kids) => el("details", {}, el("summary", { text }), ...kids);
    const number = (label,key,min,max) => field(label,key,{ type:"number", min, max, step:.001 });
    inspector.append(el("h3", { text:"Trim" }), row(number("In · s","in_ms",0,(c.out_ms-50)/1000),
      number("Out · s","out_ms",(c.in_ms+50)/1000,(item.duration_ms ?? limits.longest_still_ms)/1000)));
    if (["video","image"].includes(item.kind)) inspector.append(el("h3",{ text:"Frame" }),
      field("Fit","fit",["Fit whole picture","Fill the frame"]),frameNote,range("Zoom","scale",100,220),
      group("Colour",range("Brightness","brightness",0,200),range("Contrast","contrast",0,200),range("Saturation","saturation",0,200)));
    if (limits.captions && timed && softEligible(state.clips[state.selected-1], c)) {
      const join = el("select", {}, el("option", { value:"Cut",text:"Hard" }), el("option", { value:"Soft",text:"Soft" }));
      join.value = c.props.join || "Cut";
      join.onchange = () => { remember(); c.props.join = join.value; renderCut(); };
      inspector.append(el("label", {}, "Cut into this clip", join));
    }
    function showCaptions(c) {
      inspector.append(field("Captions","captions",["Off","On"]));
      const keys = captionKeys().slice(1);
      onlyThis.checked = false;
      if (spokenClips().length > 1) inspector.append(el("label", { class:"ws-only" }, onlyThis, "Only this clip"));
      captionOptions.replaceChildren();
      captionOptions.hidden = c.props.captions !== "On";
      if (limits.captions) lookControls(captionOptions, c.props, changes => {
        remember();
        for (const clip of spokenClips()) Object.assign(clip.props, changes);
        renderCut();
      });
      else for (const key of keys) captionOptions.append(field(key === "caption_style" ? "Style" : "Place", key, limits.props[key].choices));
      if (keys.length) inspector.append(captionOptions);
    }
    inspector.append(group("Title",field("Title","text"),range("Size","size",2,18),range("Position","y",10,90),
      row(field("Text","color",{type:"color"}),field("Canvas","background",{type:"color"})),
      group("Animation",field("Motion","motion",["None","Fade","Rise"]),range("Transition · seconds","fade_ms",.1,3,.1))));
    if (item.kind === "card") inspector.querySelector("details").open = true;
    if (timed) inspector.append(range("Sound","volume",0,100));
    const left = button("Earlier", () => reorder(state.selected, state.selected - 1));
    const right = button("Later", () => reorder(state.selected, state.selected + 1));
    left.disabled = !state.selected; right.disabled = state.selected === state.clips.length - 1;
    inspector.append(row(left,right));
  }
  function renderCut() {
    changedCut();
    undo.disabled = !state.undo.length; redo.disabled = !state.redo.length;
    paint(); showTracks(); showInspector(); showBin();
  }
  for (const [control,tip] of [[removeClip,"Remove (Delete / Backspace)"], [zoomOut,"Zoom out"],
    [zoomIn,"Zoom in"], [fit,"Fit timeline"], [backSecond,"Back one second (Shift+Left)"],
    [forwardSecond,"Forward one second (Shift+Right)"], [previous,"Previous frame (Left)"],[next,"Next frame (Right)"],
    [play,"Play / pause (Space)"],[split,"Split (S)"],[undo,"Undo (Ctrl+Z)"],[redo,"Redo (Ctrl+Shift+Z / Ctrl+Y)"],
    [more,"History and videos"]]) {
    control.title = tip;
    control.setAttribute("aria-label",tip);
  }
  // A keyboard edit may remove the focused segment. Keep the next key in this editor.
  root.addEventListener("focusout", e => {
    if (!e.relatedTarget && e.target.closest(".ws-tracks")) root.focus({ preventScroll:true });
  });
  // The document hears them, because a press on Play or an edit can leave the focus on the page itself.
  if (!previewOnly) document.addEventListener("keydown", e => {
    if (e.key === "Escape" && phone.matches && root.dataset.tab && !root.querySelector("dialog[open]")) {
      sheetBar.lastChild.click();
      return;
    }
    if (e.target.closest("textarea,input,select,dialog,[contenteditable]") || e.altKey) return;
    const key = e.key.toLowerCase();
    const command = e.ctrlKey || e.metaKey;
    if (command && key === "z") (e.shiftKey ? redo : undo).click();
    else if (command && key === "y") redo.click();
    else if (command) return;
    else if (state.musicSelected && ["delete","backspace"].includes(key)) removeMusic();
    else if (activeLayer() && ["delete","backspace"].includes(key)) removeLayer(activeLayer());
    else if (activeLayer() && ["arrowleft","arrowright"].includes(key)) {
      const l = activeLayer(), start = layerStart(state.clips, l);
      if (start !== null) {
        remember();
        l.over = anchor(start + (key === "arrowleft" ? -1 : 1) * (e.shiftKey ? 1 : .1));
        renderCut();
        selectLayer(l);
      }
    }
    else if (key === " " && (!e.target.closest("button,a,summary") || e.target.closest(".ws-segment"))) toggle();
    else if (key === "s") split.click();
    else if (state.cue && ["delete","backspace"].includes(key)) editLine(state.cue, { captions:"Off" });
    else if (key === "delete" || key === "backspace") { if (selected()) reorder(state.selected,null); }
    else if (key === "arrowleft" || key === "arrowright") seek(state.time + (key === "arrowleft" ? -1 : 1) * (e.shiftKey ? 1 : frame));
    else return;
    e.preventDefault();
  }, { signal: life.signal });
  root.dispose = () => {
    clearTimeout(timer);
    clearTimeout(debounce);
    pause();
    if (soundtrack) release(soundtrack);
    schedule = []; syncLayers(0);
    life.abort();
    for (const strip of strips.values()) strip.then(url => { if (url) URL.revokeObjectURL(url); });
    media.onerror = null;
    release(media);
  };
  if (previewOnly) {

    stage.append(ruler);
    root.replaceChildren(stage);
    paint();
    return root;
  }
  // First paint may run detached or while the phone sheet hides the timeline.
  const resized = new ResizeObserver(() => {
    if (!dragging && scroll.clientWidth) showTracks();
  });
  resized.observe(scroll);
  resized.observe(tracks);
  life.signal.addEventListener("abort", () => {
    resized.disconnect();
    cancelAnimationFrame(filling);
  });
  const assistant = (limits.proposals || limits.pauses) && timelineAssistant();
  listRenders();
  renderCut();
  filling = requestAnimationFrame(fillFilms);
  return root;
}
