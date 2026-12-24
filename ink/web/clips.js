"use strict";

function clipUpload() {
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
  const form = el("form", { class: "clip-screen clip-upload scene-grid", onsubmit: upload },
    el("div", { class: "scene-stack" },
      el("label", { class: "field" }, "Choose a video", file),
      el("p", { class: "muted", text: "Up to 10 minutes and 2 GB. Your original stays on your laptop and is never changed." })),
    el("div", { class: "scene-stack" }, el("label", { class: "field" }, "Title (optional)", title),
      account.field, error, go, meter));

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
    if (video.size > 2e9) {
      error.textContent = "Choose a video up to 2 GB.";
      return;
    }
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
  return [...header("Edit a video", "#/reel"), form];
}

function clipTime(seconds) {
  const t = Math.round(seconds);
  return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0");
}

function clipPlayer(base, fps) {
  const video = el("video", { playsinline: true, preload: "auto", "aria-label": "Video preview" });
  const frame = el("iframe", { title: "Video captions", tabindex: -1 });
  const box = el("div", { class: "scene-frame" }, video, frame);
  const play = sceneButton("Play", toggle);
  const bar = el("input", { type: "range", min: 0, step: "any", value: 0, "aria-label": "Reel position" });
  const clock = el("span");
  const warning = el("p", { role: "alert" });
  const node = el("section", { class: "clip-player" }, box, el("div", { class: "row" }, play, bar, clock), warning);
  const resize = new ResizeObserver(() => frame.style.transform = "scale(" + box.clientWidth / 1080 + ")");
  resize.observe(box);
  let film, parts, total, index, raf, lastLine, lastWord;
  play.disabled = bar.disabled = true;

  function draw(time) {
    bar.value = time;
    const label = clipTime(time) + " / " + clipTime(total);
    if (clock.textContent !== label) clock.textContent = label;
    const line = film.captions.find(c => c.times[0] <= time && time < c.end);
    const now = line && film.style === "punchy" ? line.times.findLastIndex(t => t <= time) : -1;
    if (line === lastLine && now === lastWord) return;
    if (frame.contentWindow?.setCaption) {
      frame.contentWindow.setCaption(film.style, line?.words || [], now);
      lastLine = line;
      lastWord = now;
    }
  }
  function seek(time) {
    index = parts.findIndex(p => time < p.until);
    if (index < 0) index = parts.length - 1;
    const part = parts[index];
    video.style.transform = film.zoom && index % 2 ? "scale(1.12)" : "";
    if (video.readyState) video.currentTime = Math.min(part.end - 1 / fps, part.start + (time - part.offset));
    draw(time);
  }
  function pause() {
    cancelAnimationFrame(raf);
    video.pause();
    play.textContent = "Play";
  }
  function tick() {
    const part = parts[index];
    if (!video.seeking) {
      if (video.currentTime >= part.end || video.ended) {
        if (index === parts.length - 1) {
          pause();
          seek(total);
          return;
        }
        seek(part.until);
      } else draw(part.offset + Math.max(0, video.currentTime - part.start));
    }
    raf = requestAnimationFrame(tick);
  }
  function toggle() {
    if (!video.paused) return pause();
    if (+bar.value >= total) seek(0);
    play.textContent = "Pause";
    video.play().catch(err => {
      if (err.name === "AbortError") return;
      pause();
      warning.textContent = "Could not play the video.";
    });
    tick();
  }
  // Background tabs suspend animation frames while audio can keep playing.
  function visibility() { if (document.hidden) pause(); }
  document.addEventListener("visibilitychange", visibility);
  bar.oninput = () => { pause(); seek(+bar.value); };
  video.onloadedmetadata = () => {
    play.disabled = bar.disabled = false;
    seek(+bar.value);
  };
  video.onerror = () => { pause(); warning.textContent = "Could not load the video."; };
  frame.onload = () => { lastWord = null; draw(+bar.value); };
  frame.src = "/template/clip.html";
  video.src = base + "/source";
  function update(next) {
    const resume = !video.paused;
    pause();
    film = next;
    // Offsets share the edited clock. Keep frame sums exact at the joins.
    let frames = 0;
    parts = film.parts.map(([a, b]) => {
      const offset = frames / fps;
      frames += b - a;
      return { start: a / fps, end: b / fps, offset, until: frames / fps };
    });
    total = bar.max = frames / fps;
    lastWord = null;
    seek(Math.min(+bar.value, total));
    if (resume && +bar.value < total) toggle();
  }
  return { node, update, pause, dispose() {
    pause();
    document.removeEventListener("visibilitychange", visibility);
    resize.disconnect();
    frame.onload = video.onerror = video.onloadedmetadata = null;
    video.removeAttribute("src");
    video.load();
  } };
}

