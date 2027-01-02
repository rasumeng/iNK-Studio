"use strict";

function homeVideo(video) {
  const time = el("span", { class: "v-time", text: duration(video.seconds) });
  if (video.seconds == null) {
    api("/api/videos/info?id=" + enc(video.id)).then(info => {
      time.textContent = duration(info.seconds);
    }).catch(() => time.remove());
  }
  return el("a", { class: "v-card", href: "#/videos/" + enc(video.id) },
    el("span", { class: "v-thumb" }, el("img", { alt: "", src: "/api/videos/picture?id=" + enc(video.id),
      onerror: event => event.target.remove() }), time),
    el("strong", { text: video.name }),
    el("span", { class: "v-meta", text: new Date(video.changed * 1000).toLocaleDateString("en-US", { dateStyle: "medium" }) }));
}

async function activityScreen(refresh) {
  const jobs = (await api("/api/jobs")).filter(job => job.state !== "approved")
    .sort((a, b) => b.changed - a.changed);
  changed("activity", jobs, refresh);
  const sections = [
    ["In progress", ["running", "queued"]],
    ["Needs attention", ["error", "needs you", "needs run"]],
    ["Ready for review", ["ready"]],
    ["Drafts", ["planned"]],
  ];
  const groups = new Map(sections.map(([title]) => [title, []]));
  for (const job of jobs) {
    const title = sections.find(([, states]) => states.includes(job.state))?.[0] || "Needs attention";
    groups.get(title).push(job);
  }
  return [el("div", { class: "overview activity" },
    el("div", { class: "row" }, el("h1", {}, "Activity"),
      el("a", { href: "#/home", text: "Overview" })),
    !jobs.length && el("p", { class: "muted", text: "No open projects. Start one from Overview." }),
    ...Array.from(groups, ([title, rows]) => rows.length ? el("section", {},
      el("h2", { text: title + " (" + rows.length + ")" }),
      el("div", { class: "attention" }, rows.map(job => projectCard(job, { home: true })))) : null),
    el("a", { class: "btn secondary", href: "#/library", text: "Open library and approved work" }))];
}

async function startScreen(refresh) {
  const [jobs, items, shelf] = await Promise.all([
    api("/api/jobs"), api("/api/vault"), api("/api/videos").catch(error => {
      if (error instanceof NotPaired) throw error;
      return { error: error.message, videos: [] };
    }),
  ]);
  const busy = job => ["running", "queued"].includes(job.state);
  const drafts = jobs.filter(job => job.state !== "approved").sort((a, b) => b.changed - a.changed);
  const ready = items.filter(item => !item.posted).sort((a, b) => madeAt(b) - madeAt(a));
  const videos = shelf.videos.slice().sort((a, b) => b.changed - a.changed).slice(0, 4);
  const queue = [drafts.find(job => !busy(job)), ready[0], drafts.find(busy)].filter(Boolean);
  changed("home", [queue, videos, shelf.error, drafts.length], refresh);

  const section = (title, emphasis, path, link, content) => el("section", {},
    el("div", { class: "row" }, el("h2", {}, title, el("em", {}, emphasis)),
      el("a", { href: "#/" + path }, link, el("span", { "aria-hidden": "true" }, " →"))), content);
  const formats = [
    ["compose", "Carousel"], ["card", "Quote card"], ["reel/text", "Text reel"],
    ["reel/generate", "Moving-picture reel"], ["live", "Live with OBS"],
  ];
  return [el("div", { class: "overview" },
    el("div", { class: "v-head" }, el("h1", {}, "Studio ", el("em", {}, "overview")),
      el("a", { class: "open-editor", href: "#/workspace", text: "Open editor ↗" }),
      el("a", { class: "btn secondary", href: "#/activity", text: "Activity (" + drafts.length + ")" })),
    queue.length ? el("nav", { class: "attention", "aria-label": "Current work" },
      queue.map(project => projectCard(project, { home: true })))
      : el("p", { class: "muted" }, "You’re all caught up. ", el("a", { href: "#/library" }, "View library")),
    section("Newest ", "videos", "videos", "All videos", videos.length
      ? el("div", { class: "latest" }, videos.map(homeVideo))
      : el("p", { class: "muted", text: shelf.error || "Add a recording in Videos to start editing." })),
    section("Start ", "creating", "words", "All formats",
      el("div", { class: "examples" }, formats.map(([path, title]) =>
        el("a", { href: "#/" + path }, el("span", { "aria-hidden": "true" }), title)))))];
}

