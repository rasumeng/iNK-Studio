// iNK Studio phone app. Plain JS, no build step. Every piece of data is set with textContent.
"use strict";

const STAGES = ["analysis", "storyboard", "slides", "caption", "songs"];
const TYPES = [
  { id: "carousel.text", name: "Text carousel", note: "A poem or text, split into slides", live: true },
  { id: "single", name: "Single image", note: "One designed post" },
  { id: "dump", name: "Photo dump", note: "Your photos, ordered and cropped" },
  { id: "carousel.mixed", name: "Mixed carousel", note: "Text slides and photos together" },
  { id: "reel.edited", name: "Edited reel", note: "Your clips, cut and captioned" },
  { id: "reel.generated", name: "Generated reel", note: "Made from a prompt" },
];

const view = document.getElementById("view");
let route = "";
let vaultFilter = "all";
let renderToken = 0;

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
const API_VERSION = 3;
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
    throw new Error(typeof detail === "string" ? detail : `Something went wrong (${res.status})`);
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
  const i = STAGES.indexOf(p.stage);
  return i < 0 ? 8 : Math.round(((i + 0.5) / STAGES.length) * 100);
}

const STATE_TEXT = {
  queued: "Waiting its turn",
  running: "Working on it",
  error: "Failed",
  "needs run": "Needs a rerun",
  "needs you": "Needs you",
  ready: "Ready to approve",
  approved: "Approved, in the vault",
};

// ---------- theme ----------

const SUN = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const MOON = '<svg viewBox="0 0 24 24"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>';

function systemDark() { return window.matchMedia("(prefers-color-scheme: dark)").matches; }

function applyTheme() {
  const saved = localStorage.getItem("ink-theme");
  const dark = saved ? saved === "dark" : systemDark();
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const btn = document.getElementById("theme");
  btn.innerHTML = dark ? SUN : MOON; // fixed icons, no data
  btn.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
}

