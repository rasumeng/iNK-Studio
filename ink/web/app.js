// iNK Studio phone app. Plain JS, no build step. Every piece of data is set with textContent.
"use strict";

const STAGES = ["analysis", "storyboard", "slides", "caption", "songs"];
const PAPERS = [["ivory", "Ivory"], ["midnight", "Midnight"]];
const PLATFORMS = [["instagram", "Instagram"], ["tiktok", "TikTok"]];
const MAX_CARD = 400;  // same limit as MAX_CARD on the laptop
const REEL = "post.reel.text";
const SCENE = "post.reel.scene";
const CLIP = "post.reel.clip";
const CLIP_STAGES = ["listen", "look", "frame", "finds", "analysis", "caption", "songs", "slides"];
const EDITORS = { claude: "Claude", codex: "Codex" };
const CARD_DRAFT = "ink-card-draft";

const view = document.getElementById("view");
let route = "";
let libraryFilter = sessionStorage.getItem("libraryFilter") || "All";
const expanded = new Set();
let renderToken = 0;
let drawn = "";  // the address of the screen on show

// ---------- small helpers ----------

function el(tag, attrs, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

class NotPaired extends Error {}
class Offline extends Error {}
// Bump together with API_VERSION in ink/server.py whenever the page needs something new from the laptop.
const API_VERSION = 34;
let serverOutdated = false;

async function api(path, options = {}) {
  const init = { credentials: "same-origin", ...options };
  if (options.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(options.json);
  }
  let res;
  try { res = await fetch(path, init); }
  catch { throw new Offline("The phone could not reach the laptop. Check that ink serve is running and Tailscale is on."); }
  if (res.status === 401) throw new NotPaired();
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  if (!res.ok) {
    const detail = body && (body.detail || body.error);
    throw Object.assign(new Error(typeof detail === "string" ? detail : `Something went wrong (${res.status})`),
      { status: res.status, currentRevision: body?.current_revision });
  }
  return body;
}

let toastTimer;
function toast(text) {
  const t = document.getElementById("toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 2600);
}

function enc(s) { return encodeURIComponent(s); }

// The version in the URL lets the phone keep each slide and download it only once.
function slideUrl(kind, id, name, rev) {
  const base = kind === "job" ? `/api/jobs/${enc(id)}/slides/${enc(name)}` : `/api/vault/${enc(id)}/slides/${enc(name)}`;
  return rev ? `${base}?v=${enc(rev)}` : base;
}

function percent(job) {
  const p = job.progress || {};
  if (job.state === "queued") return 4;
  if (job.editor && p.stage === "edit") return Math.round(5 + 55 * (p.share ?? 0));
  if (job.editor && p.stage === "slides") return Math.round(60 + 39 * (p.share ?? 0));
  const stages = job.content_type === CLIP ? CLIP_STAGES : STAGES;
  const i = stages.indexOf(p.stage);
  return i < 0 ? 8 : Math.round(((i + (p.share ?? 0.5)) / stages.length) * 100);
}

const STATE_TEXT = {
  planned: "Plan ready",
  queued: "Waiting its turn",
  running: "Working on it",
  error: "Failed",
  "needs run": "Needs a rerun",
  "needs you": "Needs you",
  ready: "Ready to approve",
  approved: "Approved, in the vault",
};

function isCard(post) { return post.content_type === "post.single"; }

function isReel(post) { return [REEL, SCENE, CLIP].includes(post.content_type); }

function statusLine(status, account) { return account ? `${status} · For ${account}` : status; }

function busyLabel(job) {
  if (isCard(job) && ["storyboard", "slides"].includes(job.progress.stage)) return "Drawing the card";
  if (job.editor && job.progress.stage === "edit") return EDITORS[job.editor] + " is editing your video";
  return job.progress.label || STATE_TEXT[job.state];
}

// Runs a button's request once; on failure says why and lets it be tapped again.
async function act(btn, fn) {
  btn.disabled = true;
  try { await fn(); }
  catch (err) {
    btn.disabled = false;
    if (err instanceof NotPaired) throw err;
    toast(err.message);
  }
}

// ---------- theme ----------

const SUN = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const MOON = '<svg viewBox="0 0 24 24"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>';

function systemDark() { return window.matchMedia("(prefers-color-scheme: dark)").matches; }

function applyTheme() {
  const saved = localStorage.getItem("ink-theme");
  const dark = saved ? saved === "dark" : systemDark();
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelectorAll("[data-mode]").forEach(button =>
    button.setAttribute("aria-pressed", String(button.dataset.mode === document.documentElement.dataset.theme)));
  const btn = document.getElementById("theme");
  btn.innerHTML = dark ? SUN : MOON; // fixed icons, no data
  btn.append(dark ? "Light mode" : "Midnight mode");
  btn.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
}

document.getElementById("theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark";
  localStorage.setItem("ink-theme", dark ? "light" : "dark");
  applyTheme();
});
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);

// ---------- notifications ----------

const canNotify = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let pushOn = false;  // this device gets notifications
let pushKey = null;  // the laptop's public key; empty when the package is missing there

function urlBytes(text) {
  return Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
}

async function pushDevice(create) {
  pushKey ||= (await api("/api/notify")).key;
  if (!pushKey) throw new Error(notifyProblem());
  await navigator.serviceWorker.register("/sw.js");
  const { pushManager } = await navigator.serviceWorker.ready;
  let device = await pushManager.getSubscription();
  const key = urlBytes(pushKey), had = device && new Uint8Array(device.options.applicationServerKey || []);
  if (device && had.join() !== key.join()) {  // signed up with an earlier key, which the laptop no longer has
    await device.unsubscribe();
    device = null;
  }
  return device || (create ? pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key }) : null);
}

// Browsers and phones drop a sign-up now and then, so it is renewed each time the app opens.
async function startNotifications() {
  if (!canNotify) return;
  try {
    pushKey = (await api("/api/notify")).key;
    const wanted = localStorage.getItem("ink-notify") === "on" && Notification.permission === "granted";
    if (!pushKey || !wanted) return;
    await api("/api/notify", { json: { device: await pushDevice(true) } });
    pushOn = true;
  } catch { /* the Profile page shows it as off, and it can be turned on there */ }
}

// Must run straight from a tap: iPhones only ask for permission then.
async function notifyOn() {
  if (await Notification.requestPermission() !== "granted") throw new Error("Notifications are blocked for iNK Studio on this device");
  await api("/api/notify", { json: { device: await pushDevice(true), hello: true } });
  localStorage.setItem("ink-notify", "on");
  pushOn = true;
}

async function notifyOff() {
  const device = await pushDevice(false);
  if (device) {
    await api("/api/notify/off", { json: { endpoint: device.endpoint } });
    await device.unsubscribe();
  }
  localStorage.removeItem("ink-notify");
  pushOn = false;
}

// Why this device cannot get notifications yet, or "".
function notifyProblem() {
  if (!canNotify) {
    return /iPhone|iPad/.test(navigator.userAgent) && !navigator.standalone
      ? "On an iPhone, open the studio from its Home Screen icon first. To add it, tap Share in Safari, then Add to Home Screen."
      : "This browser cannot show notifications.";
  }
  if (Notification.permission === "denied") return "Notifications are blocked for iNK Studio. Allow them in this device’s settings, then come back.";
  if (pushKey === "") return "The laptop needs one more package. In the studio’s folder, run  .venv\\Scripts\\python -m pip install -e .  and restart ink serve.";
  return "";
}

function notifyControls() {
  const problem = notifyProblem();
  const button = (text, second, fn) => el("button", { class: "btn" + (second ? " secondary" : ""), type: "button", text,
    onclick: e => act(e.currentTarget, async () => { await fn(); render(true); }) });
  return [
    el("h2", { class: "label", text: "Notifications" }),
    el("p", { class: "muted", text: problem || (pushOn
      ? "On for this device. You hear when something that took a while is ready, needs you or has stopped."
      : "Hear when something that takes a while is ready, needs you or has stopped, even with the studio closed on this device.") }),
    problem ? null : pushOn ? button("Turn off on this device", true, notifyOff) : button("Turn on notifications", false, notifyOn),
  ];
}

if (canNotify) {
  navigator.serviceWorker.addEventListener("message", e => {
    if (typeof e.data?.open === "string" && e.data.open.startsWith("/#/")) location.hash = e.data.open.slice(1);
  });
}

// ---------- live updates ----------

function setOnline(ok, text) {
  const o = document.getElementById("online");
  o.classList.toggle("ok", ok);
  o.classList.toggle("bad", !ok);
  document.getElementById("online-text").textContent = text;
}

let events;
let refreshTimer;
function connectEvents() {
  if (events) events.close();
  events = new EventSource("/api/events");
  events.onopen = () => { setOnline(true, "Laptop online"); checkServer(); };
  events.onerror = () => setOnline(false, "Reconnecting…");
  events.onmessage = () => {
    // Redraw screens that show progress; never the compose box, so typing is not lost.
    if (/^(workspace|home|activity|new|projects|library|vault$|making|job)/.test(route)) {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(() => render(true), 250);
    }
  };
}

// ---------- screens ----------

function header(title, back, note) {
  return [
    back ? el("a", { class: "back", href: back, text: "‹ Back" }) : null,
    el("h1", { text: title }),
    note ? el("p", { class: "muted", text: note }) : null,
  ];
}


class Unchanged extends Error {}
const lastData = {};
// A live update only redraws when the data really changed, so images are never torn down mid-load.
function changed(key, data, refresh) {
  const text = JSON.stringify(data);
  if (refresh && lastData[key] === text) throw new Unchanged();
  lastData[key] = text;
}

function isDraft(post) {
  return !post.id && ["planned", "needs run"].includes(post.state);
}

function projectCard(project, { home = false } = {}) {
  const saved = !!project.id;
  const id = saved ? project.id : project.slug;
  const cover = saved ? project.cover : project.slides[0];
  const busy = ["queued", "running"].includes(project.state);
  const state = saved ? (project.posted ? "Posted" : "Ready to post")
    : project.state === "queued" ? "Queued"
    : busy ? "Working, " + percent(project) + "%"
    : project.state === "needs run" ? "Preview needs updating"
    : project.state === "error" ? "Something went wrong"
    : home && project.state === "planned" ? "Draft"
    : home && project.state === "needs you" ? "Input needed"
    : home && project.state === "ready" ? "Ready for review"
    : project.state === "approved" ? "Approved" : "Look it over";
  const kind = project.from ? "Clip" : project.recording ? "Recording"
    : project.content_type === CLIP ? "Video" : project.content_type === SCENE ? "Reel with moving pictures"
    : project.content_type === REEL ? "Text reel" : isCard(project) ? "Quote card" : "Slides";
  const preview = el("div", { class: isReel(project) ? "preview reel-cover" : "preview" },
    el("span", { "aria-hidden": "true", text: project.title }));
  const still = !home && !saved && !cover && (project.from || project.recording || project.content_type === CLIP);
  if (still) preview.classList.add("recording-still");
  if (cover || still) {
    const image = el("img", {
      src: still ? "/api/jobs/" + enc(id) + "/still?at=1"
        : slideUrl(saved ? "vault" : "job", id, cover, saved ? project.approved_at : project.slide_rev),
      alt: "", loading: "lazy",
      onerror: () => image.remove(),
    });
    preview.append(image);
  }
  if (!home) {
    const icon = isReel(project) ? "\u25b6" : isCard(project) ? "\u270e" : "\u29c9";
    preview.append(el("span", { class: "format-icon", "aria-hidden": "true", text: icon }));
  }
  const status = isDraft(project) && !home ? "Draft" : state === "Look it over" ? "To check" : state;
  const statusClass = saved && !project.posted ? "status saved"
    : !home && (saved || isDraft(project)) ? "status quiet" : "status";
  return el("a", { class: "project", href: saved ? `#/vault/${enc(id)}` : `#/job/${enc(id)}` },
    preview,
    el("div", { class: "details" },
      el("strong", { text: project.title }),
      el("span", { class: "small", text: !home && kind === "Slides" ? "Carousel" : kind }),
      el("span", { class: statusClass, text: status }),
      project.state === "running" && el("div", { class: "bar" }, el("div", { style: `width:${percent(project)}%` }))));
}

