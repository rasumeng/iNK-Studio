"use strict";

async function startScreen(refresh) {
  const recent = (await api("/api/jobs")).filter(job => job.state !== "approved")
    .sort((a, b) => b.changed - a.changed).slice(0, 4);
  changed("home", recent, refresh);
  const entry = (path, title, hint) => el("a", { href: "#/" + path },
    el("span", {}, el("strong", { text: title }), el("span", { class: "muted", text: hint })),
    el("span", { class: "entry-arrow", "aria-hidden": "true", text: "↗" }));
  return [
    el("section", { class: "opening" },
      el("h1", { class: "prompt" }, "What do ", el("span", {}, "you ", el("em", {}, "have?"))),
      el("nav", { class: "entries", "aria-label": "Start with" },
        entry("video", "A video", "Upload a recording to edit or cut into clips"),
        entry("words", "Words", "Turn one text into slides, a card or reels"),
        entry("live", "Something live", "Mark moments as you record in OBS"))),
    el("section", { class: "recent" },
      el("div", { class: "row" }, el("h2", { text: "Carry on" }),
        el("a", { href: "#/library", text: "View library" })),
      recent.length ? el("div", { class: "projects" }, recent.map(projectCard))
        : el("p", { class: "muted", text: "Posts you’re working on will appear here." })),
  ];
}

function wordFormats() {
  return [
    ["post.carousel.text", "Slides", "compose", "ink-carousel-draft"],
    ["post.single", "Quote card", "card", CARD_DRAFT],
    [REEL, "Text reel", "reel/text", "ink-reel-draft"],
    [SCENE, "Reel with moving pictures", "reel/generate", "ink-scene-draft"],
  ];
}

function wordsScreen() {
  const key = "ink-words-draft", draft = readDraft(key);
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
  return [...header("Words", "#/home"),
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
  const heading = el("h1");
  const rows = slugs.map(slug => {
    const label = el("strong");
    const status = el("span", { class: "small" });
    const fill = el("div");
    const bar = el("div", { class: "bar" }, fill);
    const link = el("a", { class: "card", href: "#/job/" + enc(slug) }, label, status, bar);
    return { slug, link, label, status, bar, fill };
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