document.getElementById("theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark";
  localStorage.setItem("ink-theme", dark ? "light" : "dark");
  applyTheme();
});
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);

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
    if (/^(home|job)/.test(route)) {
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

function jobCard(job) {
  const busy = job.state === "queued" || job.state === "running";
  const hl = job.state === "needs you" || job.state === "ready";
  const status = busy ? (job.progress.label || STATE_TEXT[job.state]) : STATE_TEXT[job.state] || job.state;
  return el("a", { class: "card" + (hl ? " hl" : ""), href: `#/job/${enc(job.slug)}` },
    el("div", { class: "row" },
      el("span", { class: "title", text: job.title }),
      el("span", { class: job.state === "needs you" || job.state === "error" ? "warn" : "small", text: status })),
    busy ? el("div", { class: "bar" }, el("div", { style: `width:${percent(job)}%` })) : null,
    job.state === "needs you"
      ? el("span", { class: "small", text: `${job.unsure.length} word${job.unsure.length === 1 ? "" : "s"} to check` })
      : null);
}

class Unchanged extends Error {}
const lastData = {};
// A live update only redraws when the data really changed, so images are never torn down mid-load.
function changed(key, data, refresh) {
  const text = JSON.stringify(data);
  if (refresh && lastData[key] === text) throw new Unchanged();
  lastData[key] = text;
}

async function homeScreen(refresh) {
  const [jobs, items] = await Promise.all([api("/api/jobs"), api("/api/vault")]);
  changed("home", [jobs, items], refresh);
  const open = jobs.filter((j) => j.state !== "approved").reverse();
  const out = [
    ...header("Studio", null, "Send something from here. The laptop does the work."),
    el("a", { class: "btn", href: "#/new", text: "New post" }),
    el("h2", { class: "label", text: "In the studio" }),
  ];
  if (open.length) out.push(...open.map(jobCard));
  else out.push(el("p", { class: "empty", text: "Nothing in progress." }));
  out.push(el("h2", { class: "label", text: "Recently in the vault" }));
  if (items.length) out.push(el("div", { class: "grid" }, items.slice(0, 4).map(tile)));
  else out.push(el("p", { class: "empty", text: "Approved posts land here." }));
  return out;
}

function newScreen() {
  return [
    ...header("New", "#/home", "What are you making?"),
    el("div", { class: "types" }, TYPES.map((t) => t.live
      ? el("a", { class: "type", href: "#/compose" },
          el("span", { class: "t" }, el("span", { class: "title", text: t.name }), el("span", { class: "small", text: t.note })),
          el("span", { "aria-hidden": "true", text: "›" }))
      : el("div", { class: "type off", "aria-disabled": "true" },
          el("span", { class: "t" }, el("span", { class: "title", text: t.name }), el("span", { class: "small", text: t.note })),
          el("span", { class: "soon", text: "Later" })))),
  ];
}

function composeScreen() {
  const title = el("input", { class: "text", id: "title", maxlength: "60", autocomplete: "off", placeholder: "Taken from the first line if empty" });
  const text = el("textarea", { class: "poem", id: "poem", maxlength: "20000", placeholder: "Type or paste the poem. Line breaks are kept." });
  const draft = sessionStorage.getItem("ink-draft");
  if (draft) text.value = draft;
  text.addEventListener("input", () => sessionStorage.setItem("ink-draft", text.value));
  const go = el("button", { class: "btn", type: "submit", text: "Make slides" });
  const form = el("form", {
    class: "types",
    onsubmit: async (e) => {
      e.preventDefault();
      if (!text.value.trim()) { toast("Write the poem first"); return; }
      go.disabled = true;
      try {
        const job = await api("/api/jobs", { json: { text: text.value, title: title.value } });
        sessionStorage.removeItem("ink-draft");
        location.hash = `#/job/${enc(job.slug)}`;
      } catch (err) {
        if (err instanceof NotPaired) throw err;
        toast(err.message);
        go.disabled = false;
      }
    },
  },
    el("label", { class: "field", for: "title", text: "Title" }, title),
    el("label", { class: "field", for: "poem", text: "Poem" }, text),
    el("p", { class: "muted", text: "Only spelling is ever changed, and you see every change before it is used." }),
    go);
  return [...header("Text carousel", "#/new"), form];
}

function songsList(songs) {
  if (!songs.length) return null;
  return [
    el("h2", { class: "label", text: "Songs to pick from" }),
    el("div", { class: "card" }, songs.map((s) => el("span", { text: s }))),
  ];
}

function copyButton(text) {
  return el("button", {
    class: "btn secondary", type: "button", text: "Copy caption",
    onclick: async () => {
      try { await navigator.clipboard.writeText(text); toast("Caption copied"); }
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
  toast("Press and hold each slide, then Save to Photos");
}

function slideStrip(kind, id, names, rev) {
  return el("div", { class: "slides" },
    names.map((n, i) => el("img", { src: slideUrl(kind, id, n, rev), alt: `Slide ${i + 1} of ${names.length}`, decoding: "async" })));
}

async function jobScreen(slug, refresh) {
  const job = await api(`/api/jobs/${enc(slug)}`);
  changed(`job/${slug}`, job, refresh);
  const out = header(job.title, "#/home", STATE_TEXT[job.state] || job.state);

  if (job.state === "queued" || job.state === "running") {
    out.push(el("div", { class: "card" },
      el("span", { class: "title", text: job.progress.label || "Queued" }),
      el("div", { class: "bar" }, el("div", { style: `width:${percent(job)}%` })),
      el("span", { class: "small", text: "You can leave this screen. It keeps going on the laptop." })));
    return out;
  }

  if (job.state === "error") {
    out.push(el("div", { class: "card hl" },
      el("span", { class: "warn", text: "It stopped with an error" }),
      el("span", { class: "small", text: job.progress.error || "No details" })));
  }
  if (job.state === "error" || job.state === "needs run") {
    out.push(el("button", {
      class: "btn", type: "button", text: "Run again",
      onclick: async () => { await api(`/api/jobs/${enc(slug)}/run`, { method: "POST" }); render(true); },
    }));
    return out;
  }

  if (job.fixed.length) {
    out.push(el("h2", { class: "label", text: "Spelling fixed" }),
      el("div", { class: "card" }, job.fixed.map((f) =>
        el("span", { class: "fix" }, el("s", { text: f.from }), " → ", el("span", { text: f.to })))));
  }

  if (job.unsure.length) {
    out.push(el("h2", { class: "label", text: "Check these words" }));
    for (const u of job.unsure) {
      const send = async (replacement) => {
        try {
          await api(`/api/jobs/${enc(slug)}/fixes`, { json: { fixes: { [u.word]: replacement } } });
          render(true);
        } catch (err) { if (err instanceof NotPaired) throw err; toast(err.message); }
      };
      out.push(el("div", { class: "card hl" },
        el("span", { class: "fix", text: u.word }),
        el("span", { class: "small", text: u.suggestion ? `Did you mean “${u.suggestion}”?` : "Not in the dictionary." }),
        el("div", { class: "btns" },
          u.suggestion ? el("button", { class: "btn", type: "button", text: `Use “${u.suggestion}”`, onclick: () => send(u.suggestion) }) : null,
          el("button", { class: "btn secondary", type: "button", text: "Keep as written", onclick: () => send(u.word) }))));
    }
  }

  if (job.slides.length) {
    out.push(el("h2", { class: "label", text: `${job.slides.length} slides` }), slideStrip("job", slug, job.slides, job.slide_rev));
  }
  if (job.caption) out.push(el("h2", { class: "label", text: "Caption" }), el("pre", { class: "caption", text: job.caption }));
  out.push(songsList(job.songs));

  if (job.state === "ready") {
    out.push(el("button", {
      class: "btn", type: "button", text: "Approve and save to vault",
      onclick: async (e) => {
        e.target.disabled = true;
        try {
          const item = await api(`/api/jobs/${enc(slug)}/approve`, { method: "POST" });
          toast("Saved to the vault");
          location.hash = `#/vault/${enc(item.id)}`;
        } catch (err) { if (err instanceof NotPaired) throw err; toast(err.message); e.target.disabled = false; }
      },
    }));
    out.push(el("a", { class: "btn secondary", href: `#/edit/${enc(slug)}`, text: "Request changes" }));
  } else if (job.state === "needs you") {
    out.push(el("p", { class: "muted", text: "Answer the words above. The slides are redrawn after each answer." }));
  } else if (job.state === "approved") {
    out.push(el("a", { class: "btn secondary", href: "#/vault", text: "Open the vault" }),
      el("a", { class: "btn secondary", href: `#/edit/${enc(slug)}`, text: "Request changes" }));
  }
  return out;
}

async function editScreen(slug) {
  const job = await api(`/api/jobs/${enc(slug)}`);
  if (!job.units) { serverOutdated = true; return outdatedScreen(); }
  if (!job.units.length) return [...header("Request changes", `#/job/${enc(slug)}`, "This post has not finished running yet.")];
  const starts = new Set(job.starts);
  const original = [...starts].sort((a, b) => a - b).join(",");

  const title = el("input", { class: "text", id: "title", maxlength: "80", value: job.title });
  const caption = el("textarea", { class: "poem small-text", id: "caption", maxlength: "2200" });
  caption.value = job.caption;
  const note = el("textarea", { class: "poem small-text", id: "note", maxlength: "500",
    placeholder: "For example: give the last line its own slide" });
  note.value = job.note;

  const board = el("div", { class: "board" });
  const texts = job.slide_texts || [];
  const edited = new Set(job.edited_slides || []);
  const typed = {};    // slide index -> text typed here, "" means back to the poem's text
  const open = new Set();  // slides whose edit box is open
  const breaksMoved = () => [...starts].sort((a, b) => a - b).join(",") !== original;
  const retyping = () => Object.keys(typed).length > 0 || open.size > 0;

  function shownText(k) {
    if (k in typed) return typed[k] === "" ? null : typed[k];
    return edited.has(k) ? texts[k] : null;
  }

  function textLines(text) {
    return text.split("\n").map((line) => line.trim() ? el("div", { class: "line", text: line }) : el("div", { class: "line-gap" }));
  }

  function drawBoard() {
    const canBreak = !retyping();
    const canType = !breaksMoved();
    const sorted = [...starts].sort((a, b) => a - b);
    const rows = [el("div", { class: "slide-label" }, el("span", { text: "Slide 1 · the title" }))];
    sorted.forEach((first, k) => {
      const end = k + 1 < sorted.length ? sorted[k + 1] : job.units.length;
      const custom = shownText(k);
      rows.push(el("div", { class: "slide-label" },
        el("span", { text: `Slide ${k + 2}` + (custom !== null ? " · your text" : "") }),
        el("span", { class: "chip-row" },
          canType && !open.has(k) ? el("button", { class: "chip", type: "button", text: "Edit text",
            onclick: () => { open.add(k); drawBoard(); } }) : null,
          canBreak && k > 0 ? el("button", { class: "chip", type: "button", text: "Join above",
            onclick: () => { starts.delete(first); drawBoard(); } }) : null)));
      if (open.has(k)) {
        const box = el("textarea", { class: "poem slide-text", "aria-label": `Text of slide ${k + 2}` });
        box.value = custom !== null ? custom : job.units.slice(first, end).join("\n");
        box.rows = Math.max(4, box.value.split("\n").length + 1);
        rows.push(box, el("div", { class: "btns" },
          el("button", { class: "btn", type: "button", text: "Done", onclick: () => {
            const original = edited.has(k) ? texts[k] : job.units.slice(first, end).join("\n");
            if (box.value.trim() && box.value !== original) typed[k] = box.value;
            else if (!box.value.trim() && edited.has(k)) typed[k] = "";
            open.delete(k); drawBoard();
          } }),
          custom !== null ? el("button", { class: "btn secondary", type: "button", text: "Use the poem’s text",
            onclick: () => { if (edited.has(k)) typed[k] = ""; else delete typed[k]; open.delete(k); drawBoard(); } }) : null));
        return;
      }
      if (custom !== null) { rows.push(...textLines(custom)); return; }
      for (let i = first; i < end; i++) {
        if (i > first && canBreak) {
          rows.push(el("button", { class: "brk", type: "button", "aria-label": `Start a new slide at line ${i + 1}`,
            text: "+ new slide here", onclick: () => { starts.add(i); drawBoard(); } }));
        }
        rows.push(el("div", { class: "line", text: job.units[i] }));
      }
    });
    let hint = "Tap between lines to start a new slide, or Edit text to retype a slide your way (line breaks are kept).";
    if (!canBreak) hint = "Finish or send your retyped slides before moving breaks.";
    else if (!canType) hint = "You moved the breaks. Send that first, then you can retype slides.";
    else if (edited.size) hint += " Moving a break undoes the slides you retyped.";
    boardHint.textContent = hint;
    board.replaceChildren(...rows);
  }
  const boardHint = el("p", { class: "muted" });
  drawBoard();

  const send = el("button", { class: "btn", type: "submit", text: "Send changes to the studio" });
  const form = el("form", {
    class: "types",
    onsubmit: async (e) => {
      e.preventDefault();
      const payload = {};
      if (title.value.trim() !== job.title) payload.title = title.value;
      const now = [...starts].sort((a, b) => a - b);
      if (now.join(",") !== original) payload.breaks = now;
      if (open.size) { toast("Tap Done on the slide you are editing first"); return; }
      if (Object.keys(typed).length) payload.slide_text = typed;
      if (caption.value.trim() !== job.caption.trim()) payload.caption = caption.value;
      if (note.value.trim() !== job.note) payload.note = note.value;
      if (!Object.keys(payload).length) { toast("Nothing has changed yet"); return; }
      send.disabled = true;
      try {
        await api(`/api/jobs/${enc(slug)}/changes`, { json: payload });
        toast("Sent. The studio is redoing the slides");
        location.hash = `#/job/${enc(slug)}`;
      } catch (err) {
        if (err instanceof NotPaired) throw err;
        toast(err.message);
        send.disabled = false;
      }
    },
  },
    el("label", { class: "field", for: "title", text: "Title" }, title),
    el("h2", { class: "label", text: "Where slides break" }),
    boardHint,
    board,
    job.splitter === "author" ? el("button", {
      class: "btn secondary", type: "button", text: "Go back to automatic breaks",
      onclick: async () => {
        await api(`/api/jobs/${enc(slug)}/changes`, { json: { reset_breaks: true } });
        location.hash = `#/job/${enc(slug)}`;
      },
    }) : null,
    el("label", { class: "field", for: "caption", text: "Caption" }, caption),
    el("p", { class: "muted", text: "Edit it freely. Empty it to have the studio write one again." }),
    el("label", { class: "field", for: "note", text: "Note for the studio" }, note),
    el("p", { class: "muted", text: job.has_model
      ? "The AI reads this when it chooses where slides break. Moving breaks yourself above always wins."
      : "No AI model is set on the laptop, so a note is kept but cannot move breaks. Move them yourself above." }),
    el("p", { class: "muted", text: "The studio never changes your words. Only text you retype yourself is used as you type it." }),
    send);
  return [...header("Request changes", `#/job/${enc(slug)}`, job.title), form];
}

function tile(item) {
  const first = item.cover;
  return el("a", { class: "tile", href: `#/vault/${enc(item.id)}` },
    first ? el("img", { src: slideUrl("vault", item.id, first, item.approved_at), alt: "", loading: "lazy", decoding: "async" }) : el("div", { class: "ph" }),
    el("span", { class: "title", text: item.title }),
    el("span", { class: item.posted ? "good" : "small", text: item.posted ? "Posted" : `${item.slides} slides` }));
}

async function vaultScreen() {
  const items = await api("/api/vault");
  const shown = items.filter((i) => vaultFilter === "all" || (vaultFilter === "posted") === !!i.posted);
  const chip = (id, label) => el("button", {
    class: "chip" + (vaultFilter === id ? " on" : ""), type: "button", text: label, "aria-pressed": String(vaultFilter === id),
    onclick: () => { vaultFilter = id; render(); },
  });
  return [
    ...header("Vault", null, "Everything you approved, kept on the laptop."),
    el("div", { class: "chips" }, chip("all", "All"), chip("waiting", "Not posted"), chip("posted", "Posted")),
    shown.length ? el("div", { class: "grid" }, shown.map(tile)) : el("p", { class: "empty", text: "Nothing here yet." }),
  ];
}

async function itemScreen(id) {
  const item = await api(`/api/vault/${enc(id)}`);
  const label = `ink-${String(item.number ?? "").padStart(3, "0")}`;
  return [
    ...header(item.title, "#/vault", item.posted ? "Posted" : "Ready to post"),
    slideStrip("vault", item.id, item.slide_files, item.approved_at),
    el("div", { class: "btns" },
      el("button", { class: "btn", type: "button", text: "Save all slides", onclick: () => saveAll("vault", item.id, item.slide_files, label, item.approved_at) })),
    el("h2", { class: "label", text: "Caption" }),
    el("pre", { class: "caption", text: item.caption }),
    copyButton(item.caption),
    songsList(item.songs),
    el("button", {
      class: "btn secondary", type: "button", text: item.posted ? "Mark as not posted" : "Mark as posted",
      onclick: async () => {
        await api(`/api/vault/${enc(item.id)}/posted`, { json: { posted: !item.posted } });
        render(true);
      },
    }),
  ];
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

async function checkServer() {
  try {
    const res = await fetch("/api/health", { credentials: "same-origin", cache: "no-store" });
    const body = await res.json();
    serverOutdated = (body.api || 1) < API_VERSION;
  } catch { /* offline is reported by the screens themselves */ }
}

// ---------- router ----------

async function render(keepScroll) {
  route = (location.hash || "#/home").slice(2);
  const [name, arg] = route.split("/");
  if (serverOutdated) {  // drawn without taking a turn, so it never cancels a render already on its way
    view.replaceChildren(...outdatedScreen());
    return;
  }
  const mine = ++renderToken;
  document.querySelectorAll(".tabs a").forEach((a) => {
    const tab = a.dataset.tab;
    const on = tab === name || (tab === "new" && name === "compose") || (tab === "home" && (name === "job" || name === "edit")) || (tab === "vault" && name === "vault");
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  let nodes;
  try {
    const id = arg ? decodeURIComponent(arg) : "";
    if (name === "new") nodes = newScreen();
    else if (name === "compose") nodes = composeScreen();
    else if (name === "job" && id) nodes = await jobScreen(id, keepScroll);
    else if (name === "edit" && id) nodes = await editScreen(id);
    else if (name === "vault" && id) nodes = await itemScreen(id);
    else if (name === "vault") nodes = await vaultScreen();
    else nodes = await homeScreen(keepScroll);
  } catch (err) {
    if (err instanceof Unchanged) return;
    if (err instanceof NotPaired) nodes = pairScreen();
    else if (serverOutdated) nodes = outdatedScreen();
    else {
      nodes = [...header(err instanceof Offline ? "Can’t reach the laptop" : "Something went wrong", null, err.message),
        el("button", { class: "btn", type: "button", text: "Try again", onclick: () => render() })];
    }
  }
  if (mine !== renderToken) return; // a newer render started while this one waited
  const y = window.scrollY;
  view.replaceChildren(...nodes.flat().filter(Boolean));
  if (keepScroll) window.scrollTo(0, y);
  else { window.scrollTo(0, 0); view.focus({ preventScroll: true }); }
}

window.addEventListener("hashchange", () => render());
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") { connectEvents(); render(true); }
});

applyTheme();
connectEvents();
checkServer().then(() => render());
