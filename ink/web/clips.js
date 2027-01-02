"use strict";

function clipTime(seconds) {
  const t = Math.round(seconds);
  return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0");
}

// frame.crop adds the eased steps on the recording clock, including across cuts.
function cameraCenter(camera, time) {
  if (!camera.length) return 0.5;
  let i = camera.length - 1;
  while (i > 0 && camera[i][0] > time) i--;
  let center = camera[i][1];
  while (i > 0 && time < camera[i][0] + 0.7) {
    const [at, x] = camera[i];
    const step = x - camera[i - 1][1];
    i--;
    if (Math.abs(step) < 0.35 - Number.EPSILON) {
      const s = (time - at) / 0.7;
      center -= step * (1 - s * s * (3 - 2 * s));
    }
  }
  return center;
}

function clipPlayer(base, fps, onTime, autoplay = false) {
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
  const softness = el("p", { class: "muted", text: "This preview is softer than the finished video." });
  let film, framing, parts, total, index, raf, lastLine, lastWord, lastShow;
  play.disabled = bar.disabled = true;

  function draw(time, sourceTime = video.currentTime) {
    // Closer towards the upper middle (30% down), like the finished video.
    const zoom = parts[index].near ? "translateY(-20%) scale(1.12) translateY(20%)" : "";
    let transform = zoom;
    if (framing?.fill && framing.inset) {
      const [x, y, width, height] = framing.inset;
      const center = cameraCenter(framing.camera, sourceTime);
      const left = Math.max(0, Math.min(width - height, width * center - height / 2));
      // Translation is in frame shares after scaling.
      const dx = (0.5 - x - left - height / 2) / height;
      const dy = (0.5 - y - height / 2) / height;
      transform = zoom + " translate(" + dx * 100 + "%," + dy * 100 + "%) scale(" + 1 / height + ")";
    }
    video.style.transform = transform;
    bar.value = time;
    onTime(time);
    const show = film.shows.find(s => s.start <= time && time < s.end) || null;
    if (show !== lastShow && frame.contentWindow?.setShow) {
      lastShow = show;
      frame.contentWindow.setShow(film.style, show, show?.picture ? base + "/pictures/" + enc(show.picture) : "");
    }
    const label = clipTime(time) + " / " + clipTime(total);
    if (clock.textContent !== label) clock.textContent = label;
    if (show?.kind === "clip") frame.contentWindow?.playClip?.(time - show.start, !video.paused);
    const line = film.captions.find(c => c.times[0] <= time && time < c.end);
    const now = line && film.style === "punchy" ? line.times.findLastIndex(t => t <= time) : -1;
    if (line === lastLine && now === lastWord) return;
    if (frame.contentWindow?.setCaption) {
      frame.contentWindow.setCaption(film.style, line?.words || [], now, film.place);
      lastLine = line;
      lastWord = now;
    }
  }
  function seek(time) {
    index = parts.findIndex(p => time < p.until);
    if (index < 0) index = parts.length - 1;
    const part = parts[index];
    const sourceTime = Math.min(part.end - 1 / fps, part.start + (time - part.offset));
    if (video.readyState) video.currentTime = sourceTime;
    draw(time, sourceTime);
  }
  function pause() {
    cancelAnimationFrame(raf);
    video.pause();
    if (lastShow?.kind === "clip") frame.contentWindow?.playClip?.(+bar.value - lastShow.start, false);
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
    if (autoplay && !document.hidden) toggle();
  };
  video.onerror = () => { pause(); warning.textContent = "Could not load the video."; };
  frame.onload = () => {
    if (!film) return;
    lastShow = undefined;
    lastWord = null;
    seek(+bar.value);
  };
  frame.src = "/template/clip.html";
  video.src = base + "/source";
  function update(next, view) {
    const resume = !video.paused;
    pause();
    film = next;
    framing = view;
    if (view?.inset) node.append(softness);
    else softness.remove();
    // Offsets share the edited clock. Keep frame sums exact at the joins.
    let frames = 0, since = 0, near = false;
    parts = film.parts.map(([a, b]) => {
      const offset = frames / fps;
      if (film.zoom && frames - since >= 3 * fps) { // the same rule as _zooms in clip.py
        near = !near;
        since = frames;
      }
      frames += b - a;
      return { start: a / fps, end: b / fps, offset, until: frames / fps, near };
    });
    total = bar.max = frames / fps;
    lastShow = undefined; lastWord = null;
    seek(Math.min(+bar.value, total));
    if (resume && +bar.value < total) toggle();
  }
  function position() {
    pause();
    const part = parts[index];
    return Math.min(part.end - 1 / fps, part.start + (+bar.value - part.offset));
  }
  return { node, update, pause, position, time: () => +bar.value, jump(time) { pause(); seek(time); }, dispose() {
    pause();
    document.removeEventListener("visibilitychange", visibility);
    resize.disconnect();
    frame.onload = video.onerror = video.onloadedmetadata = null;
    video.removeAttribute("src");
    video.load();
  } };
}