function wordFormats() {
  return [
    ["post.carousel.text", "Slides", "compose", "ink-carousel-draft"],
    ["post.single", "Quote card", "card", CARD_DRAFT],
    [REEL, "Text reel", "reel/text", "ink-reel-draft"],
    [SCENE, "Reel with moving pictures", "reel/generate", "ink-scene-draft"],
  ];
}

const WORDS_DRAFT = "ink-words-draft";

function useWords(text, style = "btn secondary") {
  if (typeof text !== "string" || !text.trim()) return null;
  return el("button", { type: "button", class: style, text: "Use these words", onclick() {
    const draft = readDraft(WORDS_DRAFT);
    if (draft.text !== text) {
      if ((draft.text || draft.title) && !confirm("Replace your draft in Words?")) return;
      sessionStorage.setItem(WORDS_DRAFT, JSON.stringify({ text }));
    }
    location.hash = "#/words";
  } });
}

function createGallery() {
  const examples = [
    ["compose", "Carousel", "Split your writing across swipeable slides."],
    ["card", "Quote card", "Give one line a page of its own."],
    ["reel/text", "Text reel", "Set your words in motion, line by line."],
    ["reel/generate", "Moving-picture reel", "Pair your text with illustrated scenes."],
    ["live", "Live with OBS", "Mark moments while you record."],
  ];
  return el("section", { class: "create-gallery" },
    el("div", { class: "v-head" },
      el("h1", {}, "Create ", el("em", {}, "something")),
      el("a", { href: "#/videos" }, el("span", { "aria-hidden": "true" }, "\u25b7"), "Start with video")),
    el("div", { class: "create-grid" }, examples.map(([path, title, description], index) =>
      el("a", { href: "#/" + path },
        el("img", { src: "/static/create-" + index + ".svg", alt: "" }),
        el("h2", {}, title), el("p", {}, description)))));
}

function wordsScreen() {
  const key = WORDS_DRAFT, draft = readDraft(key);
  const text = el("textarea", { class: "poem", rows: 5, placeholder: "Write or paste your text here" });
  text.value = draft.text || "";
  const title = el("input", { class: "text", maxlength: 80, value: draft.title || "", placeholder: "Use the first line" });
  const account = accountField(draft.account, undefined, 1);
  const options = wordFormats().map(([type, label, path, storage], index) => ({
    type, label, path, storage,
    input: el("input", { type: "checkbox", role: "switch", class: "reel-switch",
      checked: draft.formats ? draft.formats.includes(type) : index === 0 }),
  }));
  const selected = () => options.filter(item => item.input.checked);
  const values = () => ({ text: text.value, title: title.value, account: account.select.value || undefined });
  const note = el("p", { class: "muted", role: "status" });
  const error = el("p", { class: "warn", role: "alert" });
  const make = el("button", { class: "btn", type: "submit", text: "Make" });
  const preview = el("a", { class: "proof-link", onclick(event) {
    const [item] = selected();
    const old = readDraft(item.storage);
    if ((old.text || old.title) && (old.text !== text.value || old.title !== title.value)
        && !confirm("Replace the draft in this editor?")) {
      event.preventDefault();
      return;
    }
    sessionStorage.setItem(item.storage, JSON.stringify({ ...old, ...values() }));
  } });
  function update() {
    const picked = selected();
    const long = Array.from(text.value).length > MAX_CARD;
    const message = long ? "The quote card will use one line of your text." : "";
    if (note.textContent !== message) note.textContent = message;
    preview.hidden = picked.length !== 1 || (long && picked[0].type === "post.single");
    if (!preview.hidden) {
      preview.href = "#/" + picked[0].path;
      preview.textContent = picked[0].type === SCENE ? "Plan the pictures first" : "Try it on paper first";
    }
  }
  function remember() {
    sessionStorage.setItem(key, JSON.stringify({ ...values(), formats: selected().map(item => item.type) }));
    error.textContent = "";
    update();
  }
  async function submit(event) {
    event.preventDefault();
    if (make.disabled) return;
    if (!text.value.trim()) {
      error.textContent = "Enter your text first.";
      text.focus();
      return;
    }
    const formats = selected().map(item => item.type);
    if (!formats.length) {
      error.textContent = "Choose at least one format.";
      options[0].input.focus();
      return;
    }
    const snapshot = sessionStorage.getItem(key);
    make.disabled = true;
    make.textContent = "Sending…";
    try {
      const { jobs } = await api("/api/posts", { json: { ...values(), formats } });
      if (snapshot === sessionStorage.getItem(key)) sessionStorage.removeItem(key);
      if (make.isConnected) location.hash = (jobs.length === 1 ? "#/job/" : "#/making/") +
        jobs.map(job => enc(job.slug)).join("/");
    } catch (err) {
      error.textContent = err instanceof NotPaired ? "Pair this device again. Your draft is still here." : err.message;
      make.disabled = false;
      make.textContent = "Make";
    }
  }
  update();
  return [createGallery(),
    el("h2", { class: "batch-title", text: "Make several formats from one text" }),
    el("form", { class: "words", oninput: remember, onsubmit: submit },
      el("div", { class: "word-fields" },
        el("label", { class: "field" }, "Your text", text),
        el("label", { class: "field" }, "Title (optional)", title), account.field),
      el("div", { class: "word-actions" },
        el("fieldset", {}, el("legend", { text: "Choose one or more" }),
          options.map(item => el("label", { class: "row" }, item.label, item.input))),
        note, error, make, preview))];
}