function clipTranscript(clip, changes, preview, pause) {
  const summary = el("strong", { class: "title", role: "status" });
  if (!clip.words.length) return { node: el("p", { class: "muted", text: "No words were heard." }), update() {} };

  const flow = el("div", { class: "clip-flow", role: "group", "aria-label": "Transcript. Use arrow keys to move between words." });
  const field = el("input", { class: "text", maxlength: 60 });
  const heard = el("p", { class: "muted" });
  const dialog = el("dialog", { class: "clip-correction", "aria-label": "Correct a word" },
    el("form", { class: "scene-stack", method: "dialog" },
      el("label", { class: "field" }, "Word in captions", field), heard,
      el("p", { class: "muted", text: "Leave it blank to hide it. This changes only the captions. The sound stays the same." }),
      el("div", { class: "btns" }, sceneButton("Cancel", () => dialog.close()),
        el("button", { class: "btn", value: "apply", text: "Apply" }))));
  let editing, active, cuts = [], style, groups;
  const buttons = clip.words.map(({ text, heard }, i) =>
    el("button", { type: "button", tabindex: -1, "data-index": i, text: text || heard, class: text ? "" : "omitted" }));
  dialog.onclose = () => {
    if (dialog.returnValue !== "apply") return;
    const word = clip.words[editing], button = buttons[editing];
    const text = field.value.trim().replace(/\s+/g, " ");
    changes.words ??= {};
    changes.words[editing] = text === word.heard ? null : text;
    button.textContent = text || word.heard;
    button.classList.toggle("omitted", !text);
    preview();
  };
  function select(button) {
    if (active) active.tabIndex = -1;
    active = button;
    active.tabIndex = 0;
  }
  flow.onkeydown = event => {
    const forward = ["ArrowRight", "ArrowDown"].includes(event.key);
    if (!forward && !["ArrowLeft", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    let next = active;
    do { next = forward ? next.nextElementSibling : next.previousElementSibling; } while (next?.hidden);
    next?.focus();
  };
  flow.onfocusin = event => select(event.target);
  flow.onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    select(button);
    if (button.dataset.cut) {
      const cut = cuts.find(c => c.id === button.dataset.cut);
      changeCuts([cut], !cut.on);
      return;
    }
    pause();
    editing = +button.dataset.index;
    heard.textContent = "Heard “" + clip.words[editing].heard + "”";
    field.value = button.classList.contains("omitted") ? "" : button.textContent;
    dialog.returnValue = "";
    dialog.showModal();
    field.select();
  };

  const keep = sceneButton("Keep everything", () => changeCuts(cuts, false));
  const use = sceneButton("Use all cuts", () => changeCuts(cuts, true));
  const tools = el("div", { class: "btns" }, keep, use);
  const hint = el("p", { class: "muted" });
  function changeCuts(list, on) {
    const off = new Set(changes.keep ?? cuts.filter(c => !c.on).map(c => c.id));
    for (const cut of list) {
      if (on) off.delete(cut.id);
      else off.add(cut.id);
      showCut({ ...cut, on });
      cut.on = on;
    }
    changes.keep = [...off];
    preview();
  }
  function showCut(cut) {
    const { button, words } = groups.get(cut.id);
    const label = cut.text ? words.map(w => w.textContent).join(" ") || cut.text :
      (cut.end - cut.start).toFixed(1) + "s " + ({ start: "start", end: "end", pause: "pause" })[cut.kind];
    button.textContent = cut.text && !cut.on ? "Cut" : label;
    button.setAttribute("aria-label", (cut.on ? "Keep " : "Cut ") + label);
    button.setAttribute("aria-pressed", String(cut.on));
    for (const word of words) word.hidden = cut.on;
  }
  function arrange() {
    groups = new Map();
    const fragment = document.createDocumentFragment();
    let i = 0;
    for (const word of buttons) word.hidden = false;
    for (const cut of cuts) {
      while (i < buttons.length && clip.words[i].at < cut.start) fragment.append(buttons[i++]);
      const button = el("button", { type: "button", tabindex: -1, "data-cut": cut.id, class: cut.text ? "spoken" : "" });
      fragment.append(button);
      const words = [];
      while (cut.text && i < buttons.length && clip.words[i].at < cut.end) {
        words.push(buttons[i]);
        fragment.append(buttons[i++]);
      }
      groups.set(cut.id, { button, words });
    }
    while (i < buttons.length) fragment.append(buttons[i++]);
    flow.replaceChildren(fragment);
  }
  function update(film) {
    cuts = film.cuts.map(cut => ({ ...cut }));
    if (style !== film.style) arrange();
    style = film.style;
    cuts.forEach(showCut);
    if (!active || active.hidden || !flow.contains(active)) select(flow.querySelector("button:not([hidden])"));
    const count = cuts.filter(c => c.on).length;
    summary.textContent = count + (count === 1 ? " cut, " : " cuts, ") + clipTime(clip.original_seconds) + " becomes " + clipTime(film.seconds);
    tools.hidden = !cuts.length;
    hint.textContent = (cuts.length ? "Tap a cut to keep it or cut it again. " : "") + "Tap a word to fix its caption.";
  }
  const node = el("section", { class: "clip-section" }, el("h2", { class: "title", text: "Transcript" }),
    summary, tools, hint, flow, dialog);
  return { node, update };
}

function clipScreen(job, out, spelling, actions, title, caption, editing) {
  const base = "/api/jobs/" + enc(job.slug), link = "#/job/" + enc(job.slug);
  const clip = job.clip;
  if (!clip || clip.problem) {
    out[1].textContent = job.title;
    return [...out, ...spelling, el("p", { role: "alert", text: clip?.problem || "Could not open the edit." })];
  }
  const root = el("div", { class: "review scene-review clip-screen" }, el("div", { class: "review-head" }, out));
  const details = el("div", { class: "scene-stack clip-details" }, spelling);
  const life = new AbortController(), signal = life.signal;
  const changes = {};
  const save = sceneButton("Save changes", () => submit());
  save.hidden = true;
  const message = el("p", { role: "alert" });
  const footer = el("div", { class: "review-actions clip-actions" }, message, save);
  let player, pending, timer;
  function payload() {
    const json = {};
    if (title.value !== job.title) json.title = title.value;
    if (caption.value !== (job.caption || "")) json.caption = caption.value;
    if (Object.keys(changes).length) json.clip = changes;
    return json;
  }
  function mark() {
    const dirty = !!Object.keys(payload()).length;
    root.dataset.dirty = String(dirty);
    save.hidden = !dirty;
    details.querySelectorAll(".review-actions:not(.clip-actions) button").forEach(button => button.disabled = dirty);
  }
  title.oninput = caption.oninput = mark;
  async function submit(make = false) {
    if (root.inert) return;
    root.inert = true;
    root.dataset.dirty = "true";
    player?.pause();
    pending?.abort();
    message.textContent = "Saving…";
    try {
      const json = payload();
      let state = job;
      if (Object.keys(json).length) state = await api(base + "/changes", { json, signal });
      if (make) {
        while (["queued", "running"].includes(state.state)) {
          message.textContent = busyLabel(state);
          await new Promise(resolve => { timer = setTimeout(resolve, 600); });
          state = await api(base, { signal });
        }
        if (state.state === "planned") await api(base + "/make", { method: "POST", signal });
        else if (!state.video || state.state === "error") throw new Error(state.progress?.error || "Could not save the edit.");
      }
      if (signal.aborted) return;
      root.dataset.dirty = "false";
      if (editing) location.hash = link;
      else render();
    } catch (err) {
      root.inert = false;
      message.textContent = err.message;
      mark();
    }
  }

  if (job.video && !editing && job.state !== "planned") {
    root.append(reelPlayer(base + "/video?v=" + enc(job.slide_rev), job.slides.length ?
      slideUrl("job", job.slug, job.slides[0], job.slide_rev) : undefined));
    details.append(el("div", { class: "review-actions" }, actions),
      el("a", { class: "btn secondary", href: link + "/plan", text: "Change the edit" }));
  } else {
    player = clipPlayer(base, clip.fps);
    root.append(player.node);
    const transcript = clipTranscript(clip, changes, preview, player.pause);
    const menu = el("div", { class: "clip-styles", role: "group", "aria-label": "Style" });
    const about = el("p", { class: "muted" });
    const toggle = sceneButton("Captions", () => {
      changes.captions = !(changes.captions ?? clip.captions_on);
      toggle.setAttribute("aria-checked", String(changes.captions));
      preview();
    });
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(clip.captions_on));
    const selected = () => changes.style || clip.style;
    function showStyle() {
      for (const button of menu.children) {
        const on = button.value === selected();
        button.setAttribute("aria-pressed", String(on));
        if (on) about.textContent = button.title;
      }
    }
    api("/api/clip-styles", { signal }).then(({ styles }) => {
      for (const style of styles) {
        const button = sceneButton(style.name, () => {
          changes.style = style.id;
          showStyle();
          preview();
        });
        button.value = style.id;
        button.title = style.about;
        button.setAttribute("aria-description", style.about);
        if (style.id === clip.suggested) button.append(el("small", { text: "Suggested" }));
        menu.append(button);
      }
      showStyle();
    }).catch(err => { if (!signal.aborted) about.textContent = err.message; });

    function display(film) {
      player.update(film);
      transcript.update(film);
    }
    async function preview() {
      mark();
      pending?.abort();
      pending = new AbortController();
      const signal = pending.signal;
      message.textContent = "";
      try {
        const { film } = await api(base + "/preview", { json: { clip: changes }, signal });
        if (!signal.aborted) display(film);
      } catch (err) { if (!signal.aborted) message.textContent = err.message; }
    }
    display(clip);
    details.append(el("section", { class: "clip-section" },
      el("div", { class: "row" }, el("h2", { class: "title", text: "Style" }), clip.words.length ? toggle : null),
      menu, about, el("p", { class: "muted", text: "Suggested because " + clip.why + "." })), transcript.node);
    if (editing && job.video) details.append(el("a", { class: "back", href: link, text: "Back to the video" }));
    save.className = "btn secondary";
    footer.append(sceneButton("Make the reel", () => submit(true), true));
  }
  details.append(el("div", { class: "row" }, el("h2", { class: "title", text: "Post caption" }), copyButton(() => caption.value)),
    caption, job.songs.length ? el("section", { class: "review-songs" }, songsList(job.songs)) : null, footer);
  root.append(details);
  root.dispose = () => {
    if (signal.aborted) return;
    root.inert = true;
    life.abort();
    pending?.abort();
    clearTimeout(timer);
    if (player) player.dispose();
    else {
      const video = root.querySelector("video");
      video.pause();
      video.removeAttribute("src");
      video.load();
    }
  };
  return [root];
}