// Which part of the recording becomes the reel. Suggested moments are shown by the words they open with.
function clipPart(clip, changes, preview, player, openClip) {
  const list = el("div", { class: "clip-parts", role: "group", "aria-label": "Part of the video" });
  let film;
  const start = sceneButton("Start here", () => set([player.position(), film.part[1]]));
  const end = sceneButton("End here", () => set([film.part[0], player.position()]));
  const node = el("section", { class: "clip-section clip-range" }, el("h2", { class: "title", text: "Which part?" }),
    clip.moments.length ? el("p", { class: "muted", text: "Post the whole talk, or pull out a moment that could stand on its own." }) : null,
    list, el("div", { class: "btns" }, start, end),
    el("p", { class: "muted", text: "Move the player, then press Start here or End here." + (clip.words.length ? " Or tap a word below." : "") }));
  function set(part) {
    changes.part = part;
    player.jump(0);
    preview();
  }
  function option(part, name, words) {
    const on = part ? !whole() && Math.abs(chosen()[0] - part[0]) < 0.02 && Math.abs(chosen()[1] - part[1]) < 0.02 : whole();
    const button = el("button", { class: "clip-part", type: "button", "aria-pressed": String(on), onclick: () => set(part) },
      el("strong", { text: name }), words ? el("span", { text: words }) : null);
    list.append(button);
    return on;
  }
  let saved = clip.whole ? null : clip.part;
  const chosen = () => "part" in changes ? changes.part : saved;
  const whole = () => !chosen();
  const create = sceneButton("Make this a clip", () => openClip(chosen()));
  if (openClip) node.append(create);
  function update(next) {
    film = next;
    create.hidden = whole();
    list.replaceChildren();
    let known = option(null, "All of it, " + clipTime(clip.original_seconds));
    for (const part of clip.moments) {
      const words = clip.words.filter(w => w.at >= part[0] && w.at < part[1]).slice(0, 14).map(w => w.text).join(" ");
      known = option(part, clipTime(part[0]) + ", " + clipTime(part[1] - part[0]) + " long", "“" + words + "…”") || known;
    }
    if (!known) option(chosen(), "Your part, " + clipTime(film.part[0]) + " to " + clipTime(film.part[1]));
  }
  return { node, update, set, part: () => film.part };
}

