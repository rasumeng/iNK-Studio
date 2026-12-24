// iNK Studio phone app. Plain JS, no build step. Every piece of data is set with textContent.
"use strict";

const STAGES = ["analysis", "storyboard", "slides", "caption", "songs"];
const PAPERS = [["ivory", "Ivory"], ["midnight", "Midnight"]];
const PLATFORMS = [["instagram", "Instagram"], ["tiktok", "TikTok"]];
const MAX_CARD = 400;  // same limit as MAX_CARD on the laptop
const REEL = "post.reel.text";
const CARD_DRAFT = "ink-card-draft";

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
const API_VERSION = 6;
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

function isCard(post) { return post.content_type === "post.single"; }

function isReel(post) { return post.content_type === REEL; }

function slideCount(post, n) { return isReel(post) ? "Reel" : isCard(post) ? "Card" : `${n} slide${n === 1 ? "" : "s"}`; }

function statusLine(status, account) { return account ? `${status} · For ${account}` : status; }

function busyLabel(job) {
  if (isCard(job) && ["storyboard", "slides"].includes(job.progress.stage)) return "Drawing the card";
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
    if (/^(home|projects|job)/.test(route)) {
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

function formatChooser() {
  return [
    el("h1", { class: "prompt" }, "What are you ", el("em", {}, "making?")),
    el("div", { class: "formats" }, ["Single image", "Carousel", "Photo dump", "Reel"].map(name => {
      const href = name === "Reel" ? "#/reel" : name === "Carousel" ? "#/compose" : name === "Single image" ? "#/templates/single" : null;
      return el(href ? "a" : "div", {
        class: "format", href, "aria-disabled": href ? null : "true",
      }, el("div", { class: "art" }),
        el("div", { class: "format-label" }, name,
          href ? el("span", { "aria-hidden": "true", text: "↗" })
            : el("span", { class: "later", text: "Coming soon" })));
    })),
  ];
}

// Samples are fictional posts exported by the same renderers as finished work.
const TEMPLATES = [
  ...PAPERS.map(([id, name]) => ({
    id, name, format: "single", label: "Single image",
    description: id === "ivory" ? "Dark type on warm, textured paper." : "Warm white type on charcoal paper.",
    samples: [[id, "I left the window open for the sound of rain."]],
  })),
  {
    id: "carousel", name: "Ivory", format: "carousel", label: "Carousel",
    description: "A title page followed by numbered slides on warm ivory paper.",
    samples: [
      ["carousel-0", "The quiet hour"],
      ["carousel-1", "Before the city wakes, the bakery lights up."],
      ["carousel-2", "A little square of gold at the end of the street."],
    ],
  },
];

function sampleImage([file, text]) {
  return el("img", { src: `/static/sample-${file}.jpg`, alt: text, width: 1080, height: 1350 });
}

function templatesScreen(filter, id) {
  const filters = [["all", "All"], ["single", "Single image"], ["carousel", "Carousel"]];
  if (!filters.some(([key]) => key === filter)) filter = "all";
  const matches = TEMPLATES.filter(t => filter === "all" || t.format === filter);
  const selected = matches.find(t => t.id === id);
  if (selected) return templateDetail(selected, filter);
  return [
    el("h1", { class: "prompt" }, "Choose a ", el("em", {}, "template")),
    el("nav", { class: "chips template-filters", "aria-label": "Filter by format" },
      filters.map(([key, label]) => el("a", {
        class: "chip", href: `#/templates/${key}`, text: label,
        "aria-current": key === filter ? "true" : null,
      }))),
    el("div", { class: "template-grid" }, matches.map(t =>
      el("a", { class: "template-tile", href: `#/templates/${filter}/${t.id}`,
        "aria-label": `Preview ${t.name} · ${t.label}` },
        el("div", { class: "paper-stage", "aria-hidden": "true" }, sampleImage(t.samples[0])),
        el("div", { class: "row" }, el("strong", { text: t.name }), el("span", { text: "↗" })),
        el("span", { class: "small", text: t.label })))),
  ];
}

function templateDetail(template, filter) {
  const { name, label, samples, format, id } = template;
  const track = el("div", { class: "sample-track" }, samples.map(sampleImage));
  const counter = el("span", { role: "status" });
  const index = () => Math.round(track.scrollLeft / track.clientWidth) || 0;
  const arrow = (step, text, title) => el("button", {
    class: "icon-btn", type: "button", text, "aria-label": title,
    onclick: () => { track.scrollLeft = (index() + step) * track.clientWidth; },
  });
  const prev = arrow(-1, "←", "Previous slide");
  const next = arrow(1, "→", "Next slide");
  function update() {
    const i = index();
    counter.textContent = `${i + 1} / ${samples.length}`;
    prev.disabled = i === 0;
    next.disabled = i === samples.length - 1;
  }
  track.addEventListener("scroll", update);
  update();
  const use = el("a", {
    class: "btn use-template", text: "Use template →",
    href: format === "single" ? "#/card" : "#/compose",
    onclick: () => {
      if (format === "single") {
        sessionStorage.setItem(CARD_DRAFT, JSON.stringify({ ...readDraft(CARD_DRAFT), template: id }));
      }
    },
  });
  return [
    el("a", { class: "back", href: `#/templates/${filter}`, text: "← Templates" }),
    el("section", { class: "template-detail" },
      el("div", { class: "sample-stage" }, track,
        samples.length > 1 && el("div", { class: "sample-controls" }, prev, counter, next)),
      el("div", { class: "template-info" },
        el("span", { class: "small", text: `${label} · 4:5` }),
        el("h1", { class: "prompt", text: name }),
        el("p", { text: template.description }), use)),
  ];
}


function projectCard(project) {
  const saved = !!project.id;
  const id = saved ? project.id : project.slug;
  const cover = saved ? project.cover : project.slides[0];
  const count = saved ? project.slides : project.slides.length;
  const busy = ["queued", "running"].includes(project.state);
  const state = saved ? (project.posted ? "Posted" : "Approved")
    : project.state === "ready" ? "In review"
    : (busy && busyLabel(project)) || STATE_TEXT[project.state] || project.state;
  const preview = el("div", { class: isReel(project) ? "preview reel-cover" : "preview" },
    el("span", { "aria-hidden": "true", text: project.title }));
  if (cover) {
    const image = el("img", {
      src: slideUrl(saved ? "vault" : "job", id, cover, saved ? project.approved_at : project.slide_rev), alt: "", loading: "lazy",
      onerror: () => image.remove(),
    });
    preview.append(image);
  }
  return el("a", { class: "project", href: saved ? `#/vault/${enc(id)}` : `#/job/${enc(id)}` },
    preview,
    el("div", { class: "details" },
      el("strong", { text: project.title }),
      el("span", { class: "small", text: isReel(project) ? "Reel" : isCard(project) ? "Quote card" : count ? `Carousel · ${count} slide${count === 1 ? "" : "s"}` : "Carousel" }),
      el("span", { class: saved ? "status saved" : "status", text: state }),
      busy && el("div", { class: "bar" }, el("div", { style: `width:${percent(project)}%` }))));
}

async function homeScreen(refresh, all = false) {
  const [jobs, items] = await Promise.all([api("/api/jobs"), api("/api/vault")]);
  changed(all ? "projects" : "home", [jobs, items], refresh);
  const projects = [...jobs.filter(j => j.state !== "approved"), ...items]
    .sort((a, b) => b.number - a.number);
  return [
    ...(all ? [] : formatChooser()),
    el("section", { class: all ? "library" : "recent" },
      el("div", { class: "row" },
        el(all ? "h1" : "h2", { text: all ? "Projects" : "Recent projects" }),
        el("a", { href: all ? "#/vault" : "#/projects", text: all ? "Open Vault →" : "View all →" })),
      projects.length
        ? el("div", { class: "projects" }, (all ? projects : projects.slice(0, 4)).map(projectCard))
        : el("div", { class: "start" },
            el("p", { text: "Your projects will appear here." }),
            el("a", { href: "#/compose", text: "Start a carousel →" }))),
  ];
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
function accountField(saved) {
  const select = el("select", { class: "text", id: "account" });
  const field = el("label", { class: "field", for: "account", hidden: true }, "For", select);
  api("/api/profile").then((profile) => {
    if (profile.accounts.length < 2) return;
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
    placeholder: reel ? "Paste a quote, tips, a story or a poem" : single ? "Type or paste a few lines…" : "Type or paste your poem here…",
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
      if (!text.value.trim()) error.textContent = reel ? "Enter your text first." : single ? "Enter a quote first." : "Enter your poem first.";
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
    el("a", { class: "back", href: single ? "#/templates/single" : "#/new", text: single ? "← Templates" : "← Create" }),
    reel ? el("h1", { class: "prompt", text: "From text" }) : el("h1", { class: "prompt" }, single ? "Quote " : "Text ", el("em", { text: single ? "card" : "carousel" })),
    el("form", { class: reel ? "composition reel-compose" : "composition", onsubmit: submit }, editor, preview, actions),
  ];
}


function readDraft(key) {
  try { return JSON.parse(sessionStorage.getItem(key)) || {}; } catch { return {}; }
}

function charCount(text) {
  const count = el("span", { class: "small", "aria-live": "off" });
  const draw = () => {
    count.textContent = `${text.value.length} of ${MAX_CARD} characters`;
    count.className = text.value.length > MAX_CARD ? "warn" : "small";
  };
  text.addEventListener("input", draw);
  draw();
  return count;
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
  toast(`Press and hold ${names.length === 1 ? "the image" : "each slide"}, then Save to Photos`);
}

function slideStrip(kind, id, names, rev) {
  return el("div", { class: "slides" },
    names.map((n, i) => el("img", { src: slideUrl(kind, id, n, rev), alt: names.length === 1 ? "The finished image" : `Slide ${i + 1} of ${names.length}`, decoding: "async" })));
}

// Keep the position even if a live update briefly replaces the preview with progress.
let reviewPosition;

function reviewPreview(job, position) {
  const names = isCard(job) ? job.slides.slice(0, 1) : job.slides;
  const urls = names.map(name => slideUrl("job", job.slug, name, job.slide_rev));
  const track = el("div", { class: "sample-track" }, urls.map((src, i) =>
    el("img", { src, alt: isCard(job) ? "Your quote card" : `Slide ${i + 1} of ${urls.length}` })));
  const stage = el("section", { class: "sample-stage review-stage", "aria-label": "Post preview" }, track);
  if (urls.length === 1) return stage;

  track.tabIndex = 0;
  track.setAttribute("role", "group");
  track.setAttribute("aria-label", "Slides. Use left and right arrow keys to navigate.");
  const counter = el("span", { role: "status" });
  const arrow = (step, text, label) => el("button", {
    class: "icon-btn", type: "button", text, "aria-label": label,
    onclick: e => {
      select(position.index + step);
      if (e.currentTarget.disabled) track.focus({ preventScroll: true });
    },
  });
  const prev = arrow(-1, "←", "Previous slide");
  const next = arrow(1, "→", "Next slide");
  const thumbs = urls.map((src, i) => el("button", {
    type: "button", "aria-label": `Show slide ${i + 1}`, onclick: () => select(i),
  }, el("img", { src, alt: "" })));
  const strip = el("div", { class: "review-thumbs" }, thumbs);
  stage.append(el("div", { class: "sample-controls" }, prev, counter, next), strip);

  function mark(i) {
    position.index = i;
    counter.textContent = `${i + 1} / ${urls.length}`;
    prev.disabled = i === 0;
    next.disabled = i === urls.length - 1;
    for (const thumb of thumbs) thumb.removeAttribute("aria-current");
    thumbs[i].setAttribute("aria-current", "true");
    strip.scrollLeft = thumbs[i].offsetLeft - (strip.clientWidth - thumbs[i].offsetWidth) / 2;
  }
  function select(i) {
    if (i < 0 || i >= urls.length) return;
    track.scrollLeft = i * track.getBoundingClientRect().width;
    mark(i);
  }
  track.addEventListener("scroll", () => {
    const i = Math.round(track.scrollLeft / track.clientWidth);
    if (i !== position.index && thumbs[i]) mark(i);
  });
  stage.addEventListener("keydown", e => {
    if (e.altKey || e.metaKey || e.ctrlKey || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
    e.preventDefault();
    const i = position.index + (e.key === "ArrowLeft" ? -1 : 1);
    select(i);
    if (strip.contains(e.target)) thumbs[i]?.focus({ preventScroll: true });
    else if (e.target.disabled) track.focus({ preventScroll: true });
  });
  // The track has a measurable width only after render() attaches it.
  requestAnimationFrame(() => {
    if (stage.isConnected) select(Math.min(position.index, urls.length - 1));
  });
  return stage;
}


function reelPlayer(src, poster) {
  return el("section", { class: "sample-stage reel-stage", "aria-label": "Reel preview" },
    el("video", { src, poster, controls: true, playsinline: true, preload: "metadata", "aria-label": "Reel video" }));
}

const reelDrafts = new Map();

function reelReview(job, approve) {
  const { slug, slide_rev: rev, slides, screen_times: times, slide_texts: texts } = job;
  const url = `/api/jobs/${enc(slug)}`;
  const poster = slides.length ? slideUrl("job", slug, slides[0], rev) : null;
  const stage = poster && reelPlayer(`${url}/video?v=${enc(rev)}`, poster);
  const video = stage?.firstElementChild;
  const saved = { pace: "natural", pauses: [], emphasis: null, cover: 0, ...job.reel };
  saved.pauses = [...saved.pauses].sort((a, b) => a - b);
  const draft = reelDrafts.get(slug) || { changes: {}, selected: 0, sending: false };
  reelDrafts.set(slug, draft);
  if (!draft.sending) for (const [key, value] of Object.entries(draft.changes)) {
    if (JSON.stringify(value) === JSON.stringify(saved[key])) delete draft.changes[key];
  }
  const editable = job.state === "ready" || job.state === "needs you";
  const values = () => ({ ...saved, ...draft.changes });
  const reason = el("p", { class: "muted reel-reason", id: "reel-approve-reason", role: "status", hidden: true });
  if (!texts?.length) return { stage, reason };

  let selected = Math.min(draft.selected, texts.length - 1);
  const marks = texts.map(() => el("span", { class: "small" }));
  const lines = texts.map((text, i) => el("button", {
    class: "reel-line", type: "button", "aria-pressed": "false",
    onclick: () => {
      selected = draft.selected = i;
      if (video && Number.isFinite(times?.[i])) video.currentTime = times[i];
      paint();
    },
  }, el("span", { text }), marks[i]));
  const source = el("section", { class: "reel-source" },
    el("h2", { class: "title", text: "Your writing" }),
    el("p", { class: "muted", text: editable ? "Choose a line to seek or change its settings." : "Choose a line to seek." }),
    el("div", { class: "reel-lines" }, lines));

  const pace = choice("Pace", [["slow", "Slow"], ["natural", "Natural"], ["quick", "Quick"]], values().pace);
  pace.addEventListener("click", () => set("pace", pace.dataset.value));
  const heading = el("h2", { class: "title" });
  const selectedText = el("p", { class: "reel-selected" });
  const toggle = (text, change) => el("input", { type: "checkbox", class: "reel-switch", role: "switch", "aria-label": text, onchange: change });
  const pause = toggle("Longer pause", () => {
    const pauses = new Set(values().pauses);
    if (pause.checked) pauses.add(selected); else pauses.delete(selected);
    set("pauses", [...pauses].sort((a, b) => a - b));
  });
  const emphasis = toggle("Emphasise this line", () => set("emphasis", emphasis.checked ? selected : null));
  const cover = el("button", { class: "btn secondary", type: "button", text: "Use as cover",
    onclick: () => set("cover", selected) });
  const redraw = el("p", { class: "muted", text: "Redrawing takes about 20 seconds." });
  const update = el("button", { class: "btn", type: "button", text: "Update the video", onclick: async () => {
    if (draft.sending || !Object.keys(draft.changes).length) return;
    draft.sending = true;
    paint();
    try {
      await api(`${url}/changes`, { json: { reel: draft.changes } });
      draft.changes = {};
    } catch (err) {
      toast(err.message);
    } finally {
      draft.sending = false;
      if (route === `job/${enc(slug)}` && (!update.isConnected || !Object.keys(draft.changes).length)) render(true);
      else paint();
    }
  } });
  const pacing = editable && el("section", { class: "reel-settings reel-pace" },
    el("h2", { class: "title", text: "Pace" }), pace);
  const settings = editable && el("section", { class: "reel-settings" },
    poster && el("div", { class: "reel-line-settings reel-cover-setting" },
      el("h2", { class: "title", text: "Cover" }),
      el("img", { src: poster, alt: "Current cover" }),
      el("p", { class: "muted", text: "Choose a line to change the cover." })),
    el("div", { class: "reel-line-settings" }, heading, selectedText,
      el("label", { class: "row" }, "Longer pause", pause),
      el("label", { class: "row" }, "Emphasise this line", emphasis), cover),
    redraw, update);

  function set(key, value) {
    if (draft.sending) return;
    if (JSON.stringify(value) === JSON.stringify(saved[key])) delete draft.changes[key];
    else draft.changes[key] = value;
    paint();
  }

  function paint() {
    const current = values();
    const dirty = Object.keys(draft.changes).length > 0;
    lines.forEach((line, i) => {
      line.setAttribute("aria-pressed", String(i === selected));
      marks[i].textContent = [
        current.pauses.includes(i) && "Longer pause",
        current.emphasis === i && "Emphasised",
        current.cover === i && "Cover",
      ].filter(Boolean).join(" \u00b7 ");
    });
    heading.textContent = `Line ${selected + 1}`;
    selectedText.textContent = texts[selected];
    pause.checked = current.pauses.includes(selected);
    emphasis.checked = current.emphasis === selected;
    for (const button of pace.children) button.disabled = draft.sending;
    pause.disabled = emphasis.disabled = update.disabled = draft.sending;
    cover.disabled = draft.sending || current.cover === selected;
    update.hidden = redraw.hidden = !dirty;
    reason.hidden = !(approve && (dirty || draft.sending));
    reason.textContent = draft.sending ? "Sending video changes." : "Update the video before approving.";
    if (approve) {
      approve.disabled = dirty || draft.sending;
      if (reason.hidden) approve.removeAttribute("aria-describedby");
      else approve.setAttribute("aria-describedby", reason.id);
    }
  }

  let playing = -1;
  function markPlaying() {
    const i = times?.findIndex((time, index) => index < texts.length && video.currentTime >= time && video.currentTime < times[index + 1]);
    const next = i === -1 && video.ended ? texts.length - 1 : i;
    if (next === playing) return;
    lines[playing]?.removeAttribute("aria-current");
    lines[next]?.setAttribute("aria-current", "true");
    playing = next;
  }
  video?.addEventListener("timeupdate", markPlaying);
  if (video) markPlaying();
  paint();
  return { stage, pacing, source, settings, reason };
}

function editReelScreen(job) {
  const title = el("input", { class: "text", id: "title", maxlength: 80, value: job.title });
  const paper = choice("Paper", PAPERS, job.template || "ivory");
  const caption = el("textarea", { class: "poem small-text", id: "caption", maxlength: 2200 });
  caption.value = job.caption;
  const texts = job.slide_texts;
  const screens = texts.map((text, i) => {
    const input = el("textarea", { class: "poem small-text", id: `screen-${i + 1}`, required: true });
    input.value = text;
    return input;
  });
  const send = el("button", { class: "btn", type: "submit", text: "Send changes to the studio" });
  const form = el("form", { class: "types", onsubmit: e => {
    e.preventDefault();
    if (send.disabled) return;
    const payload = {};
    if (title.value.trim() !== job.title) payload.title = title.value;
    if (paper.dataset.value !== (job.template || "ivory")) payload.template = paper.dataset.value;
    if (caption.value.trim() !== job.caption.trim()) payload.caption = caption.value;
    const edited = {};
    for (const [i, input] of screens.entries()) {
      if (!input.value.trim()) { toast("Enter text for this screen."); input.focus(); return; }
      if (input.value !== texts[i]) edited[i] = input.value;
    }
    if (Object.keys(edited).length) payload.slide_text = edited;
    sendChanges(job, send, payload);
  } },
    el("label", { class: "field", for: title.id }, "Title", title),
    el("div", { class: "field" }, "Paper", paper),
    el("label", { class: "field", for: caption.id }, "Caption", caption),
    captionHint(job),
    screens.map((input, i) => el("label", { class: "field", for: input.id }, `Screen ${i + 1}`, input)),
    send);
  return [...header("Request changes", `#/job/${enc(job.slug)}`, job.title), form];
}

function saveReel(id) {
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
    el("p", { class: "muted", text: "Silent on purpose. Add a song in Instagram." }),
    navigator.canShare && navigator.share ? save : download);
}

async function jobScreen(slug, refresh) {
  const job = await api(`/api/jobs/${enc(slug)}`);
  changed(`job/${slug}`, job, refresh);
  if (!refresh || reviewPosition?.slug !== slug) reviewPosition = { slug, index: 0 };
  const out = header(job.title, "#/home", statusLine(STATE_TEXT[job.state] || job.state, job.account));

  if (job.state === "queued" || job.state === "running") {
    out.push(el("div", { class: "card", role: "status" },
      el("span", { class: "title", text: busyLabel(job) }),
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

  const spelling = [];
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
      class: "btn", type: "button", text: isReel(job) ? "Approve reel" : "Approve and save to vault",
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
    spelling.push(el("p", { class: "muted", text: `Answer the words above. The ${isReel(job) ? "video is" : isCard(job) ? "card is" : "slides are"} redrawn after each answer.` }));
  } else if (job.state === "approved") {
    actions.push(el("a", { class: "btn secondary", href: "#/vault", text: "Open the vault" }));
  }
  if (actions.length) actions.push(el("a", {
    class: "btn secondary", href: `#/edit/${enc(slug)}`, text: "Request changes",
  }));

  const reel = isReel(job);
  const review = reel ? reelReview(job, job.state === "ready" ? actions[0] : null) : null;
  const reviewActions = actions.length > 0 && el("div", { class: "review-actions" }, review?.reason, actions);
  const writing = () => el("div", { class: "review-text", text: job.writing });
  return [el("div", { class: reel ? "review reel-review" : "review" },
    el("div", { class: "review-head" }, out),
    review?.stage,
    review?.pacing,
    el("div", { class: "review-source" },
      spelling.length > 0 && el("section", { class: "review-spelling" }, spelling),
      reel ? review.source : el("section", { class: "review-original" }, el("h2", { class: "title", text: "Your writing" }), writing())),
    !reel && job.slides.length > 0 && reviewPreview(job, reviewPosition),
    el("div", { class: "review-details" },
      review?.settings,
      reel && reviewActions,
      Boolean(job.caption) && el("section", { class: "review-caption" },
        el("div", { class: "row" }, el("h2", { class: "title", text: "Caption" }), copyButton(job.caption)),
        el("pre", { class: "caption", text: job.caption })),
      job.songs.length > 0 && el("section", { class: "review-songs" }, songsList(job.songs)),
      !reel && el("details", {}, el("summary", { class: "title", text: "Your writing" }), writing()),
      !reel && reviewActions,
      !reel && actions.length > 0 && quoteCardLink(job)))];
}

function captionHint(job) {
  return el("p", { class: "muted", text: job.caption_by === "model"
    ? "The studio wrote the reflective line. Edit or empty it freely."
    : "Edit it freely. Empty it to have the studio write one again." });
}

function sendChanges(job, btn, payload) {
  if (!Object.keys(payload).length) { toast("Nothing has changed yet"); return; }
  act(btn, async () => {
    await api(`/api/jobs/${enc(job.slug)}/changes`, { json: payload });
    toast(`Sent. The studio is redoing the ${isReel(job) ? "video" : isCard(job) ? "card" : "slides"}`);
    location.hash = `#/job/${enc(job.slug)}`;
  });
}

function editCardScreen(job) {
  const shown = (job.slide_texts || [])[0] || job.units.join("\n");
  const retyped = (job.edited_slides || []).includes(0);
  let original = false;  // the author asked for the words as first written
  const title = el("input", { class: "text", id: "title", maxlength: "80", value: job.title });
  const words = el("textarea", { class: "poem card-text", id: "words", maxlength: MAX_CARD });
  words.value = shown;
  words.addEventListener("input", () => { original = false; });
  const count = charCount(words);
  const paper = choice("Paper", PAPERS, job.template || "ivory");
  const caption = el("textarea", { class: "poem small-text", id: "caption", maxlength: "2200" });
  caption.value = job.caption;
  const send = el("button", { class: "btn", type: "submit", text: "Send changes to the studio" });
  const form = el("form", {
    class: "types",
    onsubmit: (e) => {
      e.preventDefault();
      if (!words.value.trim()) { toast("The card needs some words"); return; }
      const payload = {};
      if (title.value.trim() !== job.title) payload.title = title.value;
      if (original) payload.slide_text = { 0: "" };
      else if (words.value !== shown) payload.slide_text = { 0: words.value };
      if (paper.dataset.value !== (job.template || "ivory")) payload.template = paper.dataset.value;
      if (caption.value.trim() !== job.caption.trim()) payload.caption = caption.value;
      sendChanges(job, send, payload);
    },
  },
    el("label", { class: "field", for: "title", text: "Title" }, title),
    el("label", { class: "field", for: "words", text: "Words on the card" }, words),
    count,
    retyped ? el("button", {
      class: "btn secondary", type: "button", text: "Use the original words",
      onclick: () => {
        words.value = job.units.join("\n");
        words.dispatchEvent(new Event("input"));
        original = true;
      },
    }) : null,
    el("p", { class: "muted", text: "The studio never changes your words. Text you retype is used exactly as you type it." }),
    el("div", { class: "field" }, "Paper", paper),
    el("label", { class: "field", for: "caption", text: "Caption" }, caption),
    captionHint(job),
    send);
  return [...header("Request changes", `#/job/${enc(job.slug)}`, job.title), form];
}

async function editScreen(slug) {
  const job = await api(`/api/jobs/${enc(slug)}`);
  if (!job.units) { serverOutdated = true; return outdatedScreen(); }
  if (!job.units.length) return [...header("Request changes", `#/job/${enc(slug)}`, "This post has not finished running yet.")];
  if (isReel(job)) return editReelScreen(job);
  if (isCard(job)) return editCardScreen(job);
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
    onsubmit: (e) => {
      e.preventDefault();
      const payload = {};
      if (title.value.trim() !== job.title) payload.title = title.value;
      const now = [...starts].sort((a, b) => a - b);
      if (now.join(",") !== original) payload.breaks = now;
      if (open.size) { toast("Tap Done on the slide you are editing first"); return; }
      if (Object.keys(typed).length) payload.slide_text = typed;
      if (caption.value.trim() !== job.caption.trim()) payload.caption = caption.value;
      if (note.value.trim() !== job.note) payload.note = note.value;
      sendChanges(job, send, payload);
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
    captionHint(job),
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
  return el("a", { class: isReel(item) ? "tile reel-tile" : "tile", href: `#/vault/${enc(item.id)}` },
    first ? el("img", { src: slideUrl("vault", item.id, first, item.approved_at), alt: "", loading: "lazy", decoding: "async" }) : el("div", { class: "ph" }),
    el("span", { class: "title", text: item.title }),
    el("span", { class: item.posted ? "good" : "small", text: isReel(item) && item.posted ? "Reel · Posted" : item.posted ? "Posted" : slideCount(item, item.slides) }));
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
  const label = item.number ? `ink-${String(item.number).padStart(3, "0")}` : "ink-card";
  return [
    ...header(item.title, "#/vault", statusLine(item.posted ? "Posted" : "Ready to post", item.account)),
    item.video === "reel.mp4"
      ? reelPlayer(`/api/vault/${enc(item.id)}/video`, slideUrl("vault", item.id, item.cover, item.approved_at))
      : slideStrip("vault", item.id, item.slide_files, item.approved_at),
    item.video === "reel.mp4" ? saveReel(item.id) : el("div", { class: "btns" },
      el("button", { class: "btn", type: "button", text: isCard(item) ? "Save card" : "Save all slides", onclick: () => saveAll("vault", item.id, item.slide_files, label, item.approved_at) })),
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

async function profileScreen() {
  const profile = await api("/api/profile");
  return [
    ...header("Profile", null, "Kept on your laptop. Handles never go on a slide, a caption or a song list."),
    ...appearanceControls(),
    el("h2", { class: "label", text: "Accounts" }),
    profile.accounts.length
      ? el("div", { class: "types" }, profile.accounts.map((a) => el("a", { class: "type", href: `#/account/${enc(a.id)}` },
          el("span", { class: "t" },
            el("span", { class: "title", text: a.name }),
            el("span", { class: "small", text: platformName(a.platform) + (a.handle ? ` · @${a.handle}` : "") }),
            a.id === profile.default ? el("span", { class: "good", text: "New posts go here" }) : null),
          el("span", { "aria-hidden": "true", text: "›" }))))
      : el("p", { class: "empty", text: "No accounts yet. Add one to say where a post is meant to go." }),
    el("a", { class: "btn" + (profile.accounts.length ? " secondary" : ""), href: "#/account", text: "Link account" }),
    el("h2", { class: "label", text: "Music" }),
    el("div", { class: "type off", "aria-disabled": "true" },
      el("span", { class: "t" },
        el("span", { class: "title", text: "Spotify taste" }),
        el("span", { class: "small", text: "Song picks from your own listening. Needs a Spotify sign-in first." })),
      el("span", { class: "soon", text: "Later" })),
  ];
}

async function accountScreen(id) {
  const profile = id ? await api("/api/profile") : null;
  const account = id ? profile.accounts.find((a) => a.id === id) : { name: "", platform: "instagram", handle: "" };
  if (!account) throw new Error("That account is no longer in the studio.");
  const url = "/api/profile/accounts" + (id ? `/${enc(id)}` : "");
  const done = (text) => { toast(text); location.hash = "#/profile"; };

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
    el("p", { class: "muted", text: "This is a label only. The studio never signs in or posts for you." }),
    save);
  const out = [...header(id ? "Edit account" : "Link account", "#/profile"), form];
  if (!id) return out;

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
  return out;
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
  clearTimeout(refreshTimer);
  route = (location.hash || "#/home").slice(2);
  const [name, arg] = route.split("/");
  if (serverOutdated) {  // drawn without taking a turn, so it never cancels a render already on its way
    view.replaceChildren(...outdatedScreen());
    return;
  }
  const mine = ++renderToken;
  document.querySelectorAll(".tabs a").forEach((a) => {
    const tab = a.dataset.tab;
    const on = (tab === "new" && name === "templates") || (tab === "projects" && name === "vault") || tab === name || (tab === "new" && (name === "compose" || name === "card" || name === "reel")) || (tab === "home" && (name === "job" || name === "edit")) || (tab === "profile" && name === "account");
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  let nodes;
  try {
    const id = arg ? decodeURIComponent(arg) : "";
    if (name === "new") nodes = [...formatChooser(), el("a", { class: "back", href: "#/templates", text: "Browse templates →" })];
    else if (name === "projects") nodes = await homeScreen(keepScroll, true);
    else if (name === "templates") nodes = templatesScreen(id, route.split("/")[2]);
    else if (name === "compose") nodes = compositionScreen(false);
    else if (name === "reel") nodes = compositionScreen(false, true);
    else if (name === "card") nodes = compositionScreen(true);
    else if (name === "profile") nodes = await profileScreen();
    else if (name === "account") nodes = await accountScreen(id);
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
  view.classList.toggle("wide", nodes.some(node => node?.matches?.(".prompt, .library, .template-detail")));
  view.replaceChildren(...nodes.flat().filter(Boolean));
  if (keepScroll) window.scrollTo(0, y);
  else { window.scrollTo(0, 0); view.focus({ preventScroll: true }); }
}

window.addEventListener("hashchange", () => render());
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  connectEvents();
  // Forms are left alone, so switching apps to copy a handle or a line never loses what was typed.
  if (!/^(compose|card|reel|edit|account)/.test(route)) render(true);
});

applyTheme();
connectEvents();
checkServer().then(() => render());
