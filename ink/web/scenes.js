"use strict";

function sceneButton(text, onclick, primary = false) {
  return el("button", { type: "button", class: primary ? "btn" : "chip", text, onclick });
}

function feelField(value) {
  const field = el("textarea", { class: "text", rows: 2, maxlength: 300, placeholder: "A slow, lonely night with rain" });
  field.value = value || "";
  return el("label", { class: "field" }, "What should it feel like? (optional)", field);
}

function reelEntry(id) {
  if (id !== "generate") {
    const door = (path, name, description, art) => el("a", { class: "card", href: path === "edit" ? "#/video" : "#/reel/" + path },
      el("span", { class: "door-art " + art, "aria-hidden": "true", text: art === "paper" ? "Aa" : "" }),
      el("strong", { class: "title", text: name }), el("span", { class: "muted", text: description }));
    return [...header("Reels", "#/home"), el("div", { class: "scene-grid" },
      door("generate", "Generate", "Your words over moving pictures drawn by code", "night"),
      door("text", "Plain text", "One line at a time on paper", "paper"),
      door("edit", "Edit a video", "Cuts, captions and styles for a video you recorded", "recorded"))];
  }
  const key = "ink-scene-draft", draft = readDraft(key);
  const title = el("input", { class: "text", maxlength: 80, value: draft.title || "" });
  const text = el("textarea", { class: "poem", rows: 8, placeholder: "Paste a quote, tips, a story or a poem" });
  text.value = draft.text || "";
  const prompt = feelField(draft.feel), feel = prompt.querySelector("textarea");
  const error = el("p", { role: "alert" });
  const go = el("button", { class: "btn", text: "Plan the reel" });
  const account = accountField(draft.account);
  const values = () => ({ account: account.select.value || undefined, title: title.value, text: text.value, feel: feel.value });
  function remember() { sessionStorage.setItem(key, JSON.stringify(values())); }
  async function submit(event) {
    event.preventDefault();
    if (!text.value.trim()) { text.focus(); error.textContent = "Enter your text first."; return; }
    go.disabled = true;
    const snapshot = sessionStorage.getItem(key);
    try {
      const job = await api("/api/jobs", { json: { ...values(), content_type: SCENE } });
      if (snapshot === sessionStorage.getItem(key)) sessionStorage.removeItem(key);
      if (go.isConnected) location.hash = "#/job/" + enc(job.slug);
    } catch (err) { error.textContent = err.message; go.disabled = false; }
  }
  return [...header("Generate", "#/reel"), el("form", { class: "scene-grid", oninput: remember, onsubmit: submit },
    el("div", { class: "scene-stack" }, el("label", { class: "field" }, "Title (optional)", title),
      el("label", { class: "field" }, "Your text", text)),
    el("div", { class: "scene-stack" }, account.field, prompt, el("div", { class: "btns" },
      ["Rain on a window", "A sky full of stars", "Warm sunrise", "Big type"].map(example =>
        sceneButton(example, () => { feel.value = example; remember(); feel.focus(); }))), error, go))];
}