// Seconds: a draft says when it last changed, a vault item when it was approved.
const madeAt = item => item.changed || Date.parse(item.approved_at) / 1000 || 0;

async function libraryScreen(refresh) {
  const [jobs, items] = await Promise.all([api("/api/jobs"), api("/api/vault")]);
  changed("library", [jobs, items], refresh);
  const sources = new Map(jobs.map(job => [job.slug, job]));
  const saved = new Set(items.map(item => item.source_job));
  const entries = jobs.filter(job => job.state !== "approved" || !saved.has(job.slug))
    .concat(items.map(item => ({ ...item, from: sources.get(item.source_job)?.from })))
    .sort((a, b) => madeAt(b) - madeAt(a));
  // Insertion order follows the newest member, even if the recording is older.
  const groups = new Map();
  for (const entry of entries) {
    const key = entry.from || (entry.id && !sources.has(entry.source_job) ? entry : entry.source_job || entry.slug);
    if (!groups.has(key)) groups.set(key, { key, parents: [], clips: [] });
    const group = groups.get(key);
    if (entry.from) group.clips.push(entry);
    else group.parents.push(entry);
  }
  const filters = [
    ["All", () => true, "Your posts will appear here."],
    ["Draft", isDraft, "No drafts yet."],
    ["To check", post => !post.id && !isDraft(post) && post.state !== "approved", "You're all caught up."],
    ["Ready to post", post => post.id && !post.posted, "Your approved posts will appear here until you mark them posted."],
    ["Posted", post => post.id && post.posted, "Posts you mark as posted will appear here."],
  ];
  const list = el("div", { class: "projects" });
  const search = el("input", { class: "text project-search", type: "search",
    placeholder: "Search projects and clips", "aria-label": "Search projects and clips" });
  if (refresh) search.value = view.querySelector(".project-search")?.value || "";
  search.oninput = () => show(filters.find(([name]) => name === libraryFilter) || filters[0]);
  const controls = el("div", { class: "chips", role: "group", "aria-label": "Filter library" });
  function show([label, filter, empty]) {
    const query = search.value.trim().toLocaleLowerCase();
    const matches = post => filter(post) && (!query || (post.title || "").toLocaleLowerCase().includes(query));
    libraryFilter = label;
    sessionStorage.setItem("libraryFilter", label);
    for (const button of controls.children) {
      const selected = button.dataset.label === label;
      button.classList.toggle("on", selected);
      button.setAttribute("aria-pressed", String(selected));
    }
    list.replaceChildren();
    list.classList.toggle("post-board", label === "All");
    if (label === "All" && entries.some(matches)) {
      // Keep the board and the filters on the same definitions. A job can
      // briefly be approved before its vault copy appears.
      const lanes = [...filters.slice(2), filters[1], ["Approved", post => !post.id && post.state === "approved"]];
      for (const [label, accepts] of lanes) {
        const inLane = post => matches(post) && accepts(post);
        const count = entries.filter(inLane).length;
        const extra = label === "Draft" || label === "Approved";
        if (extra && !count) continue;
        const title = label === "Ready to post" ? "Ready" : label === "Draft" ? "Drafts" : label;
        const lane = el("section", { class:extra ? "post-lane supplemental" : "post-lane", "aria-label":title },
          el("h2", {}, title, el("small", { text:count })));
        appendGroups(lane, inLane, title);
        if (!count) lane.append(el("p", { class:"muted", text:"No posts in this column." }));
        list.append(lane);
      }
    } else appendGroups(list, matches, label);
    if (!list.childElementCount && query) {
      list.append(el("p", { role: "status", text: "No matching titles in this filter." }));
    } else if (!list.childElementCount) list.append(el("div", { class: "start" },
      el("p", { text: empty }), el("a", { href: "#/studio", text: "Start a post" })));
  }
  function appendGroups(container, include, lane) {
    for (const { key, parents, clips } of groups.values()) {
      const visible = clips.filter(include);
      const rows = parents.filter(include).map(post => projectCard({ ...post, recording: post.recording || !!clips.length }));
      if (!visible.length) {
        container.append(...rows);
        continue;
      }
      const name = sources.get(key)?.title || parents[0]?.title || key;
      const count = visible.length + (visible.length === 1 ? " clip" : " clips");
      const children = el("div", { class: "projects children" }, visible.map(projectCard));
      const caption = rows.length ? count : count + " from " + name;
      let heading = el("strong", { class: "small", text: caption });
      if (visible.length > 3) {
        const groupId = lane + "/" + key;
        children.hidden = !expanded.has(groupId);
        heading = el("button", { class: "back", "data-group": groupId, onclick: () => {
          children.hidden = !children.hidden;
          if (children.hidden) expanded.delete(groupId);
          else expanded.add(groupId);
          update();
        } });
        function update() {
          heading.textContent = caption + (children.hidden ? ", show clips" : ", hide clips");
          heading.setAttribute("aria-expanded", String(!children.hidden));
        }
        update();
      }
      container.append(el("section", { class: "collection", "aria-label": name }, rows, heading, children));
    }
  }
  for (const filter of filters) {
    const [label, matches] = filter;
    controls.append(el("button", { class: "chip", "data-label": label,
      text: (label === "All" ? "All posts" : label) + " (" + entries.filter(matches).length + ")", onclick: () => show(filter) }));
  }
  show(filters.find(([label]) => label === libraryFilter) || filters[0]);
  return [el("section", { class: "library" },
    el("div", { class: "v-head" }, el("h1", {}, "Posts"),
      el("a", { href: "#/videos" }, "Folders"), el("a", { href: "#/post" }, "Publish"),
      el("a", { href: "#/activity" }, "Activity"), el("a", { href: "#/studio" }, "Text posts")), search, controls, list)];
}

// The end of a draft's own screen, away from the buttons used every time.
function deleteDraft(job) {
  const done = job.state === "ready" || job.state === "approved";
  const writing = job.content_type === CLIP ? clipWriting(job.clip)
    : job.own_text && job.slide_texts?.length ? job.slide_texts.join("\n\n") : job.writing;
  const problem = el("div", { role: "alert" });
  const cancel = el("button", { class: "chip", text: "Cancel", onclick: () => dialog.close() });
  const remove = el("button", { class: "btn", text: "Delete", onclick: async () => {
    cancel.disabled = remove.disabled = true;
    problem.textContent = "";
    // The laptop cannot delete a video that this page is still reading.
    const videos = [...view.querySelectorAll("video[src]")].map(video => [video, video.src]);
    for (const [video] of videos) { video.removeAttribute("src"); video.load(); }
    try {
      await api("/api/jobs/" + enc(job.slug), { method: "DELETE" });
    } catch (err) {
      problem.textContent = err.message;
      for (const [video, src] of videos) video.src = src;
      cancel.disabled = remove.disabled = false;
      cancel.focus();
      return;
    }
    if (!dialog.isConnected) return;
    dialog.close();
    const draft = dirtyReview();
    if (draft) draft.dataset.dirty = "false";
    history.replaceState(null, "", "#/library");
    render();
  } });
  const dialog = el("dialog", { class: "clip-correction", "aria-labelledby": "delete-title",
    oncancel: e => { if (remove.disabled) e.preventDefault(); } },
    el("div", { class: "scene-stack" },
      el("h2", { class: "title", id: "delete-title", text: "Delete this draft?" }),
      el("div", { text: "This deletes " + job.title + " and any unsaved edits. Anything in the vault stays." +
        (job.content_type === CLIP && !job.from ? " Any clips you made stay too." : "") }),
      problem, el("div", { class: "btns" }, cancel, remove)));
  return el("footer", { class: "draft-end" }, done && useWords(writing, "back"),
    el("button", { class: "back", text: "Delete", onclick: () => dialog.showModal() }), dialog);
}

function appearanceControls() {
  return [

    el("h2", { class: "label", text: "Appearance" }),
    ...["Ivory", "Midnight"].map((label, i) => {
      const theme = i ? "dark" : "light";
      return el("button", { class: "btn secondary", text: label, "data-mode": theme,
        "aria-pressed": String(document.documentElement.dataset.theme === theme),
        onclick: () => { localStorage.setItem("ink-theme", theme); applyTheme(); } });
    }),
  ];
}

// One of a few options, as chips. The pick is in node.dataset.value.
function choice(label, options, value) {
  const row = el("div", { class: "chips", role: "group", "aria-label": label });
  const pick = (id) => {
    row.dataset.value = id;
    options.forEach(([option], i) => {
      row.children[i].classList.toggle("on", option === id);
      row.children[i].setAttribute("aria-pressed", String(option === id));
    });
  };
  row.append(...options.map(([id, name]) => el("button", { class: "chip", type: "button", text: name, onclick: () => pick(id) })));
  pick(value);
  return row;
}

function platformName(id) { return (PLATFORMS.find(([p]) => p === id) || [id, id])[1]; }

// Filled in after the screen is drawn, so writing never waits for the laptop.
function accountField(saved, signal, minimum = 2) {
  const select = el("select", { class: "text", id: "account" });
  const field = el("label", { class: "field", for: "account", hidden: true }, "For", select);
  api("/api/profile", { signal }).then((profile) => {
    if (profile.accounts.length < minimum) return;
    select.append(...profile.accounts.map((a) => el("option", { value: a.id, text: `${a.name} · ${platformName(a.platform)}` })));
    select.value = profile.accounts.some(a => a.id === saved) ? saved : profile.default;
    field.hidden = false;
  }).catch(() => { /* with no pick the laptop uses the default account */ });
  return { field, select };
}