async function makingScreen(slugs) {
  const formats = new Map(wordFormats());
  const heading = el("h1", { class: "batch-heading" });
  const rows = slugs.map(slug => {
    const cover = el("img", { alt: "", hidden: true, onerror: () => { cover.hidden = true; } });
    const label = el("strong");
    const status = el("span", { class: "small" });
    const fill = el("div");
    const bar = el("div", { class: "bar" }, fill);
    const link = el("a", { class: "card", href: "#/job/" + enc(slug) }, cover, label, status, bar);
    return { slug, link, cover, label, status, bar, fill };
  });
  const list = el("div", { class: "types making-list", "aria-live": "polite" }, rows.map(row => row.link));
  const problem = el("p", { class: "muted", role: "status" });
  // Keep links mounted while the worker reports progress, including the focused one.
  function draw(jobs) {
    let working = false;
    for (const row of rows) {
      const job = jobs.find(item => item.slug === row.slug);
      const busy = job && ["queued", "running"].includes(job.state);
      const label = job ? formats.get(job.content_type) || job.title : "Post unavailable";
      const file = job?.slides?.[0];
      if (!file) row.cover.hidden = true;
      else {
        const url = slideUrl("job", row.slug, file, job.slide_rev);
        if (row.cover.getAttribute("src") !== url) {
          row.cover.src = url;
          row.cover.hidden = false;
        }
      }
      if (row.label.textContent !== label) row.label.textContent = label;
      if (!job) row.link.removeAttribute("href");
      else if (!row.link.hasAttribute("href")) row.link.href = "#/job/" + enc(row.slug);
      row.bar.hidden = !busy;
      let status = job ? STATE_TEXT[job.state] || job.state : "";
      if (busy) {
        working = true;
        const share = percent(job) + "%";
        row.fill.style.width = share;
        status = busyLabel(job) + " · " + share;
      }
      if (row.status.textContent !== status) row.status.textContent = status;
    }
    heading.textContent = working ? "Making " + rows.length + " posts" : "Your posts";
  }
  let request = 0;
  list.refresh = async () => {
    const mine = ++request;
    try {
      const jobs = await api("/api/jobs");
      if (mine !== request) return;
      draw(jobs);
      problem.textContent = "";
    } catch (err) {
      if (mine === request) problem.textContent = err.message || "Pair this device again to see progress.";
    }
  };
  draw(await api("/api/jobs"));
  return [el("a", { class: "back", href: "#/home", text: "‹ Start" }), heading, list, problem,
    el("div", { class: "chips" }, el("a", { class: "chip", href: "#/library", text: "Open Library" }))];
}