function clipShows(clip, changes, preview, player, base, signal) {
  const pictures = base + "/pictures";
  const chosen = () => changes.shows ?? clip.chosen;
  const ideas = el("div"), list = el("div"), where = el("p", { class: "muted" });
  const card = sceneButton("Add a card", () => open("card", player.position()));
  const picture = sceneButton("Add a picture", () => open("picture", player.position()));
  const dialog = el("dialog", { class: "clip-correction", "aria-labelledby": "show-title" });
  const node = el("section", { class: "clip-section clip-shows" },
    el("h2", { class: "title", text: "Cards and pictures" }),
    el("p", { class: "muted", text: "Show a full-screen card or picture for a few seconds while your voice goes on." }),
    ideas, where, el("div", { class: "btns" }, card, picture), list, dialog);
  let film, upload;
  let search;
  function cancel() {
    search?.abort();
    upload?.abort();
    dialog.close();
  }
  signal.addEventListener("abort", cancel);
  dialog.oncancel = cancel;

  function change(items) {
    changes.shows = items.sort((a, b) => a.at - b.at);
    render();
    preview();
  }
  function open(kind, at, item, initial = "") {
    player.pause();
    const title = (item ? "Edit " : "Add a ") + kind;
    const text = el("textarea", { class: "text", rows: 3, maxlength: 80, required: true });
    text.value = item?.text ?? initial;
    text.oninput = () => text.setCustomValidity("");
    const mark = el("input", { class: "text", maxlength: 3, value: item?.mark || "" });
    const file = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp", required: !item });
    const seconds = el("input", { class: "text", type: "number", min: 1, max: 8, step: 0.1,
      required: true, value: item?.seconds ?? 3 });
    const status = el("p", { role: "alert" });
    const apply = el("button", { class: "btn", text: item ? "Apply" : "Add" });
    let selected, query;
    const own = el("label", { class: "field" }, item ? "Choose another picture" : "Choose a picture", file);
    const words = el("input", { class: "text", maxlength: 100, "aria-label": "Search words", placeholder: "Search words" });
    const type = el("select", { "aria-label": "Look for" }, el("option", { value: "picture", text: "Pictures" }),
      el("option", { value: "clip", text: "Clips" }));
    const grid = el("div", { class: "stock-grid" });
    const more = sceneButton("More", () => find(query.page + 1));
    more.hidden = true;
    const go = sceneButton("Search", () => find(1));
    words.onkeydown = event => {
      if (event.key === "Enter") {
        event.preventDefault();
        go.click();
      }
    };
    const panel = el("div", { class: "stock-panel", hidden: true }, clip.stock ? [
      words, el("div", { class: "btns" }, type, go),
      el("p", { class: "muted" }, "Free from ", el("a", { href: "https://pixabay.com", target: "_blank", rel: "noopener", text: "Pixabay" }),
        ". Your search words go to Pixabay. Nothing else does."),
      el("div", { class: "stock-scroll" }, grid, more)
    ] : "To search free pictures, run “ink pixabay” on your laptop once, then restart “ink serve”.");
    function mode(stock) {
      if (upload && !upload.signal.aborted) return;
      search?.abort();
      own.hidden = file.disabled = stock;
      panel.hidden = !stock;
      dialog.classList.toggle("stock-open", stock);
      status.textContent = "";
      apply.disabled = stock && !selected;
      if (stock && clip.stock) words.focus();
    }
    async function find(page) {
      if (!words.value.trim()) {
        status.textContent = "Enter some search words.";
        return words.focus();
      }
      if (page === 1) {
        query = { kind: type.value, words: words.value.trim() };
        selected = null;
        grid.replaceChildren();
        more.hidden = true;
      }
      const request = search = new AbortController();
      go.disabled = more.disabled = apply.disabled = true;
      status.textContent = "Searching...";
      try {
        const result = await api("/api/stock/search", { json: { ...query, page }, signal: request.signal });
        if (request.signal.aborted) return;
        query.page = page;
        status.textContent = result.hits.length ? "" : "No matches. Try other words.";
        for (const hit of result.hits) {
          const button = sceneButton("", () => {
            selected = hit;
            for (const child of grid.children) child.setAttribute("aria-pressed", String(child === button));
            seconds.value = hit.kind === "clip" ? Math.min(3, hit.seconds) : 3;
            apply.disabled = go.disabled;
          });
          button.setAttribute("aria-pressed", "false");
          button.append(el("img", { src: hit.preview, alt: hit.alt, loading: "lazy", referrerpolicy: "no-referrer" }));
          if (hit.kind === "clip") button.append(el("small", { text: hit.seconds + " s" }));
          grid.append(button);
        }
        more.hidden = !result.more;
      } catch (err) {
        if (!request.signal.aborted) status.textContent = err.message;
      } finally {
        go.disabled = more.disabled = false;
        apply.disabled = !panel.hidden && !selected;
      }
    }
    dialog.classList.remove("stock-open");
    dialog.replaceChildren(el("form", { class: "scene-stack", onsubmit: submit },
      el("h2", { class: "title", id: "show-title", text: title }),
      kind === "card" ? [el("label", { class: "field" }, "Card text", text),
        el("label", { class: "field" }, "Number (optional)", mark)] :
        [el("div", { class: "btns" }, sceneButton("Your own", () => mode(false)),
          sceneButton("Search free ones", () => mode(true))), own, panel],
      el("label", { class: "field" }, "Seconds (1 to 8)", seconds), status,
      el("div", { class: "btns" }, sceneButton("Cancel", cancel), apply)));
    dialog.showModal();

    async function submit(event) {
      event.preventDefault();
      if (apply.disabled) return;
      const show = { kind, at, seconds: +seconds.value };
      if (kind === "card") {
        if (!text.value.trim()) {
          text.setCustomValidity("Add some words.");
          return text.reportValidity();
        }
        show.text = text.value.trim().replace(/\s+/g, " ");
        show.mark = mark.value.trim();
      } else if (!panel.hidden) {
        if (!selected || apply.disabled) return;
        const request = upload = new AbortController();
        const form = apply.form;
        const controls = [...form.querySelectorAll("input, select, button")].filter(c => c.textContent !== "Cancel" && !c.disabled);
        controls.forEach(c => c.disabled = true);
        status.textContent = "Downloading...";
        try {
          const { kind, id } = selected;
          const result = await api(base + "/stock", { json: { kind, id }, signal: request.signal });
          if (request.signal.aborted) return;
          show.kind = kind;
          show.picture = result.picture;
        } catch (err) {
          if (!request.signal.aborted) status.textContent = err.message;
          return;
        } finally {
          controls.forEach(c => c.disabled = false);
          if (upload === request) upload = null;
        }
      } else if (file.files.length) {
        show.kind = "picture";
        const image = file.files[0];
        if (image.size > 20000000 || !file.accept.split(",").includes(image.type)) {
          status.textContent = "Choose a JPEG, PNG or WebP up to 20 MB.";
          return;
        }
        const request = upload = new AbortController();
        apply.disabled = file.disabled = seconds.disabled = true;
        status.textContent = "Checking picture...";
        const url = URL.createObjectURL(image);
        try {
          const check = new Image();
          check.src = url;
          try { await check.decode(); }
          catch { throw new Error("This browser can't open that picture. Choose another."); }
          if (request.signal.aborted) return;
          status.textContent = "Uploading...";
          const result = await api(pictures, { method: "POST", body: image, signal: request.signal });
          if (request.signal.aborted) return;
          show.picture = result.picture;
        } catch (err) {
          if (!request.signal.aborted) status.textContent = err.message;
          return;
        } finally {
          URL.revokeObjectURL(url);
          apply.disabled = file.disabled = seconds.disabled = false;
          if (upload === request) upload = null;
        }
      } else show.picture = item.picture;
      dialog.close();
      change(item ? chosen().map(s => s === item ? show : s) : [...chosen(), show]);
    }
  }

  function render() {
    const items = chosen();
    const room = 30 - items.length;
    card.disabled = picture.disabled = !room;
    const unused = clip.ideas.filter(idea => idea.at >= film.part[0] && idea.at < film.part[1] && !items.some(s => s.kind === "card" && Math.abs(s.at - idea.at) < 0.0051));
    ideas.replaceChildren();
    if (unused.length && room) {
      const all = sceneButton("Add all", () => change([...items, ...unused]));
      all.disabled = unused.length > room;
      ideas.append(el("div", { class: "clip-show-row" },
        el("strong", { text: "You listed " + clip.ideas.length + " things. Show each one as a card?" }), all));
      for (const idea of unused) {
        ideas.append(el("div", { class: "clip-show-row" }, el("b", { text: idea.mark }),
          el("span", { text: idea.text }), sceneButton("Add", () => change([...items, idea]))));
      }
    }
    list.replaceChildren();
    // At a shared start only the last item survives, even for identical cards.
    const remaining = [...film.shows];
    for (const item of [...items].sort((a, b) => a.at - b.at).reverse()) {
      const index = remaining.findLastIndex(s => Math.abs(s.at - item.at) < 0.0051);
      const show = index < 0 ? null : remaining.splice(index, 1)[0];
      const cut = item.at < film.part[0] || item.at * clip.fps >= film.parts.at(-1)[1] - 0.5;
      const timing = show ? clipTime(show.start) + " for " + +(show.end - show.start).toFixed(2) + " s" :
        cut ? "This part of the video was cut." : "Another card or picture starts here.";
      const jump = sceneButton("", () => player.jump(show.start));
      jump.className = "clip-jump";
      jump.disabled = !show;
      jump.append(item.picture ? el(item.kind === "clip" ? "video" : "img", { muted: true, preload: "metadata", playsinline: true, src: pictures + "/" + enc(item.picture), alt: "Picture" }) :
        el("span", { text: [item.mark, item.text].filter(Boolean).join(" ") }), el("small", { text: timing }));
      list.prepend(el("div", { class: "clip-show-row" }, jump,
        sceneButton("Edit", () => open(item.kind, item.at, item)),
        sceneButton("Remove", () => change(items.filter(s => s !== item)))));
    }
    position(player.time());
  }
  function position(time) {
    const label = chosen().length >= 30 ? "You can add up to 30 cards and pictures." : "Add at " + clipTime(time);
    if (where.textContent !== label) where.textContent = label;
  }
  return { node, position, open, update(next) { film = next; render(); } };
}