function compositionScreen(single, reel = false) {
  const limit = single ? MAX_CARD : 20000;
  const key = reel ? "ink-reel-draft" : single ? CARD_DRAFT : "ink-carousel-draft";
  const draft = readDraft(key);
  if (!single && !reel && draft.text == null) draft.text = sessionStorage.getItem("ink-draft");
  const title = el("input", { class: "text", id: "title", maxlength: 60, autocomplete: "off",
    placeholder: "Use the first line", value: draft.title });
  const text = el("textarea", {
    class: "poem", id: single ? "words" : "poem", "aria-describedby": "writing-count writing-error",
    placeholder: reel ? "Paste a quote, tips, a story or a poem" : single ? "Type or paste a few lines…" : "Type or paste your text here…",
  });
  text.value = draft.text || "";
  const paper = (single || reel) ? choice("Paper", PAPERS, draft.template || "ivory") : null;
  if (reel) {
    paper.classList.add("reel-papers");
    for (const [i, button] of [...paper.children].entries()) {
      button.prepend(el("span", { class: "reel-swatch " + PAPERS[i][0], "aria-hidden": "true", text: "Aa" }));
    }
  }
  const account = accountField(draft.account);
  const count = el("span", { class: "small", id: "writing-count" });
  const error = el("p", { id: "writing-error", role: "alert" });
  const submissionError = el("p", { class: "submission-error", role: "alert" });
  const warning = el("p", { class: "fit-note", role: "status" });
  const go = el("button", { class: "btn", type: "submit", text: reel ? "Make the reel" : single ? "Make card →" : "Make slides →" });
  const copy = el("div", { class: "proof-text" });
  const proofTitle = el("div", { class: "reel-proof-title" });
  const frame = el("div", { class: "proof-frame" }, reel && proofTitle, copy);
  const proof = el("div", { class: reel ? "proof reel-proof" : single ? "proof" : "proof cover", "aria-hidden": "true" }, frame);
  const style = el("span", { class: "small" });

  // Fit the local draft to the renderer's proportions. Production determines final line breaks.
  function fit() {
    if (!proof.isConnected || !frame.clientHeight) return;
    const height = reel ? frame.clientHeight - copy.offsetTop : frame.clientHeight;
    let size = reel ? 112 : single ? 84 : 120;
    do {
      copy.style.fontSize = size / 10.8 + "cqw";
      const fits = copy.scrollHeight <= height;
      const wrapped = copy.scrollHeight > (copy.textContent.split("\n").length + 0.1) * parseFloat(getComputedStyle(copy).lineHeight);
      if (fits && (!single || !wrapped || size <= 44)) break;
      size -= 4;
    } while (size >= 40);
    warning.textContent = copy.scrollHeight > height
      ? (reel ? "This line may need to be shorter." : "This text may not fit. Try fewer lines or a shorter quote.") : "";
  }
  function draw() {
    const characters = Array.from(text.value);
    const length = characters.length;
    count.textContent = length.toLocaleString() + " / " + limit.toLocaleString();
    const over = length > limit;
    count.classList.toggle("over", over);
    text.setAttribute("aria-invalid", String(over));
    error.textContent = over ? "Shorten your writing by " + (length - limit) + " characters." : "";
    const first = text.value.trim().split("\n", 1)[0].trim().replace(/[.,;:!?]+$/, "");
    const content = reel ? text.value.trim().split("\n", 1)[0].trim() : single ? characters.slice(0, limit).join("") : title.value.trim() || Array.from(first).slice(0, 60).join("");
    proofTitle.textContent = title.value.trim() || Array.from(first).slice(0, 60).join("");
    copy.textContent = content.trim() ? content : (single || reel) ? "Your words here" : "Your title here";
    const midnight = paper?.dataset.value === "midnight";
    proof.classList.toggle("midnight", midnight);
    style.textContent = (midnight ? "Midnight" : "Ivory") + (reel ? " · 9:16" : " · 4:5");
    fit();
  }
  function keep() {
    sessionStorage.setItem(key, JSON.stringify({
      text: text.value, title: title.value, template: paper?.dataset.value,
      account: account.select.value || draft.account,
    }));
    submissionError.textContent = "";
    draw();
  }
  title.addEventListener("input", keep);
  text.addEventListener("input", keep);
  paper?.addEventListener("click", keep);
  account.select.addEventListener("change", keep);
  draw();
  const observer = new ResizeObserver(fit);
  observer.observe(proof);
  window.addEventListener("hashchange", () => observer.disconnect(), { once: true });
  document.fonts.ready.then(fit);

  async function submit(event) {
    event.preventDefault();
    if (go.disabled) return;
    if (!text.value.trim() || Array.from(text.value).length > limit) {
      if (!text.value.trim()) error.textContent = reel ? "Enter your text first." : single ? "Enter a quote first." : "Enter your text first.";
      text.setAttribute("aria-invalid", "true");
      text.focus();
      return;
    }
    const payload = { text: text.value, title: title.value, account: account.select.value || undefined };
    if (single || reel) Object.assign(payload, { content_type: reel ? REEL : "post.single", template: paper.dataset.value });
    const snapshot = sessionStorage.getItem(key);
    go.disabled = true;
    submissionError.textContent = "";
    try {
      const job = await api("/api/jobs", { json: payload });
      if (sessionStorage.getItem(key) === snapshot) {
        sessionStorage.removeItem(key);
        if (!single && !reel) sessionStorage.removeItem("ink-draft");
      }
      if (go.isConnected) location.hash = "#/job/" + enc(job.slug);
    } catch (err) {
      submissionError.textContent = err instanceof NotPaired ? "Pair this device again to continue. Your draft is still here." : err.message;
      go.disabled = false;
    }
  }

  const editor = el("div", { class: "writing" },
    el("label", { class: "field", for: "title" }, reel ? "Title" : single ? "Project title" : "Cover title", title),
    single && el("p", { class: "muted", text: "The project title stays off the card." }),
    el("div", { class: "row" },
      el("label", { for: text.id, text: reel ? "Your text" : single ? "Your quote" : "Original writing" }), count),
    text, error,
    reel && el("p", { class: "muted", text: "Each line or sentence gets its own screen." }),
    reel && el("div", { class: "field" }, "Paper", paper),
    account.field);
  const preview = el("section", { class: "writing-preview" },
    el("div", { class: "row" }, el("strong", { text: reel ? "Reel preview" : single ? "Card preview" : "Cover preview" }), style),
    proof, warning,
    !reel && paper,
    !reel && el("p", { class: "muted", text: single ? "Line breaks may shift during production." : "The studio divides your writing into slides during production." }));
  const actions = el("div", { class: "writing-actions" }, submissionError,
    el("p", { class: "muted", text: "Only spelling is corrected. You review every change." }), go);
  return [
    el("a", { class: "back", href: "#/words", text: "‹ Words" }),
    reel ? el("h1", { class: "prompt", text: "Text reel" }) : el("h1", { class: "prompt" }, single ? "Quote " : "Text ", el("em", { text: single ? "card" : "carousel" })),
    el("form", { class: reel ? "composition reel-compose" : "composition", onsubmit: submit }, editor, preview, actions),
  ];
}


function readDraft(key) {
  try { return JSON.parse(sessionStorage.getItem(key)) || {}; } catch { return {}; }
}

// Opens the card screen with the poem's quote already in it.
function quoteCardLink(job) {
  if (isCard(job) || !job.quote) return null;
  return el("a", {
    class: "btn secondary", href: "#/card", text: "Make a quote card",
    onclick: (e) => {
      const old = readDraft(CARD_DRAFT).text;
      if (old && old !== job.quote && !confirm("Replace the card you were writing?")) { e.preventDefault(); return; }
      sessionStorage.setItem(CARD_DRAFT, JSON.stringify({ text: job.quote, title: job.title }));
    },
  });
}

const PLAY = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M1 0l8 5-8 5z"/></svg>';

function songRow(song) {
  const cut = song.lastIndexOf(" - ");
  const title = cut < 0 ? song : song.slice(0, cut);
  const artist = cut < 0 ? "" : song.slice(cut + 3);
  const play = el("a", {
    class: "chip", href: `https://open.spotify.com/search/${enc(`${title} ${artist}`.trim())}`,
    target: "_blank", rel: "noopener noreferrer", "aria-label": `Find ${title} in Spotify`,
  });
  play.innerHTML = PLAY; // fixed icon, no data
  play.append("Play");
  return el("div", { class: "row" },
    el("span", {}, el("div", { class: "title", text: title }), artist ? el("div", { class: "small", text: artist }) : null),
    play);
}

function songsList(songs) {
  if (!songs.length) return null;
  return [
    el("h2", { class: "label", text: "Songs to pick from" }),
    el("div", { class: "card" }, songs.slice(0, 3).map(songRow),
      songs.length > 3 && el("details", { class: "more-songs" },
        el("summary", { class: "small", text: `${songs.length - 3} more` }), songs.slice(3).map(songRow))),
    el("p", { class: "muted", text: "Play searches for the song in Spotify. The saved song list stays titles only." }),
  ];
}

function copyButton(text) {
  return el("button", {
    class: "btn secondary", type: "button", text: "Copy caption",
    onclick: async () => {
      try { await navigator.clipboard.writeText(typeof text === "function" ? text() : text); toast("Caption copied"); }
      catch { toast("Press and hold the caption to copy it"); }
    },
  });
}

async function saveAll(kind, id, names, label, rev) {
  try {
    const files = await Promise.all(names.map(async (n) => {
      const res = await fetch(slideUrl(kind, id, n, rev), { credentials: "same-origin" });
      if (!res.ok) throw new Error("could not load a slide");
      return new File([await res.blob()], `${label}-${n}`, { type: "image/png" });
    }));
    if (navigator.canShare && navigator.canShare({ files })) {
      await navigator.share({ files });
      return;
    }
  } catch (err) {
    if (err && err.name === "AbortError") return;
  }
  toast(`Press and hold ${names.length === 1 ? "the image" : "each slide"}, then Save to Photos`);
}

function slideStrip(kind, id, names, rev) {
  return el("div", { class: "slides" },
    names.map((n, i) => el("img", { src: slideUrl(kind, id, n, rev), alt: names.length === 1 ? "The finished image" : `Slide ${i + 1} of ${names.length}`, decoding: "async" })));
}

// Keep the position even if a live update briefly replaces the preview with progress.
let reviewPosition;