function uploadScreen() {
  const life = new AbortController();
  const account = accountField(null, life.signal);
  const file = el("input", { type: "file", accept: "video/*", required: true });
  const title = el("input", { class: "text", maxlength: 80 });
  const go = el("button", { class: "btn", text: "Upload video" });
  const error = el("p", { role: "alert" });
  const progress = el("progress", { max: 100, value: 0, "aria-label": "Upload progress" });
  const status = el("span", { role: "status" });
  let request;
  const cancel = sceneButton("Cancel", () => request.abort());
  const meter = el("div", { class: "scene-stack", hidden: true }, progress, el("div", { class: "row" }, status, cancel));
  const form = el("form", { class: "clip-screen clip-upload scene-stack", onsubmit: upload },
    el("div", { class: "scene-stack" },
      el("label", { class: "field" }, "Choose a recording", file),
      el("p", { class: "muted", text: "Choose a video up to 2 hours long from this device." })),
    el("div", { class: "scene-stack" }, el("label", { class: "field" }, "Title (optional)", title),
      error, go, meter));

  function busy(on) {
    file.disabled = title.disabled = account.select.disabled = go.hidden = on;
    meter.hidden = !on;
    if (on) cancel.focus();
    else go.focus();
  }
  function upload(event) {
    event.preventDefault();
    if (request || life.signal.aborted) return;
    const video = file.files[0];
    if (!video) return file.focus();
    const query = new URLSearchParams({ title: title.value });
    if (account.select.value) query.set("account", account.select.value);
    const xhr = request = new XMLHttpRequest();
    xhr.open("POST", "/api/clips?" + query);
    xhr.responseType = "json";
    error.textContent = "";
    progress.value = 0;
    status.textContent = "Uploading…";
    busy(true);
    xhr.upload.onprogress = event => {
      if (!event.lengthComputable) return;
      progress.value = Math.floor(event.loaded * 100 / event.total);
      status.textContent = progress.value === 100 ? "Checking the video…" : progress.value + "% uploaded";
    };
    xhr.onload = () => {
      if (life.signal.aborted) return;
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response?.slug) location.hash = "#/job/" + enc(xhr.response.slug);
      else error.textContent = xhr.response?.detail || "Could not upload this video.";
    };
    xhr.onerror = () => { error.textContent = "Could not reach your laptop. Try again."; };
    xhr.onabort = () => { error.textContent = "Upload canceled."; };
    xhr.onloadend = () => { request = null; if (!life.signal.aborted) busy(false); };
    xhr.send(video);
  }
  form.dispose = () => { life.abort(); request?.abort(); };
  return [...header("Upload video", "#/workspace"), account.field, form,
    el("a", { class:"back", href:"#/videos", text:"Browse recordings on the laptop" })];
}

function duration(seconds) {
  if (seconds == null) return "";
  const total = Math.round(seconds);
  return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
}