function scenePlayer(base) {
  const frame = el("iframe", { title: "Live reel preview", tabindex: -1 });
  const loaded = new Promise(resolve => frame.onload = resolve);
  frame.src = "/template/scene.html";
  const audio = new Audio();
  const play = sceneButton("Play", toggle);
  play.disabled = true;
  const bar = el("input", { type: "range", disabled: true, min: 0, step: 0.01, value: 0, "aria-label": "Reel position" });
  const clock = el("span"), warning = el("p", { role: "status" });
  const node = el("section", { class: "scene-stack" }, el("div", { class: "scene-frame" }, frame),
    el("div", { class: "row" }, play, bar, clock), warning);
  const size = new ResizeObserver(() => frame.style.transform = "scale(" + frame.parentElement.clientWidth / 1080 + ")");
  size.observe(frame.parentElement);
  let version = 0, timer, raf, origin, voiced, total, playing = false, ready = false;
  let autoplay = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  function pause() {
    playing = false;
    cancelAnimationFrame(raf);
    audio.pause();
    play.textContent = "Play";
  }
  function draw(time) {
    bar.value = Math.min(time, total);
    frame.contentWindow.seek(+bar.value);
    clock.textContent = (+bar.value).toFixed(1) + " / " + total.toFixed(1) + "s";
  }
  function tick() {
    const time = voiced ? audio.currentTime : (performance.now() - origin) / 1000;
    draw(time);
    if (time >= total || (voiced && audio.ended)) pause();
    else raf = requestAnimationFrame(tick);
  }
  function toggle() {
    if (playing) return pause();
    if (+bar.value >= total || audio.ended) draw(0);
    playing = true;
    play.textContent = "Pause";
    origin = performance.now() - bar.value * 1000;
    if (voiced) {
      audio.currentTime = +bar.value;
      audio.play().catch(() => { if (playing) { pause(); warning.textContent = "Could not play the recording."; } });
    }
    tick();
  }
  bar.oninput = () => { pause(); draw(+bar.value); };
  function update(json, rows) {
    const current = ++version;
    pause();
    play.disabled = bar.disabled = true;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const { film, voice } = await api(base + "/preview", { json });
        await loaded;
        if (current !== version) return;
        const long = await frame.contentWindow.start(film);
        if (current !== version) return;
        voiced = voice;
        if (voice && !audio.src) audio.src = base + "/voice?v=" + Date.now();
        total = bar.max = film.total;
        rows.forEach((row, i) => {
          row.textContent = ((film.lines[i + 1]?.at ?? total) - film.lines[i].at).toFixed(1) + "s";
        });
        warning.textContent = long.length ? "Too long to fit · " + long.map(i => i + 1).join(", ") : "";
        play.disabled = bar.disabled = false;
        draw(ready ? Math.min(+bar.value, total) : 0);
        ready = true;
        if (autoplay && !voice) toggle();  // sound needs a tap first
        autoplay = false;
      } catch (err) { if (current === version) warning.textContent = err.message; }
    }, 250);
  }
  return { node, update, pause, dispose() {
    version++;
    clearTimeout(timer);
    pause();
    size.disconnect();
    audio.removeAttribute("src");
  } };
}

function sceneVoice(scene, voices, send, speak, player, report, mark) {
  const controls = el("div", { class: "scene-stack" });
  const timer = el("output"), read = el("div", { class: "reading" });
  let stream, interval, disposed = false;
  function release() {
    clearInterval(interval);
    stream?.getTracks().forEach(track => track.stop());
  }
  async function record() {
    player.pause();
    try {
      controls.replaceChildren("Waiting for microphone…");
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (disposed) return release();
      const recorder = new MediaRecorder(stream), chunks = [];
      recorder.ondataavailable = e => chunks.push(e.data);
      recorder.onstop = () => {
        release();
        if (disposed) return;
        const blob = new Blob(chunks, { type: recorder.mimeType });
        controls.replaceChildren(timer, sceneButton("Use this", () => send(blob)), sceneButton("Record again", record));
      };
      read.replaceChildren(...Array.from(view.querySelectorAll(".scene-line textarea"), field => el("p", { text: field.value })));
      controls.replaceChildren(read, timer, sceneButton("Stop", () => recorder.stop()));
      recorder.start();
      mark();
      const start = Date.now();
      timer.textContent = "0s";
      interval = setInterval(() => timer.textContent = Math.floor((Date.now() - start) / 1000) + "s", 250);
    } catch {
      release();
      controls.replaceChildren(sceneButton("Record again", record));
      report("Open the studio over HTTPS or localhost, connect a microphone and allow microphone access. You can also choose a recording.");
    }
  }
  const file = el("input", { type: "file", accept: "audio/*,video/mp4", onchange: () => {
    if (file.files[0]) send(file.files[0]);
    file.value = "";
  } });
  controls.append(sceneButton("Record my voice", record));
  const speaker = voices.find(v => v.id === scene.speaker);
  const computer = voices.length ? el("div", { class: "scene-stack", role: "group", "aria-label": "Computer voice" },
    el("p", { class: "muted", text: "Or let a computer voice read it. Instagram asks for its AI label on these." }),
    el("div", { class: "btns" }, voices.map(v => {
      const button = sceneButton(v.name, () => speak(v.id));
      if (v === speaker) button.classList.add("on");
      button.setAttribute("aria-pressed", String(v === speaker));
      return button;
    })),
    voices.filter(v => !v.paid).map(v => el("p", { class: "muted",
      text: v.name + "’s licence is non-commercial: don’t use it on posts that earn money." }))) : null;
  const node = el("section", { class: "card" }, el("h2", { class: "title", text: "Voice" }),
    scene.voice && el("div", { class: "row" }, scene.voice.seconds.toFixed(1) + (speaker ? "s read by " + speaker.name : "s recorded"),
      sceneButton(speaker ? "Remove voice" : "Remove recording", () => send(null))),
    scene.voice?.poor && (speaker ? "Some words may not have been read clearly. Pick the voice again for a new reading."
      : "This recording doesn’t seem to match your text."),
    scene.speaker && !scene.voice && "The computer voice could not read this. Pick it again to retry, or shorten a long text.",
    speaker && scene.voice && el("p", { class: "muted", text: "Pick " + speaker.name + " again for a new reading." }),
    controls,
    el("label", { class: "field" }, "Choose a recording", file), computer);
  return { node, dispose() { disposed = true; release(); } };
}