// Keep measurements away from the editable DOM and its caret.
function slideCanvas(job, position, { onSlide, onStatus, onText, onArrange, rows }) {
  const reel = isReel(job), unit = reel ? "screen" : "slide";
  const [width, height] = reel ? [1080, 1920] : [1080, 1350];
  const frame = el("iframe", { src: `/template/${reel ? "reel" : "slide"}.html`, title: `${unit} preview`, tabindex: -1, style: `width:${width}px;height:${height}px` });
  const measure = frame.cloneNode();
  measure.className = "measure";
  measure.setAttribute("aria-hidden", "true");
  const layer = el("div", { class: "hit-layer", tabindex: 0, role: "group",
    "aria-label": `${reel ? "Screen" : "Slide"} elements. Select one to move it with arrow keys. Shift moves one pixel. Escape deselects.` });
  const sheet = el("div", { class: reel ? "sheet reel-sheet" : "sheet" }, frame, measure, layer, reel && ["top", "bottom"].map(edge => el("span", { class: "reel-guide", "data-edge": edge, text: "Instagram covers this" })));
  const tools = el("div", { class: "element-tools", role: "group", "aria-label": "Selected element" });
  const hidden = el("div", { class: "element-tools" });
  const hint = el("p", { class: "muted" });
  const counter = el("span", { role: "status" });
  const prev = el("button", { class: "icon-btn", text: "←", "aria-label": "Previous " + unit, onclick: () => go(-1) });
  const next = el("button", { class: "icon-btn", text: "→", "aria-label": "Next " + unit, onclick: () => go(1) });
  const controls = el("div", { class: "sample-controls" }, prev, counter, next);
  const strip = el("div", { class: "review-thumbs" });
  const stage = el("section", { class: "sample-stage review-stage", "aria-label": "Post preview" },
    sheet, tools, hint, hidden, controls, strip);
  let data, selected, drag, boxes = {}, errors = {}, size, drawn, typing = false;
  let revision = 0, running = false, refit = false, ready = 0, loadError = "";
  const index = () => position.index;
  const look = (i = index()) => rows[reel ? 0 : i].look;
  const scale = () => sheet.getBoundingClientRect().width / width;
  const observer = new ResizeObserver(() => { frame.style.transform = `scale(${scale()})`; });
  const unchecked = new Set();
  const papers = [];
  for (const copy of [frame, measure]) copy.onload = async () => {
    const doc = copy.contentDocument;
    if (!copy.contentWindow.fitSize || !copy.contentWindow.startTyping) {
      loadError = "Couldn’t load the slide template. Reload to try again.";
      onStatus(loadError);
      return;
    }
    // edit.js declares these as lexical constants, not window properties.
    const bridge = doc.createElement("script");
    bridge.textContent = "window.slideSize = { textSize, setTextSize };";
    doc.head.append(bridge);
    if (copy === measure) copy.contentWindow.measureOnly();
    else {
      observer.observe(sheet);
      doc.addEventListener("pointerdown", e => {
        if (typing && !e.target.closest('[contenteditable="true"]')) finish();
      });
    }
    papers.push(doc.head.appendChild(doc.createElement("style")));
    try {
      await Promise.all([...doc.fonts].map(font => font.load()));
    } catch {
      loadError = "Couldn’t load the slide fonts. Reload to try again.";
      onStatus(loadError);
      return;
    }
    if (++ready === 2) draw();
  };

  function draw() {
    revision++;
    if (loadError) { onStatus(loadError); return; }
    if (!data || ready !== 2 || !stage.isConnected || drag?.offset) return;
    onStatus(null);
    if (running) return;
    running = true;
    requestAnimationFrame(async () => {
      const ticket = revision;
      const stale = () => ticket !== revision || !stage.isConnected;
      const renderer = measure.contentWindow, visible = frame.contentWindow;
      const i = index();
      try {
        if (stale() || !data || drag?.offset) return;
        const { pages, styles, template, single } = data;
        if (refit) {
          for (const paper of papers) paper.textContent = styles[template];
          sheet.classList.toggle("midnight-sheet", template === "midnight");
          const valid = pages.filter(Boolean);
          const fit = valid.length ? await renderer.fitSize(valid, single) : {};
          if (stale()) return;
          if (fit.bad != null) {
            const bad = pages.indexOf(valid[fit.bad]);
            sheet.classList.toggle("invalid", !typing);
            onStatus(`Text won’t fit on ${single ? "the card" : unit + " " + (bad + 1)}. Shorten it or split it.`);
            return;
          }
          size = fit.size;
          errors = {};
          unchecked.clear();
          pages.forEach((page, k) => { if (page) unchecked.add(k); });
          refit = false;
        }
        // Check the current page last so the measuring copy holds its exact font size.
        unchecked.delete(i);
        for (const k of [...unchecked, i]) {
          if (!pages[k]) continue;
          const off = await renderer.drawSlide(pages[k], size, look(k));
          if (stale()) return;
          errors[k] = off;
          unchecked.delete(k);
        }
        sheet.classList.toggle("invalid", !typing && !pages[i]);
        if (typing) {
          if (pages[i]) visible.slideSize.setTextSize(renderer.slideSize.textSize());
        } else if (pages[i]) {
          await visible.drawSlide(pages[i], size, look());
          if (stale()) return;
          drawn = pages[i];
          boxes = visible.slideBoxes();
          if (selected) markBoxes(); else select(null);
        }
        const bad = errors[i]?.length ? i : Object.keys(errors).find(k => errors[k].length);
        onStatus(bad == null ? "" : `The ${errors[bad][0]} runs off ${single ? "the card" : unit + " " + (+bad + 1)}. Move or reset it.`);
      } catch {
        if (!stale()) onStatus(`Couldn’t draw the ${unit}. Try refreshing the preview.`);
      } finally {
        running = false;
        if (ticket !== revision) draw();
      }
    });
  }

  // The pointerup handler focuses the editor synchronously. Suppress the
  // follow-up mouse events that would select a word under the second tap.
  layer.addEventListener("touchend", e => {
    if (typing && e.cancelable) e.preventDefault();
  }, { passive: false });

  function begin(point) {
    if (!drawn || drawn !== data?.pages[index()] || typing) return;
    typing = true;
    onSlide(index());
    sheet.classList.add("typing");
    document.addEventListener("click", outside, true);
    document.addEventListener("focusin", outside, true);
    tools.replaceChildren(el("button", { text: "Done", onclick: () => finish(true) }));
    hidden.hidden = true;
    hint.hidden = true;
    frame.contentWindow.startTyping(drawn, {
      point, onText: text => onText(index(), text), onDone: () => finish(true),
    });
  }
  function stopListening() {
    document.removeEventListener("click", outside, true);
    document.removeEventListener("focusin", outside, true);
  }
  function finish(focus = false) {
    if (!typing) return;
    typing = false;
    stopListening();
    const text = frame.contentWindow.stopTyping();
    if (text != null) onText(index(), text);
    sheet.classList.remove("typing");
    hidden.hidden = hint.hidden = false;
    select("text");
    draw();
    if (focus) layer.focus({ preventScroll: true });
  }
  function outside(e) {
    // Expanding the toolbar before a tap lands can move its target. Navigation
    // and Save already finish typing in their own click handlers.
    if (e.type === "focusin" && !e.target.matches(":focus-visible")) return;
    if (typing && !e.target.closest(".save-bar button, .sample-controls, .review-thumbs") &&
        !tools.contains(e.target) && !sheet.contains(e.target)) finish();
  }

  function markBoxes() {
    for (const button of [...layer.children]) {
      if (!boxes[button.dataset.name]) button.remove();
    }
    for (const [name, b] of Object.entries(boxes)) {
      let hit = layer.querySelector(`[data-name="${name}"]`);
      if (!hit) {
        hit = el("button", { class: "element-hit", "data-name": name, "aria-label": "Select " + name,
          onclick: e => { if (!e.detail) select(name); } });
        layer.append(hit);
      }
      hit.setAttribute("aria-pressed", String(selected === name));
      Object.assign(hit.style, {
        left: (b.left + b.right) / 21.6 + "%", top: (b.top + b.bottom) / (height / 50) + "%",
        width: (b.right - b.left) / 10.8 + "%", height: (b.bottom - b.top) / (height / 100) + "%",
      });
    }
  }

  function change(name, patch) {
    onArrange();
    const slide = { ...look() };
    const item = patch ? { ...slide[name], ...patch } : {};
    const defaults = { x: 0, y: 0, size: 100, align: "left", hide: false };
    for (const key of Object.keys(item)) if (item[key] === defaults[key]) delete item[key];
    if (Object.keys(item).length) slide[name] = item;
    else delete slide[name];
    rows[reel ? 0 : index()].look = slide;
    if (reel) rows.forEach((_, i) => unchecked.add(i));
    else unchecked.add(index());
    draw();
  }

  function select(name) {
    selected = name;
    layer.classList.toggle("moving", !!name);
    markBoxes();
    tools.replaceChildren();
    hidden.replaceChildren();
    const moveHint = window.matchMedia("(pointer: coarse)").matches
      ? "Drag to move" : "Drag to move · Arrow keys nudge · Shift for 1 px";
    hint.textContent = name ? moveHint : "Select an element to arrange it.";
    const action = (text, onclick, label = text) => el("button", { text, onclick, "aria-label": label });
    for (const [key, item] of Object.entries(look())) {
      if (item.hide) hidden.append(action("Show " + key, () => { change(key, { hide: false }); select(key); }));
      else if (!name && errors[index()]?.includes(key)) hidden.append(action("Reset " + key, () => { change(key); select(null); }));
    }
    if (!name) return;
    const update = patch => {
      change(name, patch);
      sync();
    };
    const sync = () => {
      const own = look()[name] || {};
      minus.disabled = own.size === 50;
      plus.disabled = own.size === 200;
      for (const button of tools.querySelectorAll("[data-align]"))
        button.setAttribute("aria-pressed", String(button.dataset.align === (own.align || "left")));
    };
    const resize = delta => update({ size: Math.max(50, Math.min(200, (look()[name]?.size || 100) + delta)) });
    const minus = action("−", () => resize(-5), "Decrease size");
    const plus = action("+", () => resize(5), "Increase size");
    if (name !== "rule") tools.append(minus, plus);
    if (name === "text") {
      tools.append(action("Edit text", () => begin()));
      for (const align of ["left", "center", "right"]) {
        const button = action("", () => update({ align }), "Align " + align);
        button.dataset.align = align;
        tools.append(button);
      }
    } else tools.append(action("Hide", () => { change(name, { hide: true }); select(null); layer.focus(); }));
    tools.append(action("Reset", () => update(null)), action("✓", () => {
      select(null);
      layer.focus();
    }, "Done arranging"));
    sync();
  }

  function offset(x, y) {
    const clamp = (n, limit) => Math.max(-limit, Math.min(limit, Math.round(n)));
    return { x: clamp(x, width), y: clamp(y, height) };
  }
  layer.onpointerdown = e => {
    if (!data || !e.isPrimary || e.button !== 0) return;
    const name = e.target.dataset.name;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, name, swipe: !selected,
      box: boxes[name], own: look()[name] || {}, scale: scale(), hit: e.target };
    layer.setPointerCapture(e.pointerId);
  };
  layer.onpointermove = e => {
    if (drag?.id !== e.pointerId) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    drag.moved = true;
    if (!drag.box || (drag.swipe && e.pointerType === "touch")) return;
    if (selected !== drag.name) select(drag.name);
    const { box, own, scale } = drag;
    const snap = (delta, center) => Math.abs(delta - center) < 16 ? center : delta;
    if (!drag.offset) revision++;
    drag.offset = offset((own.x || 0) + snap(dx / scale, width / 2 - (box.left + box.right) / 2),
      (own.y || 0) + snap(dy / scale, height / 2 - (box.top + box.bottom) / 2));
    drag.frame ||= requestAnimationFrame(() => {
      const { x, y } = drag.offset;
      frame.contentWindow.moveElement(drag.name, x, y);
      drag.hit.style.translate = `${(x - (own.x || 0)) * scale}px ${(y - (own.y || 0)) * scale}px`;
      drag.frame = null;
    });
  };
  function release() {
    const last = drag;
    drag = null;
    if (last?.frame) cancelAnimationFrame(last.frame);
    if (last?.offset) last.hit.style.translate = "";
    return last;
  }
  layer.onpointercancel = () => { if (release()?.offset) draw(); };
  layer.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    const last = release(), dx = e.clientX - last.x;
    if (last.offset) change(last.name, last.offset);
    else if (!last.moved) {
      if (last.name === "text" && selected === "text") {
        const bounds = sheet.getBoundingClientRect();
        begin({ x: (e.clientX - bounds.left) / last.scale, y: (e.clientY - bounds.top) / last.scale });
        return;
      }
      select(last.name);
    } else if (last.swipe && !selected && Math.abs(dx) > Math.max(32, Math.abs(e.clientY - last.y))) go(dx < 0 ? 1 : -1);
    layer.focus({ preventScroll: true });
  };
  stage.onkeydown = e => {
    if (typing) {
      if (e.key === "Escape") finish(true);
      return;
    }
    if (!data || e.altKey || e.metaKey || e.ctrlKey) return;
    if (e.key === "Escape") { select(null); layer.focus(); return; }
    const direction = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!direction) return;
    const [dx, dy] = direction;
    if (!selected && !dx) return;
    e.preventDefault();
    if (!selected) go(dx);
    else {
      const item = look()[selected] || {}, step = e.shiftKey ? 1 : 10;
      change(selected, offset((item.x || 0) + step * dx, (item.y || 0) + step * dy));
    }
  };

  function go(step) {
    const i = index() + step;
    if (!rows[i]) return;
    finish();
    position.index = i;
    onSlide(i);
    show();
    if (strip.contains(document.activeElement)) strip.children[i]?.focus({ preventScroll: true });
  }
  function show() {
    const i = index(), count = rows.length;
    release();
    drawn = null;
    boxes = {};
    select(null);
    controls.hidden = isCard(job);
    strip.hidden = isCard(job) || reel;
    prev.disabled = !i;
    next.disabled = i === count - 1;
    counter.textContent = `${i + 1} / ${count}`;
    if (!strip.hidden && strip.children.length !== count) {
      strip.replaceChildren(...rows.map((_, k) => el("button", {
        "aria-label": "Show " + unit + " " + (k + 1), onclick: () => go(k - index()),
      }, job.slides[rows[k].original] ? el("img", {
        src: slideUrl("job", job.slug, job.slides[rows[k].original], job.slide_rev), alt: "",
      }) : String(k + 1))));
    }
    if (!strip.hidden) {
      for (const thumb of strip.children) thumb.removeAttribute("aria-current");
      const current = strip.children[i];
      current.setAttribute("aria-current", "true");
      strip.scrollLeft = current.offsetLeft - (strip.clientWidth - current.offsetWidth) / 2;
    }
    draw();
  }
  return {
    stage,
    choose: i => go(i - index()),
    finish,
    dispose() {
      release();
      observer.disconnect();
      stopListening();
    },
    invalidate(structure) {
      revision++;
      data = null;
      if (structure) show();
    },
    update(preview) {
      data = preview;
      refit = true;
      if (!counter.textContent) show();
      else draw();
    },
  };
}


