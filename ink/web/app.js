// iNK Studio phone app. Plain JS, no build step. Every piece of data is set with textContent.
"use strict";

const STAGES = ["analysis", "storyboard", "slides", "caption", "songs"];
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

async function api(path, options = {}) {
  const init = { credentials: "same-origin", ...options };
  if (options.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(options.json);
  }
  const res = await fetch(path, init);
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

function slideUrl(kind, id, name) {
  return kind === "job" ? `/api/jobs/${enc(id)}/slides/${enc(name)}` : `/api/vault/${enc(id)}/slides/${enc(name)}`;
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
  events.onopen = () => setOnline(true, "Laptop online");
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

function formatChooser() {
  return [
    el("h1", { class: "prompt" }, "What are you ", el("em", {}, "making?")),
    el("div", { class: "formats" }, ["Single image", "Carousel", "Photo dump", "Reel"].map(name => {
      const live = name === "Carousel";
      return el(live ? "a" : "div", {
        class: "format", href: live ? "#/compose" : null, "aria-disabled": live ? null : "true",
      }, el("div", { class: "art" }),
        el("div", { class: "format-label" }, name,
          live ? el("span", { "aria-hidden": "true", text: "↗" })
            : el("span", { class: "later", text: "Coming soon" })));
    })),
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
    : (busy && project.progress?.label) || STATE_TEXT[project.state] || project.state;
  const preview = el("div", { class: "preview" },
    el("span", { "aria-hidden": "true", text: project.title }));
  if (cover) {
    const image = el("img", {
      src: slideUrl(saved ? "vault" : "job", id, cover), alt: "", loading: "lazy",
      onerror: () => image.remove(),
    });
    preview.append(image);
  }
  return el("a", { class: "project", href: saved ? `#/vault/${enc(id)}` : `#/job/${enc(id)}` },
    preview,
    el("div", { class: "details" },
      el("strong", { text: project.title }),
      el("span", { class: "small", text: count ? `Carousel · ${count} slide${count === 1 ? "" : "s"}` : "Carousel" }),
      el("span", { class: saved ? "status saved" : "status", text: state }),
      busy && el("div", { class: "bar" }, el("div", { style: `width:${percent(project)}%` }))));
}

async function homeScreen(all = false) {
  const [jobs, items] = await Promise.all([api("/api/jobs"), api("/api/vault")]);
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

function profileScreen() {
  return [
    ...header("Profile", "#/home"),
    el("h2", { class: "label", text: "Appearance" }),
    ...["Ivory", "Midnight"].map((label, i) => {
      const theme = i ? "dark" : "light";
      return el("button", { class: "btn secondary", text: label, "data-mode": theme,
        "aria-pressed": String(document.documentElement.dataset.theme === theme),
        onclick: () => { localStorage.setItem("ink-theme", theme); applyTheme(); } });
    }),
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

async function saveAll(kind, id, names, label) {
  try {
    const files = await Promise.all(names.map(async (n) => {
      const res = await fetch(slideUrl(kind, id, n), { credentials: "same-origin" });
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

function slideStrip(kind, id, names) {
  return el("div", { class: "slides" },
    names.map((n, i) => el("img", { src: slideUrl(kind, id, n), alt: `Slide ${i + 1} of ${names.length}`, loading: "lazy" })));
}

async function jobScreen(slug) {
  const job = await api(`/api/jobs/${enc(slug)}`);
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
    out.push(el("h2", { class: "label", text: `${job.slides.length} slides` }), slideStrip("job", slug, job.slides));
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
  } else if (job.state === "needs you") {
    out.push(el("p", { class: "muted", text: "Answer the words above. The slides are redrawn after each answer." }));
  } else if (job.state === "approved") {
    out.push(el("a", { class: "btn secondary", href: "#/vault", text: "Open the vault" }));
  }
  return out;
}

function tile(item) {
  const first = item.cover;
  return el("a", { class: "tile", href: `#/vault/${enc(item.id)}` },
    first ? el("img", { src: slideUrl("vault", item.id, first), alt: "", loading: "lazy" }) : el("div", { class: "ph" }),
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
    slideStrip("vault", item.id, item.slide_files),
    el("div", { class: "btns" },
      el("button", { class: "btn", type: "button", text: "Save all slides", onclick: () => saveAll("vault", item.id, item.slide_files, label) })),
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

// ---------- router ----------

async function render(keepScroll) {
  clearTimeout(refreshTimer);
  route = (location.hash || "#/home").slice(2);
  const [name, arg] = route.split("/");
  const mine = ++renderToken;
  document.querySelectorAll(".tabs a").forEach((a) => {
    const tab = a.dataset.tab;
    const on = tab === name || (tab === "new" && name === "compose") ||
      (tab === "home" && name === "job") || (tab === "projects" && name === "vault");
    a.classList.toggle("on", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  let nodes;
  try {
    const id = arg ? decodeURIComponent(arg) : "";
    if (name === "new") nodes = formatChooser();
    else if (name === "projects") nodes = await homeScreen(true);
    else if (name === "profile") nodes = profileScreen();
    else if (name === "templates") nodes = [
      ...header("Templates", "#/home"),
      el("a", { class: "card", href: "#/compose" },
        el("strong", { text: "Ivory" }), el("span", { text: "Create a text carousel →" })),
    ];
    else if (name === "compose") nodes = composeScreen();
    else if (name === "job" && id) nodes = await jobScreen(id);
    else if (name === "vault" && id) nodes = await itemScreen(id);
    else if (name === "vault") nodes = await vaultScreen();
    else nodes = await homeScreen();
  } catch (err) {
    nodes = err instanceof NotPaired
      ? pairScreen()
      : [...header("Can’t reach the laptop", null, err.message),
         el("button", { class: "btn", type: "button", text: "Try again", onclick: () => render() })];
  }
  if (mine !== renderToken) return; // a newer render started while this one waited
  const y = window.scrollY;
  view.classList.toggle("wide", nodes.some(node => node?.matches?.(".prompt, .library")));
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
render();