function clipTranscript(clip, changes, preview, pause, shows, part) {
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
  function here(kind) {
    dialog.close();
    const words = [];
    for (let i = editing; i < buttons.length && words.length < 8; i++) {
      const text = buttons[i].classList.contains("omitted") ? "" : buttons[i].textContent;
      if (text) words.push(text);
      if (/[.!?]["')]*$/.test(text)) break;
    }
    shows.open(kind, clip.words[editing].at, null, words.join(" ").slice(0, 80));
  }
  const hereTools = el("div", { class: "btns" },
    sceneButton("Card here", () => here("card")), sceneButton("Picture here", () => here("picture")));
  const startHere = sceneButton("Start here", () => {
    dialog.close();
    part.set([Math.max(0, clip.words[editing].at - 0.1), part.part()[1]]);
  });
  const endHere = sceneButton("End here", () => {
    dialog.close();
    const next = clip.words[editing + 1];
    part.set([part.part()[0], next ? next.at - 0.05 : clip.original_seconds]);
  });
  dialog.querySelector("form").append(hereTools, el("div", { class: "btns" }, startHere, endHere));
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
    startHere.disabled = clip.words[editing].at + 1.2 > part.part()[1];
    endHere.disabled = clip.words[editing].at < part.part()[0] + 1;
    hereTools.hidden = (changes.shows ?? clip.chosen).length >= 30;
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
    const [from, to] = film.part;
    buttons.forEach((button, i) => button.classList.toggle("outside", clip.words[i].at + 0.05 < from || clip.words[i].at + 0.05 >= to));
    for (const cut of cuts) groups.get(cut.id).button.classList.toggle("outside", cut.end <= from || cut.start >= to);
    const count = cuts.filter(c => c.on && c.end > from && c.start < to).length;
    summary.textContent = count + (count === 1 ? " cut, " : " cuts, ") + clipTime(clip.original_seconds) + " becomes " + clipTime(film.seconds);
    tools.hidden = !cuts.length;
    hint.textContent = (cuts.length ? "Tap a cut to keep it or cut it again. " : "") + "Tap a word to fix its caption.";
  }
  const node = el("section", { class: "clip-section clip-transcript" }, el("h2", { class: "title", text: "Transcript" }),
    summary, tools, hint, flow, dialog);
  return { node, update };
}

function hasClipList(job) {
  return job.content_type === CLIP && !job.from && job.clip && !job.clip.problem &&
    (job.clip.only_clips || job.clip.moments.length || job.clip.original_seconds > 120);
}

async function clipList(job, back) {
  const base = "/api/jobs/" + enc(job.slug), url = base + "/clips";
  const whole = "#/job/" + enc(job.slug) + "/whole";
  const data = await api(url);
  const life = new AbortController(), signal = life.signal;
  const heading = el("h1", { class: "prompt" });
  const best = el("p", { class: "muted", text: "Best first" });
  const list = el("div", { class: "clip-rows" });
  const summary = el("summary");
  const skipped = el("details", {}, summary);
  const find = sceneButton("Find clips", () => send("/find", {}), true);
  const lengths = [["Any length", false], ["Over a minute", true]].map(([text, minute]) => {
    const button = sceneButton(text, () => { if (button.getAttribute("aria-pressed") !== "true") send("/find", { minute }); });
    button.setAttribute("aria-pressed", String(data.minute === minute));
    return button;
  });
  const length = el("div", { class: "clip-styles", role: "group", "aria-label": "Clip length" }, lengths);
  const make = sceneButton("", () => send("", { parts: kept, make: true }), true);
  const error = el("p", { role: "alert" });
  const bar = el("div", { class: "review-actions" }, error, make);
  const root = el("section", { class: "clip-screen clip-list" },
    el("div", { class: "clip-options" }, back,
      el("p", { class: "muted", text: job.title + " \u00b7 " + clipTime(data.original_seconds) }),
      heading, length, best, find,
      el("a", { class: "btn secondary", href: whole, text: "Add a clip yourself" }),
      job.clip.only_clips
        ? el("p", { class: "muted", text: "Recordings over 30 minutes can only be made into clips." })
        : el("a", { class: "back", href: whole, text: "Edit the whole video" })),
    list, skipped, bar);
  const rows = new Map();
  let kept, leaving = false, saving = false, revision = 0, player, active, pending;

  function close() {
    pending?.abort();
    player?.dispose();
    player = null;
    if (active) {
      active.watch.setAttribute("aria-expanded", "false");
      active.panel.replaceChildren();
      active = null;
    }
  }
  root.dispose = () => { life.abort(); close(); };

  async function play(row) {
    if (row === active) return close();
    close();
    active = row;
    row.watch.setAttribute("aria-expanded", "true");
    const { part } = row.clip;
    pending = new AbortController();
    const signal = pending.signal;
    row.panel.textContent = "Loading…";
    try {
      const { film, view } = await api(base + "/preview", { json: { clip: { part } }, signal });
      if (signal.aborted) return;
      player = clipPlayer(base, job.clip.fps, () => {}, true);
      player.update(film, view);
      const open = sceneButton("Open to change it", () => {
        if (row.clip.job) location.hash = "#/job/" + enc(row.clip.job);
        else send("", { parts: [part], make: false });
      });
      row.panel.replaceChildren(player.node, open);
    } catch (err) {
      if (!signal.aborted) { close(); toast(err.message); }
    }
  }

  // Only one write at a time. Ignore reads started before a choice was saved.
  async function send(path, json) {
    if (saving || leaving || signal.aborted) return;
    saving = true;
    revision++;
    error.textContent = "";
    root.setAttribute("aria-busy", "true");
    try {
      const result = await api(url + path, { json, signal });
      if (signal.aborted) return;
      if (path === "/find") {
        leaving = true;
        return render();
      }
      if (json.make === false) {
        leaving = true;
        location.hash = "#/job/" + enc(result.jobs[0]);
        return;
      }
      update(result);
      if (json.make) list.querySelector("a[href]:not([hidden])")?.focus(); // scrolls up to the progress
    } catch (err) {
      if (!signal.aborted) {
        error.textContent = err.message;
        bar.hidden = false;
      }
    } finally {
      saving = false;
      root.removeAttribute("aria-busy");
      if (refreshNeeded && !signal.aborted) root.refresh();
    }
  }
  let refreshNeeded = false;
  root.refresh = async () => {
    if (leaving || signal.aborted) return;
    if (saving) { refreshNeeded = true; return; }
    refreshNeeded = false;
    const read = ++revision;
    try {
      const result = await api(url, { signal });
      if (!signal.aborted && read === revision) update(result);
    } catch (err) {
      if (!signal.aborted && read === revision) toast(err.message);
    }
  };

  function newRow(clip) {
    const words = el("span");
    const info = el("small");
    const timestamp = el("small", { class:"clip-time" });
    const watch = el("button", { class: "clip-jump", type: "button", "aria-expanded": "false",
      onclick: () => {
        if (row.clip.made && row.clip.made.state !== "planned") location.hash = state.hash;
        else play(row);
      } },
      el("img", { loading: "lazy", alt: "", onerror: e => e.target.style.visibility = "hidden", src: base + "/still?at=" + (clip.part[0] + 1) }),
      el("span", {}, timestamp, words, info));
    const state = el("a", { class: "back", "aria-live": "polite" });
    const amount = el("div");
    const progress = el("div", { class: "bar" }, amount);
    function pick(value) {
      const { part, pick } = row.clip;
      send("/pick", { part, pick: pick === value ? null : value });
    }
    const keep = sceneButton("Keep", () => pick("keep"));
    const skip = sceneButton("Skip", () => pick("skip"));
    const buttons = el("div", { class: "btns" }, keep, skip);
    const panel = el("div", { class: "clip-inline" });
    const node = el("article", { class: "card" }, watch, panel, state, progress, buttons);
    const row = { node, watch, panel, state, amount, progress, buttons, keep, skip, words, info, timestamp };
    return row;
  }

  function update({ clips, clipping }) {
    const focus = document.activeElement;
    const count = clips.length;
    if (count) heading.replaceChildren(count + (count === 1 ? " clip " : " clips "), el("em", { text: "found" }));
    else heading.textContent = clipping ? (data.minute ? "No clips over a minute" : "No clips found") : "Find clips in this video";
    best.hidden = !count;
    find.hidden = clipping;
    length.hidden = !clipping;
    kept = [];
    let skippedCount = 0, previous = null;
    const seen = new Set();
    for (const clip of clips) {
      const key = JSON.stringify(clip.part);
      seen.add(key);
      if (!rows.has(key)) rows.set(key, newRow(clip));
      const row = rows.get(key);
      row.clip = clip;
      const { node, watch, words, info, keep, skip, buttons, state, progress, amount } = row;
      const { made, pick } = clip;
      const planned = made?.state === "planned";
      const done = made && !planned;
      const busy = ["queued", "running"].includes(made?.state);
      const selected = !done && pick === "keep";
      const hidden = !done && pick === "skip";
      if (selected) kept.push(clip.part);
      if (hidden) {
        skippedCount++;
        skipped.hidden = false; // before focus moves to it
      }
      words.textContent = "“" + (clip.opening || clipTime(clip.part[0])) + "”";
      row.timestamp.textContent = clipTime(clip.part[0]) + " – " + clipTime(clip.part[1]) + " · " + clipTime(clip.seconds) + " long";
      info.textContent = clip.why || "";
      node.classList.toggle("hl", selected);
      keep.setAttribute("aria-pressed", String(selected));
      skip.setAttribute("aria-pressed", String(hidden));
      buttons.hidden = !!done;
      state.hidden = !made;
      progress.hidden = !busy;
      if (made) {
        if (done && active === row) close();
        state.href = "#/job/" + enc(clip.job);
        let label = planned ? "Not made yet" : STATE_TEXT[made.state] || made.state;
        if (busy) {
          const value = percent({ ...made, content_type: CLIP });
          label = busyLabel(made) + (made.state === "running" ? " " + value + "%" : "");
          amount.style.width = value + "%";
        }
        if (state.textContent !== label) state.textContent = label;
      }
      const group = hidden ? skipped : list;
      if (node.parentNode !== group) {
        if (active === row) close();
        if (hidden) group.append(node);
        else group.insertBefore(node, previous ? previous.nextSibling : list.firstChild);
      }
      if (!hidden) previous = node;
      if (buttons.contains(focus) && (done || !node.contains(document.activeElement))) {
        (done ? state : hidden ? summary : keep).focus({ preventScroll: true });
      }
    }
    for (const [key, row] of rows) {
      if (seen.has(key)) continue;
      if (active === row) close();
      row.node.remove();
      rows.delete(key);
    }
    skipped.hidden = !skippedCount;
    summary.textContent = "Skipped (" + skippedCount + ")";
    make.hidden = !kept.length;
    make.disabled = kept.length > 20;
    make.textContent = kept.length > 20 ? "Keep up to 20 clips" : "Make " + kept.length + (kept.length === 1 ? " clip" : " clips");
    bar.hidden = !kept.length && !error.textContent;
  }
  update(data);
  return [root];
}

function clipWriting(clip) {
  if (!clip?.words?.length) return "";
  // Use the caption renderer's frame boundaries even when captions are off.
  let i = 0;
  const kept = [];
  for (const word of clip.words) {
    // Python rounds an exact half frame to the even neighbor.
    const at = (word.at + 0.05) * clip.fps;
    const frame = at % 2 === 0.5 ? Math.floor(at) : Math.round(at);
    while (i < clip.parts.length && frame >= clip.parts[i][1]) i++;
    if (i === clip.parts.length) break;
    if (frame >= clip.parts[i][0] && word.text) kept.push(word.text);
  }
  return kept.join(" ");
}

// Claude or Codex edits the video, then changes its edit when asked. ask(who, text, model) saves and sends the request.
function clipEditor(clip, ask, drop, signal) {
  const edit = clip.edit;
  const node = el("section", { class: "clip-section clip-editor", hidden: true });
  const text = el("textarea", { class: "text", rows: 3, maxlength: 1000,
    placeholder: edit ? "Make the opening stronger, and keep me on screen for the last line" : "Calm and warm. Draw the three steps as I say them." });
  api("/api/editors", { signal }).then(({ editors, longest }) => {
    if (!editors.length && !edit) return;
    const order = [edit?.by, localStorage.getItem("ink-preferred-editor"), localStorage.getItem("ink-editor")];
    let who = order.find(id => editors.some(e => e.id === id)) || editors[0]?.id;
    const go = sceneButton("", () => {
      if (edit && !text.value.trim()) return text.focus();
      localStorage.setItem("ink-editor", who);
      if (model) localStorage.setItem("ink-editor-model-" + who, model);
      ask(who, text.value.trim(), model);
    }, !edit);
    if (edit) go.className = "btn secondary";
    const goes = el("p", { class: "muted" });
    const menu = el("div", { class: "clip-styles", role: "group", "aria-label": "Editor" });
    let model = "";
    const sizes = el("div", { class: "clip-styles", role: "group", "aria-label": "Model" });
    const about = el("p", { class: "muted" });
    function size(one) {
      model = one?.id || "";
      for (const button of sizes.children) button.setAttribute("aria-pressed", String(button.value === model));
      about.textContent = one?.about || "";
      about.hidden = sizes.hidden = !one;
    }
    function choose(id) {
      who = id;
      const { models = [], model: usual } = editors.find(e => e.id === id);
      sizes.replaceChildren(...models.map(one => {
        const button = sceneButton(one.name, () => size(one));
        button.value = one.id;
        return button;
      }));
      const wanted = [edit?.by === id && edit.model, localStorage.getItem("ink-editor-model-" + id), usual];
      size(wanted.map(name => models.find(m => m.id === name)).find(Boolean));
      for (const button of menu.children) button.setAttribute("aria-pressed", String(button.value === id));
      go.textContent = edit ? "Ask " + EDITORS[id] + " to change it" : "Edit with " + EDITORS[id];
      goes.textContent = "The words you say and some still pictures go to " + EDITORS[id] +
        ". The video and its sound stay on your laptop. It takes " + (id === "claude" ? "about 10" : "several") + " minutes.";
    }
    for (const one of editors) {
      const button = sceneButton(one.name, () => choose(one.id));
      button.value = one.id;
      menu.append(button);
    }
    if (who) choose(who);
    const long = clip.seconds > longest + 5;
    node.append(el("h2", { class: "title", text: edit ? "Edited by " + EDITORS[edit.by] : "Have it edited for you" }));
    if (edit) {
      node.append(el("p", { text: edit.say }));
      if (edit.unsaid.length) node.append(el("p", { class: "muted", text: "Words on screen that you did not say: " + edit.unsaid.join(", ") }));
    } else node.append(el("p", { class: "muted", text: "Cuts, a look of its own, and moving graphics drawn for what you say." }));
    if (long) node.append(el("p", { class: "muted", text: "This works on up to " + longest / 60 + " minutes. Choose a shorter part first." }));
    else if (who) node.append(el("label", { class: "field" }, edit ? "What should change?" : "What do you want? (optional)", text),
      editors.length > 1 ? menu : null, sizes, about, goes, go);
    if (edit && drop) node.append(sceneButton("Go back to the simple edit", drop));
    node.hidden = false;
  }).catch(err => { if (!signal.aborted) toast(err.message); });
  return node;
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
  const recording = hasClipList(job);
  const videoLink = recording ? link + "/whole" : link;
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
  // then(): what follows once the changes are saved, instead of making the video.
  async function submit(make = false, then) {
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
        if (then) await then();
        else if (state.state === "planned") await api(base + "/make", { method: "POST", signal });
        else if (!state.video || state.state === "error") throw new Error(state.progress?.error || "Could not save the edit.");
      }
      if (signal.aborted) return;
      root.dataset.dirty = "false";
      if (editing) location.hash = videoLink;
      else render();
    } catch (err) {
      root.inert = false;
      message.textContent = err.message;
      mark();
    }
  }

  const editor = clip.only_clips ? null : clipEditor(clip,
    (who, text, model) => submit(true, () => api(base + "/edit", { json: { who, text, model } })),
    () => submit(true, () => api(base + "/edit", { method: "DELETE" })), signal);

  async function openClip(chosen) {
    if (root.inert) return;
    const { clip: edits = {}, ...rest } = payload();
    if (Object.keys({ ...edits, ...rest }).some(key => key !== "part")) {
      message.textContent = "Save your changes first, so the clip gets them too.";
      return;
    }
    root.inert = true;
    root.dataset.dirty = "true";
    player.pause();
    try {
      const { jobs } = await api(base + "/clips", { json: { parts: [chosen], make: false }, signal });
      if (signal.aborted) return;
      root.dataset.dirty = "false";
      location.hash = "#/job/" + enc(jobs[0]);
    } catch (err) {
      root.inert = false;
      mark();
      message.textContent = err.message;
    }
  }

  if (clip.only_clips) {
    out[1].textContent = job.title;
    player = clipPlayer(base, clip.fps, () => {});
    player.update(clip, clip.view);
    let [from, to] = clip.part;
    const start = sceneButton("Start here", () => { from = player.position(); updateRange(); });
    const end = sceneButton("End here", () => { to = player.position(); updateRange(); });
    const range = el("p", { class: "muted", role: "status" });
    const create = sceneButton("Make this a clip", () => openClip([from, to]), true);
    function updateRange() {
      create.disabled = to - from < 1 || to - from > 1800;
      range.textContent = clipTime(from) + " to " + clipTime(to) +
        (create.disabled ? ". Choose between 1 second and 30 minutes." : "");
    }
    updateRange();
    root.append(player.node);
    details.replaceChildren(el("div", { class: "btns" }, start, end), range, create, message);
  } else if (job.video && !editing && job.state !== "planned") {
    root.append(reelPlayer(base + "/video?v=" + enc(job.slide_rev), job.slides.length ?
      slideUrl("job", job.slug, job.slides[0], job.slide_rev) : undefined));
    details.append(el("div", { class: "review-actions" }, actions), editor,
      el("a", { class: "btn secondary", href: link + "/plan", text: "Change the edit" }));
  } else {
    const map = el("div", { class: "cut-map" });
    player = clipPlayer(base, clip.fps, time => {
      shows.position(time);
      map.style.setProperty("--position", time / (+player.node.querySelector("input").max || 1) * 100 + "%");
    });
    player.node.append(map);
    const shows = clipShows(clip, changes, preview, player, base, signal);
    root.append(player.node);
    const part = clipPart(clip, changes, preview, player, recording && openClip);
    const transcript = clipTranscript(clip, changes, preview, player.pause, shows, part);
    let fill;
    if (clip.view?.inset) {
      fill = sceneButton("Fill the screen and follow the speaker", () => {
        changes.fill = !(changes.fill ?? clip.view.fill);
        fill.setAttribute("aria-checked", String(changes.fill));
        preview();
      });
      fill.setAttribute("role", "switch");
      fill.setAttribute("aria-checked", String(clip.view.fill));
    }
    const high = sceneButton("Captions at the top", () => {
      changes.place = (changes.place ?? clip.place) === "high" ? "low" : "high";
      high.setAttribute("aria-checked", String(changes.place === "high"));
      preview();
    });
    high.setAttribute("role", "switch");
    high.setAttribute("aria-checked", String(clip.place === "high"));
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

    function display(film, view) {
      player.update(film, view);
      const seconds = film.parts.reduce((sum, [a,b]) => sum + b - a, 0) / clip.fps;
      map.replaceChildren();
      function lane(name, spans) {
        if (!spans.length || !seconds) return;
        const strip = el("div", { class: "cut-strip" });
        for (const [start, end, label] of spans) {
          const text = name + " · " + clipTime(start) + " · " + label;
          strip.append(el("button", { type: "button", title: text, "aria-label": text, text: label,
            style: "left:" + start / seconds * 100 + "%;width:" + (end - start) / seconds * 100 + "%",
            onclick: () => player.jump(start) }));
        }
        map.append(el("span", { text: name }), strip);
      }
      let cursor = 0;
      lane("Cuts", film.parts.map(([a,b], index) => {
        const start = cursor / clip.fps;
        cursor += b - a;
        return [start, cursor / clip.fps, String(index + 1)];
      }));
      lane("Captions", film.captions.map(c => [c.times[0], c.end, c.words.join(" ")]));
      lane("Overlays", film.shows.map(s => [s.start, s.end, s.kind]));
      if (fill && view) fill.setAttribute("aria-checked", String(view.fill));
      part.update(film);
      shows.update(film);
      high.hidden = !film.captions.length;
      transcript.update(film);
    }
    async function preview() {
      mark();
      pending?.abort();
      pending = new AbortController();
      const signal = pending.signal;
      message.textContent = "";
      try {
        const { film, view } = await api(base + "/preview", { json: { clip: changes }, signal });
        if (!signal.aborted) display(film, view);
      } catch (err) { if (!signal.aborted) message.textContent = err.message; }
    }
    display(clip, clip.view);
    if (clip.edit) details.append(el("p", { class: "muted", text: "This preview shows the cuts and captions. The graphics and the look appear in the finished video." }));
    details.append(editor, part.node, el("section", { class: "clip-section clip-look" },
      el("div", { class: "row" }, el("h2", { class: "title", text: "Style" }), clip.words.length ? toggle : null),
      fill, menu, about, el("p", { class: "muted", text: "Suggested because " + clip.why + "." }),
      el("div", { class: "row" }, high)), shows.node, transcript.node);
    if (editing && job.video) details.append(el("a", { class: "back", href: videoLink, text: "Back to the video" }));
    save.className = "btn secondary";
    footer.append(sceneButton("Make the reel", () => submit(true), true));
  }
  if (!clip.only_clips) details.append(el("div", { class: "row" }, el("h2", { class: "title", text: "Post caption" }), copyButton(() => caption.value)),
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