function reelPlayer(src, poster) {
  return el("section", { class: "sample-stage reel-stage", "aria-label": "Reel preview" },
    el("video", { src, poster, controls: true, playsinline: true, preload: "metadata", "aria-label": "Reel video" }));
}

function saveReel(id, voiced, recorded) {
  const href = `/api/vault/${enc(id)}/video`;
  const filename = "ink-reel.mp4";
  const download = el("a", { class: "btn secondary", href, download: filename, text: "Save video" });
  const save = el("button", { class: "btn", type: "button", text: "Save video", onclick: async () => {
    save.disabled = true;
    try {
      const res = await fetch(href, { credentials: "same-origin" });
      if (!res.ok) throw new Error("Could not load the video");
      const files = [new File([await res.blob()], filename, { type: "video/mp4" })];
      if (navigator.canShare({ files })) {
        await navigator.share({ files });
        return;
      }
    } catch (err) {
      if (err.name === "AbortError") return;
    } finally {
      save.disabled = false;
    }
    save.replaceWith(download);
    download.focus();
    download.click();
  } });
  return el("div", { class: "types" },
    el("p", { class: "muted", text: recorded ? "Save your edited video to your device."
      : voiced === "computer" ? "A computer voice is in the video, so turn on Instagram’s AI label when you post. You can add a quiet song under it."
      : voiced ? "Your voice is in the video. In Instagram you can add a quiet song under it." : "Silent on purpose. Add a song in Instagram." }),
    navigator.canShare && navigator.share ? save : download);
}

async function jobScreen(slug, refresh, page) {
  const job = await api(`/api/jobs/${enc(slug)}`);
  if (refresh && dirtyReview()) throw new Unchanged();
  changed(`job/${slug}`, job, refresh);
  if (!refresh || reviewPosition?.slug !== slug) reviewPosition = { slug, index: 0 };
  const nodes = await jobContent(job, page);
  const result = job.clip?.only_clips && page === "whole" ? nodes : [...nodes, deleteDraft(job)];
  if (nodes.some(node => node?.matches?.(".review, .clip-list"))) return result;
  return [el("section", { class: "job-status" }, result)];
}