async function sceneScreen(job, out, spelling, actions, title, caption, editing) {
  const base = "/api/jobs/" + enc(job.slug), link = "#/job/" + enc(job.slug);
  const scene = job.scene, result = !!job.video && !editing;
  const root = el("div", { class: "review scene-review" }, el("div", { class: "review-head" }, out));
  root.dispose = () => {};
  if (!scene?.lines?.length) {
    out[1].textContent = job.title;
    return [...out, ...spelling, el("p", { role: "alert", text: scene?.problem || "Plan unavailable." })];
  }
  let details;
  const error = el("p", { role: "alert" });
  const report = message => { error.textContent = message; };
  const save = sceneButton("Save changes", () => submit());
  save.hidden = true;
  function mark() {
    root.dataset.dirty = "true";
    save.hidden = false;
    root.querySelectorAll(".review-actions button, .review-spelling button").forEach(button => button.disabled = true);
  }
  root.oninput = e => { if (e.target.type !== "range") mark(); };
  const changes = {};
  function payload() {
    const json = {};
    if (title.value !== job.title) json.title = title.value;
    if (caption.value !== job.caption) json.caption = caption.value;
    if (Object.keys(changes).length) json.scene = changes;
    if (fields.some((field, i) => field.value !== scene.lines[i].text)) json.slides = fields.map(field => field.value);
    return json;
  }
  async function submit(next) {
    if (root.inert) return;
    root.inert = true;
    report("");
    try {
      const json = payload();
      if (next) report("Saving the plan…");
      let state = job;
      if (Object.keys(json).length) state = await api(base + "/changes", { json });
      if (next) {
        while (["queued", "running"].includes(state.state)) {
          report(busyLabel(state));
          await new Promise(resolve => setTimeout(resolve, 600));
          state = await api(base);
        }
        if (state.state === "error") throw new Error(state.progress?.error || "Could not save the plan.");
        await next();
      }
      root.dataset.dirty = "false";
      if (!root.isConnected) return;
      if (editing) location.hash = link;
      else render();
    } catch (err) { root.inert = false; report(err.message); }
  }
  const fields = [], times = [];
  if (result) {
    root.append(reelPlayer(base + "/video?v=" + enc(job.slide_rev), job.slides.length ?
      slideUrl("job", job.slug, job.slides[0], job.slide_rev) : undefined));
    details = el("div", { class: "scene-stack" }, el("div", { class: "review-actions" }, actions),
      el("a", { class: "btn secondary", href: link + "/plan", text: "Change the plan" }),
      el("div", { class: "review-spelling" }, spelling));
  } else {
    const menu = await api("/api/scenes");
    const player = scenePlayer(base);
    const prompt = feelField(scene.feel), feel = prompt.querySelector("textarea");
    const lines = {};
    function update() {
      mark();
      const json = payload();
      delete json.caption;
      player.update(json, times);
    }
    feel.oninput = () => { changes.feel = feel.value; };
    const again = sceneButton("Plan again", () => { changes.again = true; changes.feel = feel.value; submit(); });
    const rows = scene.lines.map((line, i) => {
      const number = i + 1;
      const words = el("div", { class: "scene-words" });
      const field = el("textarea", { class: "text", rows: 2, maxlength: 1200, "aria-label": "Edit line " + number });
      field.value = line.text;
      fields.push(field);
      const time = el("span", { class: "muted", text: line.seconds + "s" });
      times.push(time);
      const reset = sceneButton("Kept · Undo", () => { lines[i] = {}; changes.lines = lines; submit(); });
      reset.hidden = !line.kept;
      let strong = line.strong;
      function keep() {
        lines[i] = { scene: picture.value, move: move.value, strong };
        changes.lines = lines;
        reset.hidden = false;
        update();
      }
      function select(name, options, value) {
        return el("select", { class: "text", "aria-label": name + " for line " + number, onchange: keep },
          options.map(option => el("option", { value: option.id, text: option.name, selected: option.id === value })));
      }
      const picture = select("Scene", menu.scenes, line.scene), move = select("Movement", menu.moves, line.move);
      function stress() {
        words.replaceChildren(...(field.value.match(/\S+/g) || []).map((word, j) => {
          const button = sceneButton(word, () => {
            strong = strong === j ? null : j;
            Array.from(words.children).forEach((child, k) => child.setAttribute("aria-pressed", String(k === strong)));
            keep();
          });
          button.setAttribute("aria-pressed", String(j === strong));
          return button;
        }));
      }
      stress();
      field.oninput = () => { strong = null; stress(); keep(); };
      return { picture, keep, node: el("section", { class: "scene-line scene-stack" },
        el("div", { class: "row" }, "Line " + number, reset, time), words,
        el("details", {}, el("summary", { text: "Edit text" }), field), el("div", { class: "row" }, picture, move)) };
    });
    const pace = choice("Pace", (menu.paces || ["slow", "natural", "quick"]).map((id, i) =>
      [id, ["Slow", "Natural", "Quick"][i]]), scene.pace);
    pace.querySelectorAll("button").forEach(button => button.disabled = !!scene.voice);
    pace.onclick = event => {
      if (event.target.closest("button")) { changes.pace = pace.dataset.value; update(); }
    };
    const voice = sceneVoice(scene, menu.voices, body => submit(() => api(base + "/voice", body ? { method: "POST", body } : { method: "DELETE" })),
      id => submit(() => api(base + "/speak", { json: { voice: id } })),
      player, report, mark);
    root.dispose = () => { player.dispose(); voice.dispose(); };
    root.append(player.node);
    details = el("div", { class: "scene-stack" }, job.unsure.length ? el("div", { class: "review-spelling" }, spelling) : null, prompt, again, scene.loose ? "No scene matched closely. Choose a scene below." : null,
      scene.by === "rules" && job.has_model && "The model didn’t answer, so simple rules planned the reel.",
      el("h2", { class: "title", text: "Your plan" }), "Tap a word to stress it. Tap again to clear.",
      sceneButton("Use one scene for every line", () => rows.forEach(row => {
        row.picture.value = rows[0].picture.value;
        row.keep();
      })), ...rows.map(row => row.node), el("h2", { class: "title", text: "Pace" }),
      pace, scene.voice && "The voice sets the timing.", voice.node,
      el("p", { class: "muted", text: "Allow about 1½ seconds for each second of video." }),
      sceneButton("Make the reel", () => submit(() => api(base + "/make", { method: "POST" })), true),
      editing ? el("a", { href: link, text: "Back to the video" }) : null);
    player.update({}, times);
  }
  details.append(el("div", { class: "row" }, el("h2", { class: "title", text: "Caption" }), copyButton(() => caption.value)), caption,
    ...job.songs.length ? [el("section", { class: "review-songs" }, songsList(job.songs))] : [], error, save);
  root.append(details);
  return [root];
}