function videoScreen(initialId) {
  const states = { new: "Not used", working: "Working", started: "In progress", clips: "Clips ready", posted: "Posted" };
  const life = new AbortController();
  const { signal } = life;
  const endpoint = "/api/videos";
  const button = (text, onclick, primary = false) =>
    el("button", { class: primary ? "v-primary" : "v-action", text, onclick });
  const search = el("input", { type: "search", placeholder: "Search videos", "aria-label": "Search videos", oninput: filter });
  const status = el("select", { "aria-label": "Filter by status", onchange: filter },
    el("option", { value: "", text: "All statuses" }),
    Object.entries(states).map(([value, text]) => el("option", { value, text })));
  const grid = el("div", { class: "v-grid" });
  const panel = el("aside", { hidden: true, "aria-label": "Video details" });
  const errors = el("div", { role: "alert" });
  const transfers = el("div", { "aria-live": "polite" });
  const picker = el("input", { type: "file", accept: "video/*", multiple: true, hidden: true,
    onchange: () => { add(picker.files); picker.value = ""; } });
  const more = button("Show more", () => {
    const first = grid.children.length;
    limit += 48;
    draw();
    grid.children[first]?.focus();
  });
  const folders = el("dialog", { "aria-label": "Folders" });
  const folderRows = el("div");
  const path = el("input", { placeholder: "Paste folder path", required: true, "aria-label": "Folder path" });
  const folderError = el("div", { role: "alert" });
  folders.append(el("div", { class: "row" }, el("h2", {}, "Folders"), button("Close", () => folders.close())),
    folderRows, el("p", {}, "In File Explorer, right-click the folder and choose Copy as path. Stopping the watch keeps your files."),
    el("form", { onsubmit: event => {
      event.preventDefault();
      changeFolders("", { path: path.value.trim().replace(/^"(.*)"$/, "$1") });
    } }, path, el("button", { class: "v-primary", text: "Watch a folder" })), folderError);
  const shelf = el("section", { class: "shelf",
    ondragover: e => { e.preventDefault(); shelf.classList.add("dropping"); },
    ondragleave: e => { if (!shelf.contains(e.relatedTarget)) shelf.classList.remove("dropping"); },
    ondrop: e => { e.preventDefault(); shelf.classList.remove("dropping"); add(e.dataTransfer.files); }
  }, el("div", { class: "v-main" },
    el("div", { class: "v-head" }, el("h1", {}, "Videos"),
      button("Folders", () => folders.showModal()), button("Add videos", () => picker.click(), true)),
    picker, transfers, errors, el("div", { class: "v-tools" }, search, status), grid, more), panel, folders);
  let videos = [], limit = 48, selected, revision = 0, timer;
  const requests = new Set();
  const lengths = new Map();
  const observer = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting || !target.isConnected) continue;
      observer.unobserve(target);
      const id = target.dataset.id;
      if (!lengths.has(id)) {
        lengths.set(id, api(endpoint + "/info?id=" + enc(id), { signal }).then(info => info.seconds).catch(() => null));
      }
      lengths.get(id).then(seconds => target.textContent = duration(seconds));
    }
  });
  function meta(v) {
    const date = new Date(v.changed * 1000).toLocaleDateString("en-US", { dateStyle: "medium" });
    const size = v.bytes >= 1e9 ? (v.bytes / 1e9).toFixed(1) + " GB" :
      v.bytes >= 1e6 ? Math.round(v.bytes / 1e6) + " MB" : Math.ceil(v.bytes / 1000) + " KB";
    return el("span", { class: "v-meta" }, date + "   ·   " + size,
      el("span", { class: "v-state " + v.state, text: states[v.state] }));
  }
  function card(v) {
    const time = el("span", { class: "v-time", "data-id": v.id, text: duration(v.seconds) });
    if (v.seconds == null) observer.observe(time);
    return el("button", { class: "v-card", "data-id": v.id, "aria-expanded": String(selected === v.id),
      onclick: () => open(v) },
      el("span", { class: "v-thumb" }, el("img", { loading: "lazy", alt: "",
        onerror: event => event.target.remove(), src: endpoint + "/picture?id=" + enc(v.id) }), time),
      el("strong", { text: v.name }), meta(v));
  }
  function draw() {
    observer.disconnect();
    const query = search.value.trim().toLowerCase();
    const matches = videos.filter(v => (!status.value || status.value === v.state) && v.name.toLowerCase().includes(query));
    const focus = document.activeElement.dataset.id;
    grid.replaceChildren(...matches.slice(0, limit).map(card));
    more.hidden = matches.length <= limit;
    if (!matches.length) grid.append(el("p", {}, videos.length ? "No matching videos." :
      "Drop videos here, choose Add videos or watch a folder to get started."));
    if (focus) [...grid.children].find(node => node.dataset.id === focus)?.focus({ preventScroll: true });
  }
  function filter() {
    limit = 48;
    draw();
  }
  function current() {
    return [...grid.children].find(node => node.dataset.id === selected);
  }
  function close() {
    panel.replaceChildren();
    panel.hidden = true;
    syncSheet();
    current()?.setAttribute("aria-expanded", "false");
    (current() || search).focus({ preventScroll: true });
    selected = undefined;
  }
  const account = accountField(null, signal);
  const details = el("div");
  const actionError = el("div", { role: "alert" });
  let opening = false;
  async function start(id) {
    if (opening) return;
    opening = true;
    actionError.textContent = "";
    details.inert = true;
    try {
      const job = await api(endpoint, { json: { id, account: account.select.value || undefined }, signal });
      if (!signal.aborted) location.hash = "#/job/" + enc(job.slug);
    } catch (err) {
      actionError.textContent = err.message;
    } finally {
      opening = details.inert = false;
    }
  }
  function updateDetails(v) {
    const made = v.made || [];
    details.replaceChildren(meta(v), account.field, button(made.length ? "Start another" : "Open in the studio", () => start(v.id), true),
      el("p", { class: "muted" }, "We find clips for videos over 2 minutes. Shorter videos open in the editor. Claude or Codex can edit videos up to 3 minutes long."));
    if (made.length) details.append(el("h2", {}, "Made from ", el("em", {}, "this video")),
      ...made.map(job => el("a", { class: "card", href: "#/job/" + enc(job.slug) },
        job.title || job.slug, el("span", { class: "small", text: job.kind }))));
  }
  function open(v) {
    current()?.setAttribute("aria-expanded", "false");
    selected = v.id;
    current().setAttribute("aria-expanded", "true");
    actionError.textContent = "";
    const exit = button("×", close);
    exit.setAttribute("aria-label", "Close video");
    const query = "?id=" + enc(v.id);
    panel.replaceChildren(el("div", { class: "row" }, el("h2", {}, v.name), exit),
      el("video", { controls: true, playsinline: true, preload: "metadata",
        poster: endpoint + "/picture" + query, src: endpoint + "/file" + query }), details, actionError);
    updateDetails(v);
    panel.hidden = false;
    syncSheet();
    panel.scrollTop = 0;
    exit.focus({ preventScroll: true });
  }
  shelf.onkeydown = event => {
    if (event.key === "Escape" && !folders.open && !panel.hidden) {
      event.preventDefault();
      close();
    }
  };
  async function refresh(data) {
    const mine = ++revision;
    clearTimeout(timer);
    try {
      const result = data || await api(endpoint, { signal });
      if (signal.aborted || mine !== revision) return;
      errors.textContent = "";
      const previous = videos.find(v => v.id === selected);
      const changed = !grid.childElementCount || JSON.stringify(videos) !== JSON.stringify(result.videos);
      videos = result.videos;
      folderRows.replaceChildren(...result.folders.map(f => el("div", { class: "row" },
        el("span", {}, f.path, " (", f.count, ")", f.missing ? " · Missing" : ""),
        button("Stop watching", () => changeFolders("/remove", { id: f.id })))));
      if (changed) draw();
      if (initialId) {
        const target = videos.find(v => v.id === initialId);
        initialId = "";
        if (target) {
          limit = Math.max(limit, videos.indexOf(target) + 1);
          draw();
          open(target);
        } else errors.textContent = "Video unavailable.";
      }
      if (previous) {
        const next = videos.find(v => v.id === selected);
        if (!next) close();
        else if (JSON.stringify(previous) !== JSON.stringify(next)) updateDetails(next);
      }
    } catch (err) {
      if (mine === revision) errors.textContent = err.message || "Could not load videos.";
    } finally {
      if (!signal.aborted && mine === revision && videos.some(v => v.state === "working")) timer = setTimeout(refresh, 5000);
    }
  }
  async function changeFolders(suffix, json) {
    folderError.textContent = "";
    folderRows.inert = path.form.inert = true;
    try {
      await refresh(await api(endpoint + "/folders" + suffix, { json, signal }));
      if (!suffix) path.value = "";
    } catch (err) {
      folderError.textContent = err.message;
    } finally {
      folderRows.inert = path.form.inert = false;
    }
  }
  function add(files) {
    for (const file of files) {
      const xhr = new XMLHttpRequest();
      const progress = el("progress", { max: 100, value: 0, "aria-label": file.name });
      const cancel = button("Cancel", () => xhr.abort());
      const row = el("div", { class: "row" }, el("span", { text: file.name }), progress, cancel);
      transfers.append(row);
      requests.add(xhr);
      xhr.open("POST", endpoint + "/add?name=" + enc(file.name));
      xhr.responseType = "json";
      xhr.upload.onprogress = e => { if (e.lengthComputable) progress.value = 100 * e.loaded / e.total; };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          row.remove();
          refresh();
        } else progress.replaceWith(xhr.response?.detail || "Could not add video.");
      };
      xhr.onerror = () => progress.replaceWith("Connection lost. Try again.");
      xhr.onabort = () => row.remove();
      xhr.onloadend = () => { requests.delete(xhr); cancel.remove(); };
      xhr.send(file);
    }
  }
  const narrow = matchMedia("(max-width: 1139px)");
  function syncSheet() {
    const modal = narrow.matches && !panel.hidden;
    shelf.firstChild.inert = document.querySelector(".top").inert = modal;
    panel.setAttribute("role", modal ? "dialog" : "complementary");
  }
  narrow.addEventListener("change", syncSheet, { signal });
  shelf.refresh = refresh;
  shelf.dispose = () => {
    life.abort();
    panel.hidden = true;
    syncSheet();
    clearTimeout(timer);
    observer.disconnect();
    requests.forEach(xhr => xhr.abort());
    panel.replaceChildren();
  };
  more.hidden = true;
  refresh();
  return [shelf];
}