function jobContent(job, page) {
  const { slug } = job;
  const editing = page === "plan";
  const reel = isReel(job), unit = reel ? "screen" : "slide";
  const recording = hasClipList(job);
  const out = header(job.title, job.from ? "#/job/" + enc(job.from) : "#/library", statusLine(STATE_TEXT[job.state] || job.state, job.account));
  if (job.from) out[0].textContent = "‹ All clips";

  if (job.state === "queued" || job.state === "running") {
    out.push(el("div", { class: "card", role: "status" },
      el("span", { class: "title", text: busyLabel(job) }),
      el("div", { class: "bar" }, el("div", { style: `width:${percent(job)}%` })),
      el("span", { class: "small", text: pushOn ? "You can leave this screen. You’ll get a notification if it takes a while."
        : "You can leave this screen. It keeps going on the laptop." })));
    if (!pushOn && !notifyProblem()) {
      out.push(el("button", { class: "btn secondary", type: "button", text: "Tell me when it’s done",
        onclick: e => act(e.currentTarget, async () => { await notifyOn(); delete lastData[`job/${slug}`]; render(true); }) }));
    } else if (!pushOn) out.push(el("a", { class: "back", href: "#/settings", text: "Get told when it’s done →" }));
    return out;
  }

  if (recording && job.state !== "needs run") {
    if (!editing && page !== "whole") return clipList(job, out[0]);
    out[0].href = "#/job/" + enc(slug);
    out[0].textContent = "‹ All clips";
  }
  const spelling = [];
  if (job.state === "error" || job.state === "needs run") {
    const rerun = el("button", {
      class: "btn", type: "button", text: "Run again",
      onclick: async () => { await api(`/api/jobs/${enc(slug)}/run`, { method: "POST" }); render(true); },
    });
    if (job.state === "needs run") return [...out, job.clip?.problem && el("p", { role: "alert", text: job.clip.problem }), rerun];
    spelling.push(el("div", { class: "card hl" },
      el("span", { class: "warn", text: "It stopped with an error" }),
      el("span", { class: "small", text: job.progress?.error || "No details" }), rerun));
  }

  if (job.fixed.length) {
    spelling.push(el("h2", { class: "title", text: "Spelling fixed" }),
      el("div", { class: "card" }, job.fixed.map((f) =>
        el("span", { class: "fix" }, el("s", { text: f.from }), " → ", el("span", { text: f.to })))));
  }

  if (job.unsure.length) {
    spelling.push(el("h2", { class: "title", text: "Check these words" }));
    for (const u of job.unsure) {
      const send = async (replacement) => {
        try {
          await api(`/api/jobs/${enc(slug)}/fixes`, { json: { fixes: { [u.word]: replacement } } });
          render(true);
        } catch (err) { if (err instanceof NotPaired) throw err; toast(err.message); }
      };
      spelling.push(el("div", { class: "card hl" },
        el("span", { class: "fix", text: u.word }),
        el("span", { class: "small", text: u.suggestion ? `Did you mean “${u.suggestion}”?` : "Not in the dictionary." }),
        el("div", { class: "btns" },
          u.suggestion ? el("button", { class: "btn secondary", type: "button", text: `Use “${u.suggestion}”`, onclick: () => send(u.suggestion) }) : null,
          el("button", { class: "btn secondary", type: "button", text: "Keep as written", onclick: () => send(u.word) }))));
    }
  }

  const actions = [];
  if (job.state === "ready") {
    actions.push(el("button", {
      class: "btn", type: "button", text: reel ? "Approve reel" : "Approve and save to vault",
      onclick: async (e) => {
        e.target.disabled = true;
        try {
          const item = await api(`/api/jobs/${enc(slug)}/approve`, { method: "POST" });
          toast("Saved to the vault");
          location.hash = `#/vault/${enc(item.id)}`;
        } catch (err) { if (err instanceof NotPaired) throw err; toast(err.message); e.target.disabled = false; }
      },
    }));
  } else if (job.state === "needs you") {
    spelling.push(el("p", { class: "muted", text: `Answer the words above. The ${reel ? "video is" : isCard(job) ? "card is" : "slides are"} redrawn after each answer.` }));
  } else if (job.state === "approved") {
    actions.push(el("a", { class: "btn secondary", href: "#/library", text: "Open the library" }));
  }
  const single = isCard(job);
  const title = el("input", { "aria-label": "Post title", maxlength: 80, value: job.title });
  out[1].replaceChildren(title);
  if (job.state === "approved") out[2].append(" · Saving changes requires a new approval.");
  const caption = el("textarea", { class: "caption", "aria-label": "Caption", maxlength: 2200, rows: 5 });
  caption.value = job.caption || "";
  if (job.content_type === SCENE) return sceneScreen(job, out, spelling, actions, title, caption, editing);
  if (job.content_type === CLIP) return clipScreen(job, out, spelling, actions, title, caption, editing);
  const paper = choice("Paper", PAPERS, job.template || "ivory");
  const note = el("textarea", { class: "poem small-text", "aria-label": "Note for the studio", maxlength: 500,
    placeholder: "For example, give the last line its own slide" });
  note.value = job.note || "";
  const carousel = !single && !reel;
  const first = carousel ? 1 : 0;
  const available = job.slide_texts.length > 0;
  const savedTiming = { pace: "natural", pauses: [], emphasis: null, cover: 0, ...job.reel };
  const rows = (carousel ? [job.title, ...job.slide_texts] : job.slide_texts).map((text, i) => ({
    text, original: i, look: job.look?.[i] || {}, pause: savedTiming.pauses.includes(i),
    emphasis: savedTiming.emphasis === i, cover: savedTiming.cover === i,
  }));
  reviewPosition.index = Math.min(reviewPosition.index, Math.max(0, rows.length - 1));
  const current = () => rows[reviewPosition.index];
  const list = el("div", { class: "slide-list" });
  const reset = el("button", { class: "btn secondary", text: "Start over from the original", onclick: startOver });
  const undo = el("button", { class: "chip", text: "Undo", hidden: true, onclick: () => {
    rows.splice(0, rows.length, ...previous.rows);
    rebuild(previous.index);
  } });
  let previous, fields = [];
  const label = i => single ? "Card text" : reel ? `Screen ${i + 1}` : i ? `Slide ${i + 1}` : "Slide 1 · Title";
  const limit = i => i < first ? 80 : single ? MAX_CARD : 1200;
  function problemAt(i) {
    const text = rows[i].text;
    if (!text.trim()) return i < first ? "Enter a title." : `Enter text for ${label(i).toLowerCase()}.`;
    return [...text].length > limit(i) ? `Shorten ${label(i).toLowerCase()} to ${limit(i)} characters.` : "";
  }
  function openRow(i) {
    fields.forEach((field, k) => { field.row.open = k === i; });
    if (!undo.hidden) fields[i].row.append(undo);
    if (reel) markLines();
  }
  function clearUndo() {
    previous = null;
    undo.hidden = true;
  }
  function write(i, text) {
    if (text === rows[i].text) return;
    clearUndo();
    rows[i].text = text;
    if (i < first) title.value = text;
    const { input, excerpt } = fields[i];
    if (input.value !== text) input.value = text;
    excerpt.textContent = text;
    pictureChange(200);
  }
  function rebuild(i, snapshot) {
    previous = snapshot;
    undo.hidden = !previous;
    reviewPosition.index = i;
    buildList();
    pictureChange(0, true);
    fields[i].input.focus();
  }
  function restructure(i, action) {
    const row = rows[i], above = rows[i - 1];
    if (action === "split" || action === "add") {
      let text = "";
      if (action === "split") {
        const at = fields[i].input.selectionStart;
        text = row.text.slice(at);
        if (!text.trim() || !row.text.slice(0, at).trim()) {
          toast("Place the cursor between two parts of the text.");
          fields[i].input.focus();
          return;
        }
        row.text = row.text.slice(0, at);
      }
      rows.splice(i + 1, 0, { text, look: {} });
      rebuild(i + 1);
    } else {
      const snapshot = { rows: structuredClone(rows), index: i };
      if (action === "join") above.text = [above.text, row.text].filter(Boolean).join("\n");
      rows.splice(i, 1);
      if (reel && !i) rows[0].look = row.look;
      if (reel && row.cover) rows[action === "join" ? i - 1 : 0].cover = true;
      if (reel && action === "join") {
        above.pause ||= row.pause;
        above.emphasis ||= row.emphasis;
      }
      rebuild(action === "join" ? i - 1 : Math.min(i, rows.length - 1), snapshot);
    }
  }
  function buildList() {
    fields = rows.map((item, i) => {
      const excerpt = el("span", { class: "excerpt", text: item.text });
      const meta = el("span", { class: "small" });
      const hint = el("p", { class: "fit-note" });
      const summary = el("summary", { onclick: e => {
        e.preventDefault();
        if (video && modes.dataset.value !== "edit") modes.children[1].click();
        canvas.choose(i);
      } }, label(i), excerpt, meta);
      const input = el(i < first ? "input" : "textarea", {
        class: "poem slide-text", "aria-label": label(i), maxlength: limit(i),
        oninput: () => write(i, input.value),
      });
      input.value = item.text;
      const row = el("details", {}, summary, input, hint);
      if (!single && i >= first) {
        const full = !reel && rows.length >= 20;
        const button = (text, action, disabled) => el("button", { class: "chip", text, disabled,
          onclick: () => restructure(i, action) });
        row.append(el("div", { class: "slide-actions" },
          button("Split at cursor", "split", full), button("Join with above", "join", i === first),
          button(`Add ${unit} below`, "add", full), button(`Remove ${unit}`, "remove", rows.length === first + 1)));
        if (full) row.append(el("p", { class: "muted", text: "To add a slide, join or remove one first. The limit is 20 including the title." }));
      }
      return { row, input, excerpt, meta, hint, summary };
    });
    list.replaceChildren(...fields.map(field => field.row));
    openRow(reviewPosition.index);
  }

  function reelOptions(items) {
    const emphasis = items.findIndex(row => row.emphasis);
    return { pace: pace.dataset.value, pauses: items.flatMap((row, i) => row.pause ? [i] : []),
      emphasis: emphasis < 0 ? null : emphasis, cover: Math.max(0, items.findIndex(row => row.cover)) };
  }
  function changes(items = rows) {
    const payload = {};
    if (title.value !== job.title) payload.title = title.value;
    if (caption.value.trim() !== (job.caption || "").trim()) payload.caption = caption.value;
    if (paper.dataset.value !== (job.template || "ivory")) payload.template = paper.dataset.value;
    if (carousel && note.value.trim() !== (job.note || "")) payload.note = note.value.trim();
    const texts = items.slice(first).map(row => row.text);
    const moved = texts.length !== job.slide_texts.length || items.some((row, i) => row.original !== i);
    if (JSON.stringify(texts) !== JSON.stringify(job.slide_texts)) payload.slides = texts;
    const keys = ["title", "text", "signature", "rule", "number", "x", "y", "size", "hide", "align"];
    const looks = {};
    (reel ? items.slice(0, 1) : items).forEach((row, i) => {
      const look = reel ? rows[0].look : row.look;
      if (moved || JSON.stringify(look, keys) !== JSON.stringify(job.look?.[i] || {}, keys)) looks[i] = look;
    });
    if (Object.keys(looks).length) payload.look = looks;
    if (reel) {
      const delta = Object.entries(reelOptions(items)).filter(([key, value]) =>
        (moved && key !== "pace") || JSON.stringify(value) !== JSON.stringify(savedTiming[key]));
      if (delta.length) payload.reel = Object.fromEntries(delta);
    }
    return payload;
  }

  const save = el("button", { class: "btn", text: "Save changes", onclick: submit });
  const discard = el("button", { class: "btn secondary", text: "Discard", onclick: () => {
    review.dataset.dirty = "false";
    render();
  } });
  const message = el("p", { class: "fit-note", role: "status" });
  const bar = el("div", { class: "save-bar" }, message, el("div", { class: "btns" }, discard, save));
  const warning = "A new note regroups the slides and replaces text edits and slide layouts. The title layout stays.";
  const status = el("p", { class: "fit-note", role: "status" });
  const retry = el("button", { class: "chip", text: "Retry preview", onclick: () => refreshPreview() });
  let pending = available, layout = "", failure = "", saving = false, timer, request = 0;
  // A null layout means the check is running. An empty string means it passed.
  const checking = () => pending || layout === null;
  let busyTimer, showBusy = false, resume;
  const canvas = slideCanvas(job, reviewPosition, {
    rows, onSlide: openRow, onText: write, onArrange: clearUndo,
    onStatus: text => { layout = text; sync(); },
  });

  const times = job.screen_times || [];
  const player = reel && job.slides.length && reelPlayer(
    `/api/jobs/${enc(slug)}/video?v=${enc(job.slide_rev)}`,
    slideUrl("job", slug, job.slides[0], job.slide_rev));
  const video = player?.firstElementChild;
  const modes = choice("Preview mode", [["video", "Video"], ["edit", "Edit"]], video ? "video" : "edit");
  const reelStage = el("section", { class: "reel-editor" }, video && modes, player || null);
  if (reel) reelStage.append(canvas.stage);
  function showMode() {
    const editing = modes.dataset.value === "edit";
    reelStage.dataset.mode = modes.dataset.value;
    canvas.stage.inert = !editing;
    if (video) {
      player.hidden = editing;
      if (editing) video.pause();
      else if (times[current()?.original] != null) video.currentTime = times[current()?.original];
    }
  }
  modes.addEventListener("click", showMode);
  if (reel) showMode();
  function pictureChange(delay, structure) {
    if (video && modes.dataset.value !== "edit") modes.children[1].click();
    refreshPreview(delay, structure);
  }

  let playing = 0;
  function markLines() {
    fields.forEach(({ meta, summary }, i) => {
      const row = rows[i];
      meta.textContent = [row.pause && "Longer pause", row.emphasis && "Emphasised", row.cover && "Cover"]
        .filter(Boolean).join(" · ");
      if (row.original === playing && modes.dataset.value === "video") summary.setAttribute("aria-current", "true");
      else summary.removeAttribute("aria-current");
    });
    if (!current()) return;
    pause.checked = !!current().pause;
    emphasis.checked = !!current().emphasis;
    cover.disabled = !!current().cover;
  }
  modes.addEventListener("click", markLines);
  video?.addEventListener("timeupdate", () => {
    const i = times.findIndex((start, k) => start <= video.currentTime && video.currentTime < times[k + 1]);
    const next = i < 0 ? times.length - 2 : i;
    if (next !== playing) { playing = next; markLines(); }
  });
  const pace = choice("Pace", [["slow", "Slow"], ["natural", "Natural"], ["quick", "Quick"]], savedTiming.pace);
  pace.addEventListener("click", sync);
  const pause = el("input", { type: "checkbox", class: "reel-switch", role: "switch", onchange: () => {
    clearUndo();
    current().pause = pause.checked;
    sync();
  } });
  const emphasis = el("input", { type: "checkbox", class: "reel-switch", role: "switch", onchange: () => {
    clearUndo();
    for (const row of rows) row.emphasis = row === current() && emphasis.checked;
    pictureChange();
  } });
  const cover = el("button", { class: "btn secondary", text: "Use as cover", onclick: () => {
    clearUndo();
    for (const row of rows) row.cover = row === current();
    pictureChange();
  } });
  const settings = el("fieldset", { class: "reel-settings" },
    el("span", { class: "title", text: "Pace" }), pace,
    el("label", { class: "row" }, "Longer pause", pause),
    el("label", { class: "row" }, "Emphasise this line", emphasis), cover);
  const writing = () => el("div", { class: "review-text", text: job.writing });
  const review = el("div", { class: "review" },
    el("div", { class: "review-head" }, out),
    reel && available && reelStage,
    el("div", { class: "review-source" },
      spelling.length > 0 && el("section", { class: "review-spelling" }, spelling),
      el("section", { class: "review-original" }, el("h2", { class: "title", text: "Your writing" }), writing())),
    available ? (!reel && canvas.stage) : el("p", { class: "muted", text: `The ${unit} preview will be available after the studio finishes grouping the text.` }),
    el("div", { class: "review-details" },
      el("div", { class: "row" }, el("span", { class: "title", text: "Paper" }), paper),
      status, retry, reel && available && settings, available && list, reset,
      el("section", { class: "review-caption" },
        el("div", { class: "row" }, el("h2", { class: "title", text: "Caption" }), copyButton(() => caption.value)),
        caption, el("p", { class: "muted", text: "Clear the caption to request a new one." })),
      carousel && el("details", {}, el("summary", { class: "title", text: "Ask the studio" }),
        el("label", { class: "field" }, "Note for the studio", note),
        el("p", { class: "muted", text: warning }),
        !job.has_model && el("p", { class: "muted", text: "No model is set. The studio keeps your note, but can’t use it to choose breaks." })),
      job.songs.length > 0 && el("section", { class: "review-songs" }, songsList(job.songs)),
      el("details", { class: "source-copy" }, el("summary", { class: "title", text: "Your writing" }), writing()),
      actions.length > 0 && el("div", { class: "review-actions" }, actions),
      !reel && actions.length > 0 && quoteCardLink(job)));
  review.dispose = () => {
    clearTimeout(timer);
    clearTimeout(busyTimer);
    canvas.dispose();
  };

  function sync() {
    const payload = changes();
    const dirty = !!Object.keys(payload).length;
    review.dataset.dirty = String(dirty);
    bar.hidden = !dirty;
    const conflict = payload.note !== undefined && (payload.slides || Object.keys(payload.look || {}).some(k => k !== "0"));
    reset.hidden = !available || !(job.own_text || job.splitter === "author" || payload.slides);
    reset.disabled = saving;
    let invalid = "";
    fields.forEach(({ hint, input }, i) => {
      const problem = problemAt(i);
      if (hint.textContent !== problem) hint.textContent = problem;
      hint.hidden = !problem;
      input.setAttribute("aria-invalid", String(!!problem));
      invalid ||= problem;
    });
    if (reel) markLines();
    for (const button of review.querySelectorAll(".review-actions button, .review-spelling button")) button.disabled = dirty;
    if (!checking()) {
      clearTimeout(busyTimer);
      busyTimer = null;
      showBusy = false;
      resume?.();
      resume = null;
    } else if (!busyTimer) {
      busyTimer = setTimeout(() => { showBusy = true; sync(); }, 400);
    }
    const progress = pending ? "Updating preview…" : "Checking layout…";
    let problem = failure || layout || "";
    if (checking()) problem = showBusy ? progress : "";
    if (conflict) problem = "Save slide edits and a studio note separately. Restore the note or undo slide edits first.";
    if (invalid) problem = invalid;
    if (!title.value.trim()) problem = "Enter a title.";
    save.disabled = saving || checking() || !!problem;
    discard.disabled = saving;
    retry.hidden = !failure;
    message.className = !saving && problem && problem !== progress ? "fit-note" : "muted";
    message.textContent = saving ? "Saving…" : problem || (payload.note ? warning : reel ? "Redrawing the video takes about 20 seconds." : "");
    message.hidden = !message.textContent;
    status.textContent = dirty ? "" : problem;
    status.className = checking() ? "muted" : "fit-note";
    status.hidden = !status.textContent;
  }

  function refreshPreview(delay = 0, structure = false) {
    const id = ++request;
    clearTimeout(timer);
    pending = available;
    failure = "";
    if (available) canvas.invalidate(structure);
    sync();
    if (!available) return;
    timer = setTimeout(async () => {
      try {
        // Keep empty rows locally. Compact the numbered settings for the server,
        // then put the returned pages back in their original slots.
        const valid = rows.filter((row, i) => i < first || !problemAt(i));
        const { title, template, slides, reel: options, look } = changes(valid);
        const json = { title: title?.trim() || undefined, template, slides, reel: options, look };
        if (valid.length === first) {
          delete json.slides;
          delete json.reel;
          delete json.look;
        }
        const preview = await api(`/api/jobs/${enc(slug)}/preview`, { json });
        if (id !== request || !review.isConnected) return;
        let k = 0;
        preview.pages = rows.map((row, i) => i < first || !problemAt(i) ? preview.pages[k++] : null);
        pending = false;
        layout = null;
        canvas.update(preview);
        sync();
      } catch (err) {
        if (id !== request || !review.isConnected) return;
        pending = false;
        layout = "";
        failure = err.message || "Reconnect to the studio to preview changes.";
        sync();
      }
    }, delay);
  }

  async function startOver() {
    const effect = single ? "Replace the card text" : reel
      ? "Regroup all screens and clear pauses, emphasis and cover choices"
      : "Regroup all slides and clear their layouts except the title layout";
    if (!confirm(effect + "? This saves immediately and discards unsaved changes.")) return;
    await persist(single ? { slides: [job.writing ?? job.units.join("\n")] } : { reset_breaks: true });
  }
  async function submit() {
    canvas.finish();
    if (checking()) await new Promise(resolve => { resume = resolve; });
    if (!review.isConnected || save.disabled || bar.hidden) return;
    const payload = changes();
    if (payload.note && !confirm(warning + " Save changes?")) return;
    await persist(payload);
  }
  async function persist(payload) {
    saving = review.inert = true;
    sync();
    try {
      await api(`/api/jobs/${enc(slug)}/changes`, { json: payload });
      if (!review.isConnected) return;
      review.dataset.dirty = "false";
      toast("Changes saved");
      delete lastData[`job/${slug}`];
      render(true);
    } catch (err) {
      saving = review.inert = false;
      sync();
      toast(err.message || "Reconnect before saving.");
    }
  }
  title.oninput = () => carousel && available ? write(0, title.value) : pictureChange(200);
  note.oninput = sync;
  caption.oninput = sync;
  paper.addEventListener("click", e => { if (e.target.matches("button")) pictureChange(); });
  if (available) buildList();
  refreshPreview();
  return [review, bar];
}

async function itemScreen(id) {
  const item = await api(`/api/vault/${enc(id)}`);
  const label = item.number ? `ink-${String(item.number).padStart(3, "0")}` : "ink-card";
  return [el("section", { class: "vault-page" },
    ...header(item.title, "#/library", statusLine(item.posted ? "Posted" : "Ready to post", item.account)),
    el("div", { class: "vault-body" },
      el("div", { class: "vault-media" },
        item.video === "reel.mp4"
          ? reelPlayer(`/api/vault/${enc(item.id)}/video`, slideUrl("vault", item.id, item.slide_files[0], item.approved_at))
          : slideStrip("vault", item.id, item.slide_files, item.approved_at),
        item.video === "reel.mp4" ? saveReel(item.id, item.voice, item.content_type === CLIP) : el("div", { class: "btns" },
          el("button", { class: "btn", type: "button", text: isCard(item) ? "Save card" : "Save all slides", onclick: () => saveAll("vault", item.id, item.slide_files, label, item.approved_at) }))),
      el("div", { class: "vault-actions" },
        el("h2", { class: "label", text: "Caption" }),
        el("pre", { class: "caption", text: item.caption }),
        copyButton(item.caption),
        useWords(item.text),
        songsList(item.songs),
        ...await postControls(item),
        el("button", {
          class: "btn secondary", type: "button", text: item.posted ? "Mark as not posted" : "Mark as posted",
          onclick: async () => {
            await api(`/api/vault/${enc(item.id)}/posted`, { json: { posted: !item.posted } });
            render(true);
          },
        }),
      )))];
}

// Keep writes ordered even if the author leaves Settings and comes back.
let savingLook = Promise.resolve();

async function videoDefaults() {
  await savingLook;
  const panel = el("section", { class: "video-defaults" },
    el("h2", { class: "label", text: "Usual look for videos" }),
    el("div", { class: "small", text: "Every new video starts here. You can still change each one." }));
  const status = el("div", { class: "small", role: "status" });
  let look, menu;
  try {
    [look, menu] = await Promise.all([api("/api/usual"), api("/api/clip-styles")]);
  } catch (error) {
    panel.append(el("div", { role: "alert", text: error.message }),
      el("button", { class: "btn secondary", text: "Try again", onclick: () => render() }));
    return panel;
  }
  const style = el("select", { id: "usual-style" },
    el("option", { value: "", text: "Let the studio choose" }),
    menu.styles.map(item => el("option", { value: item.id, text: item.name })));
  const captions = el("input", { type: "checkbox", id: "usual-captions" });
  const place = el("select", { id: "usual-place" },
    el("option", { value: "low", text: "Low" }), el("option", { value: "high", text: "High" }));
  const fill = el("input", { type: "checkbox", id: "usual-fill" });
  const minute = el("input", { type: "checkbox", id: "usual-minute" });
  function row(label, control, key) {
    const toggle = control.type === "checkbox";
    const field = toggle ? "checked" : "value";
    control[field] = look[key] ?? "";
    const error = el("div", { class: "warn", role: "alert", id: control.id + "-error" });
    control.setAttribute("aria-describedby", error.id);
    let revision = 0;
    control.onchange = () => {
      const current = ++revision;
      const value = control[field] === "" ? null : control[field];
      place.disabled = !captions.checked;
      status.textContent = error.textContent = "";
      savingLook = savingLook.then(async () => {
        try {
          await api("/api/usual", { json: { [key]: value } });
          look[key] = value;
          status.textContent = "Saved";
        } catch (err) {
          if (current === revision) control[field] = look[key] ?? "";
          place.disabled = !captions.checked;
          status.textContent = "";
          error.textContent = err.message;
        }
      });
    };
    return [el("label", { for: control.id }, el("span", { text: label }), control), error];
  }
  panel.append(...row("Style", style, "style"), ...row("Captions", captions, "captions"),
    ...row("Caption position", place, "place"), ...row("Follow the speaker in wide videos", fill, "fill"),
    ...row("Only find clips over a minute", minute, "minute"), status);
  place.disabled = !captions.checked;
  return panel;
}

function editorPreference() {
  const panel = el("section", { class: "preference" },
    el("h2", { class: "label", text: "AI Editor" }));
  const status = el("p", { class: "muted", role: "status", text: "Checking available editors…" });
  panel.append(status);
  api("/api/editors").then(({ editors, longest }) => {
    if (!editors.length) {
      status.textContent = "No AI editor detected on the host. Manual editing is available.";
      return;
    }
    const choice = el("select", { class: "text", onchange() {
      if (choice.value) localStorage.setItem("ink-preferred-editor", choice.value);
      else localStorage.removeItem("ink-preferred-editor");
      status.textContent = "Preference saved on this device.";
    } }, el("option", { value: "", text: "Last used" }),
    editors.map(one => el("option", { value: one.id, text: one.name })));
    const preferred = localStorage.getItem("ink-preferred-editor");
    const unavailable = preferred && !editors.some(one => one.id === preferred);
    if (unavailable) choice.append(el("option", { value: preferred, text: preferred + " (unavailable)", disabled: true }));
    choice.value = preferred || "";
    panel.insertBefore(el("label", { class: "field" }, "Default for new video edits", choice), status);
    status.textContent = unavailable ? "Choose an available editor before requesting an edit." : "Saved on this device.";
    panel.append(el("p", { class: "muted", text: "For clips up to " + longest / 60 +
      " minutes. Existing edits keep their editor when available. Only an explicit request shares speech text and stills." }));
  }).catch(() => { status.textContent = "Couldn’t check editors. Reopen Settings to retry."; });
  return panel;
}

async function settingsScreen() {
  const [profile, look, posting] = await Promise.all([api("/api/profile"), videoDefaults(), bufferSettings()]);
  return [el("section", { class: "preferences" },
    el("div", { class: "v-head" }, el("h1", {}, "Settings"),
      el("a", { href: "#/videos" }, "Videos"), el("a", { href: "#/post" }, "Publish")),
    el("div", { class: "preferences-grid" },
      el("div", { class: "preference-stack" },
        el("section", { class: "preference" }, ...posting),
        editorPreference(), look),
      el("div", { class: "preference-stack" },
        el("section", { class: "preference" },
          el("h2", { class: "label", text: "Accounts" }),
          el("p", { class: "muted", text: "Handles stay on your laptop and never appear in exports." }),
          profile.accounts.length
            ? el("div", { class: "types" }, profile.accounts.map((a) => el("a", { class: "type", href: `#/account/${enc(a.id)}` },
                el("span", { class: "t" },
                  el("span", { class: "title", text: a.name }),
                  el("span", { class: "small", text: platformName(a.platform) + (a.handle ? ` · @${a.handle}` : "") }),
                  a.id === profile.default ? el("span", { class: "good", text: "New posts go here" }) : null),
                el("span", { "aria-hidden": "true", text: "›" }))))
            : el("p", { class: "muted", text: "No accounts yet. Add one to say where a post is meant to go." }),
          el("a", { class: "btn" + (profile.accounts.length ? " secondary" : ""), href: "#/account", text: "Link account" })),
        el("section", { class: "preference" }, ...notifyControls()),
        el("section", { class: "preference" }, ...appearanceControls()))))];
}

async function accountScreen(id) {
  const profile = id ? await api("/api/profile") : null;
  const account = id ? profile.accounts.find((a) => a.id === id) : { name: "", platform: "instagram", handle: "" };
  if (!account) throw new Error("That account is no longer in the studio.");
  const url = "/api/profile/accounts" + (id ? `/${enc(id)}` : "");
  const done = (text) => { toast(text); location.hash = "#/settings"; };

  const platform = choice("Platform", PLATFORMS, account.platform);
  const name = el("input", { class: "text", id: "name", maxlength: "40", autocomplete: "off", placeholder: "For example: Poetry page", value: account.name });
  const handle = el("input", { class: "text", id: "handle", maxlength: "61", autocomplete: "off", autocapitalize: "none", autocorrect: "off", spellcheck: "false",
    placeholder: "Optional, stays on your laptop", value: account.handle });
  const save = el("button", { class: "btn", type: "submit", text: "Save" });
  const form = el("form", {
    class: "types",
    onsubmit: (e) => {
      e.preventDefault();
      if (!name.value.trim()) { toast("Give the account a name first"); return; }
      act(save, async () => {
        await api(url, { json: { name: name.value.trim(), platform: platform.dataset.value, handle: handle.value.trim() } });
        done("Saved");
      });
    },
  },
    el("div", { class: "field" }, "Platform", platform),
    el("label", { class: "field", for: "name", text: "Name in the studio" }, name),
    el("label", { class: "field", for: "handle", text: "Handle" }, handle),
    el("p", { class: "muted", text: "This is a label only. Posting goes through the accounts you connect in Buffer." }),
    save);
  const out = [...header(id ? "Edit account" : "Link account", "#/settings"), form];
  const page = () => [el("section", { class: "account-page" }, out)];
  if (!id) return page();

  if (id !== profile.default) {
    out.push(el("button", {
      class: "btn secondary", type: "button", text: "Send new posts here",
      onclick: (e) => act(e.target, async () => {
        await api("/api/profile/default", { json: { id } });
        done("New posts go here now");
      }),
    }));
  }
  let armed = false;
  out.push(el("button", {
    class: "btn secondary danger", type: "button", text: "Remove",
    onclick: (e) => {
      const btn = e.target;
      if (!armed) {
        armed = true;
        btn.textContent = "Tap again to remove";
        setTimeout(() => { armed = false; btn.textContent = "Remove"; }, 4000);
        return;
      }
      act(btn, async () => { await api(url, { method: "DELETE" }); done("Removed"); });
    },
  }));
  return page();
}

function recoveryScreen(nodes) {
  return [el("section", { class: "recovery", role: "status" }, nodes)];
}

function pairScreen() {
  return [
    ...header("Pair this phone", null, "This phone has not been paired with the laptop yet."),
    el("div", { class: "card" },
      el("span", { text: "1. On the laptop, run  ink serve" }),
      el("span", { text: "2. Scan the QR code it shows with this phone’s camera." }),
      el("span", { text: "3. Then add this page to your Home Screen from the Share menu." })),
    el("p", { class: "muted", text: "A code works once, for 10 minutes. Press Enter in the ink serve window for a new one." }),
  ];
}

function outdatedScreen() {
  return [
    ...header("Restart the studio", null, "The laptop is still running an older ink serve than this page."),
    el("div", { class: "card" },
      el("span", { text: "1. In the ink serve window on the laptop, press Ctrl+C." }),
      el("span", { text: "2. Run  ink serve  again, then tap Try again here." })),
    el("button", { class: "btn", type: "button", text: "Try again", onclick: () => checkServer().then(() => render()) }),
  ];
}

// A page left open over an update asks the laptop for things the old way, so it loads again once nothing would be lost.
let catching;
function catchUp(api) {
  clearTimeout(catching);
  if (sessionStorage.getItem("caughtUp") === String(api)) return;  // it did, and is still old: do not go round in circles
  const typing = document.activeElement?.matches("input,textarea,select") || [...document.querySelectorAll("textarea")].some(t => t.value);
  if (typing || document.querySelector("dialog[open]") || editingDraft() || view.querySelector(".workspace")?.working?.())
    catching = setTimeout(() => catchUp(api), 3000);
  else { sessionStorage.setItem("caughtUp", api); location.reload(); }
}

async function checkServer() {
  try {
    const res = await fetch("/api/health", { credentials: "same-origin", cache: "no-store" });
    const body = await res.json();
    serverOutdated = (body.api || 1) < API_VERSION;
    if (body.api > API_VERSION) catchUp(body.api);
  } catch { /* offline is reported by the screens themselves */ }
}

// ---------- router ----------

function editingDraft() { return dirtyReview() || view.querySelector(".draft-end dialog[open]"); }
function dirtyReview() { return view.querySelector('.review[data-dirty="true"]'); }

window.addEventListener("beforeunload", e => {
  if (dirtyReview()) { e.preventDefault(); e.returnValue = true; }
});

async function render(keepScroll) {
  // An event during the first load must not cancel it and then find nothing new to draw: that left the page empty.
  keepScroll = keepScroll && drawn === (location.hash || "#/home").slice(2);
  const workspace = view.querySelector(".workspace, .project-picker");
  if (workspace && keepScroll) return workspace.refreshProjects();
  if (workspace && !workspace.canLeave()) {
    history.replaceState(null, "", "#/" + drawn);
    return;
  }
  if (keepScroll && editingDraft()) return;
  if (location.hash.startsWith("#/edit/")) history.replaceState(null, "", location.hash.replace("#/edit/", "#/job/"));
  const draft = dirtyReview();
  if (draft) {
    if (location.hash === "#/" + route) return;
    if (!confirm("Discard unsaved changes and leave this post?")) {
      history.replaceState(null, "", "#/" + route);
      return;
    }
    draft.dataset.dirty = "false";
    draft.inert = true;
  }
  clearTimeout(refreshTimer);
  const list = view.querySelector(".shelf, .clip-list, .making-list");
  if (keepScroll && list && !serverOutdated && location.hash === "#/" + route) return list.refresh();
  if (!keepScroll || serverOutdated) view.querySelector(".clip-screen, .shelf")?.dispose();
  route = (location.hash || "#/home").slice(2);
  const [name, arg] = route.split("/");
  if (serverOutdated) {  // drawn without taking a turn, so it never cancels a render already on its way
    view.classList.remove("wide");
    view.replaceChildren(...recoveryScreen(outdatedScreen()));
    return;
  }
  const mine = ++renderToken;
  const activeTab = ["settings", "profile", "account"].includes(name) ? "settings"
    : ["workspace", "home", ""].includes(name) ? "workspace" : "library";
  document.querySelectorAll(".top a[data-tab]").forEach((a) => {
    const tab = a.dataset.tab;
    const on = tab === activeTab;
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  let nodes, failed = false;
  try {
    const id = arg ? decodeURIComponent(arg) : "";
    if (name === "library" || name === "projects" || (name === "vault" && !id)) nodes = await libraryScreen(keepScroll);
    else if (name === "activity") nodes = await activityScreen(keepScroll);
    else if (name === "studio") nodes = studioLauncher();
    else if (name === "workspace" || !name || name === "home") nodes = [await openWorkspace(id)];
    else if (name === "post") nodes = await postScreen(id);
    else if (name === "upload") nodes = uploadScreen();
    else if (name === "words") nodes = wordsScreen();
    else if (name === "making") nodes = await makingScreen(route.split("/").slice(1).map(decodeURIComponent));
    else if (name === "live") nodes = liveScreen();
    else if (name === "compose") nodes = compositionScreen(false);
    else if (name === "videos" || name === "video" || (name === "reel" && id === "edit")) nodes = videoScreen(name === "videos" ? id : "");
    else if (name === "reel") nodes = id === "text" ? compositionScreen(false, true) : reelEntry(id);
    else if (name === "card") nodes = compositionScreen(true);
    else if (name === "settings" || name === "profile") nodes = await settingsScreen();
    else if (name === "account") nodes = await accountScreen(id);
    else if (name === "job" && id) nodes = await jobScreen(id, keepScroll, route.split("/")[2]);
    else if (name === "vault" && id) nodes = await itemScreen(id);
    else nodes = await startScreen(keepScroll);
  } catch (err) {
    if (err instanceof Unchanged) return;
    failed = true;
    if (err instanceof NotPaired) nodes = pairScreen();
    else if (serverOutdated) nodes = outdatedScreen();
    else {
      nodes = [...header(err instanceof Offline ? "Can’t reach the laptop" : "Something went wrong", null, err.message),
        el("button", { class: "btn", type: "button", text: "Try again", onclick: () => render() })];
    }
  }
  if (mine !== renderToken || (keepScroll && editingDraft())) {
    nodes.forEach(node => node?.dispose?.());
    return;
  }
  view.querySelector(".review, .clip-screen, .shelf, .workspace, .project-picker")?.dispose();
  const y = window.scrollY;
  const focused = keepScroll && view.querySelector(".opening, .overview, .library") && view.querySelector(":focus");
  if (failed) nodes = recoveryScreen(nodes);
  const library = nodes[0]?.matches?.(".library");
  view.classList.toggle("wide", nodes.some(node => node?.matches?.(".prompt, .review, .clip-list, .job-status, .publish, .preferences, .account-page, .library, .vault-page, .batch-heading, .opening, .overview, .create-gallery, .clip-upload, .live-panel, .shelf")));
  view.replaceChildren(...nodes.flat().filter(Boolean));
  preparePhoneView(view);
  drawn = failed ? "" : route;
  if (keepScroll) {
    if (focused) {
      const target = Array.from(view.querySelectorAll("a, button")).find(node =>
        focused.href ? node.href === focused.href :
        focused.dataset.label ? node.dataset.label === focused.dataset.label :
        focused.dataset.group && node.dataset.group === focused.dataset.group);
      if (focused.matches(".project-search")) {
        const input = view.querySelector(".project-search");
        input?.focus({ preventScroll: true });
        input?.setSelectionRange(focused.selectionStart, focused.selectionEnd);
      } else (target || view.querySelector(".library .on"))?.focus({ preventScroll: true });
    }
    window.scrollTo(0, y);
  }
  else { window.scrollTo(0, library ? history.state?.libraryY || 0 : 0); view.focus({ preventScroll: true }); }
}
history.scrollRestoration = "manual";
view.addEventListener("click", event => {
  if (event.target.closest(".library a")) history.replaceState({ libraryY: window.scrollY }, "");
});
window.addEventListener("hashchange", () => render());
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  connectEvents();
  // Forms are left alone, so switching apps to copy a handle or a line never loses what was typed.
  if (!/^(compose|card|reel|account|words|video|upload|live)/.test(route)) render(true);
});

applyTheme();
connectEvents();
checkServer().then(() => render());
startNotifications().then(() => { if (/^(profile|settings|job)/.test(route)) { delete lastData[route]; render(true); } });
