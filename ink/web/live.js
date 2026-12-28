"use strict";

function liveScreen() {
  const life = new AbortController();
  const { signal } = life;
  const label = el("p", { class: "muted", text: "Checking OBS…" });
  const clock = el("div", { class: "live-clock", "aria-live": "off" });
  const feedback = el("p", { role: "status" });
  const error = el("p", { role: "alert" });
  const marks = el("ol", { "aria-label": "Marked moments" });
  const controls = [];
  function action(text, path, style = "secondary") {
    const button = el("button", { class: "btn " + style, text, onclick: () => send(path) });
    controls.push(button);
    return button;
  }
  const start = action("Start recording", "start", "");
  const mark = action("Mark that moment", "mark", "live-mark");
  const undo = action("Take back the last one", "unmark");
  const stop = el("button", { class: "btn secondary", text: "Stop and find clips", onclick: () => confirmStop(true) });
  const cancel = el("button", { class: "btn secondary", text: "Keep recording", onclick: () => confirmStop(false) });
  const question = el("div", { class: "scene-stack", hidden: true },
    el("strong", {}, "Stop recording in OBS now?"), cancel, action("Yes, stop and find clips", "finish", ""));
  const active = el("div", { class: "scene-stack", hidden: true }, clock, mark);
  const end = el("div", { class: "scene-stack", hidden: true }, stop, question);
  const stopped = el("div", { class: "scene-stack", hidden: true },
    action("Find clips", "finish", ""), action("Leave it", "forget"));
  const history = el("section", { class: "scene-stack", hidden: true }, el("h2", {}, "Moments"), marks, undo);
  const panel = el("div", { class: "clip-screen scene-stack live-panel" },
    label, start, active, feedback, error, history, end, stopped);
  let state, seconds = 0, sampled = 0, previous = [], pending, poll, interval, lock, acquiring = false;
  let queuedMark = false;

  function confirmStop(open) {
    question.hidden = !open;
    stop.hidden = open;
    (open ? cancel : stop).focus();
    if (open) question.scrollIntoView({ block: "center" }); // the menu hid the second button on a phone
  }
  function tick() {
    const elapsed = state === "recording" ? (performance.now() - sampled) / 1000 : 0;
    const time = clipTime(Math.floor(seconds + elapsed));
    if (clock.textContent !== time) clock.textContent = time;
  }
  async function wake() {
    const needed = () => !signal.aborted && !document.hidden && state === "recording";
    if (!needed()) {
      lock?.release().catch(() => {});
      lock = null;
    } else if (navigator.wakeLock && !lock && !acquiring) {
      acquiring = true;
      try {
        const handle = await navigator.wakeLock.request("screen");
        if (!needed()) await handle.release();
        else {
          lock = handle;
          handle.addEventListener("release", () => { if (lock === handle) lock = null; });
        }
      } catch { /* Power saving mode can deny a screen lock. */ }
      finally { acquiring = false; }
    }
  }
  function draw(data) {
    if (state !== data.state) {
      feedback.textContent = "";
      question.hidden = true;
      stop.hidden = false;
    }
    state = data.state;
    seconds = data.seconds;
    sampled = performance.now();
    const running = state === "recording" || state === "paused";
    const message = { ready: "You can also press Record in OBS on your laptop.",
      recording: "Recording", paused: "Paused", stopped: "Recording stopped in OBS." }[state] || data.problem;
    if (label.textContent !== message) label.textContent = message;
    label.className = data.problem ? "" : "muted";
    start.hidden = state !== "ready";
    active.hidden = end.hidden = !running;
    stopped.hidden = state !== "stopped";
    history.hidden = !running && stopped.hidden;
    undo.hidden = !running || !data.marks.length;
    if (previous.length !== data.marks.length || previous.some((time, i) => time !== data.marks[i])) {
      previous = data.marks;
      marks.replaceChildren(...previous.slice().reverse().map(time => el("li", { text: clipTime(time) })));
    }
    tick();
    wake();
  }
  async function send(path, queued = false) {
    if (signal.aborted || mark.disabled) return;
    if (path === "mark") {
      mark.disabled = true;
      if (!queued) navigator.vibrate?.(35);
      if (pending) {
        queuedMark = true;
        return;
      }
    } else if (pending) return;
    poll?.abort();
    error.textContent = "";
    feedback.textContent = "";
    if (path !== "mark") {
      pending = path;
      for (const button of controls) if (button !== mark) button.disabled = true;
      stop.disabled = cancel.disabled = true;
      feedback.textContent = path === "finish" ? "Finding clips… This can take up to 15 seconds." : "Working…";
    }
    try {
      const data = await api("/api/live/" + path, { json: {} });
      if (signal.aborted) return;
      if (path === "finish") {
        queuedMark = false;
        location.hash = "#/job/" + enc(data.slug);
        return;
      }
      draw(data);
      feedback.textContent = path === "mark" && previous.length ? "Marked at " + clipTime(previous.at(-1))
        : path === "unmark" ? "Last mark removed." : "";
    } catch (err) {
      feedback.textContent = "";
      error.textContent = err.message || "Pair this device again.";
    } finally {
      pending = null;
      for (const button of controls) button.disabled = false;
      stop.disabled = cancel.disabled = false;
      if (queuedMark) {
        queuedMark = false;
        if (!active.hidden) send("mark", true);
      }
    }
  }
  async function refresh() {
    if (signal.aborted || document.hidden || pending || mark.disabled || poll) return;
    const request = poll = new AbortController();
    try {
      const data = await api("/api/live", { signal: request.signal });
      if (!request.signal.aborted) draw(data);
    } catch (err) {
      if (!request.signal.aborted) label.textContent = err.message || "Pair this device again.";
    } finally {
      if (poll === request) poll = null;
    }
  }
  function visibility() {
    clearInterval(interval);
    poll?.abort();
    poll = null;
    wake();
    if (document.hidden || signal.aborted) return;
    refresh();
    interval = setInterval(refresh, 2000);
  }
  document.addEventListener("visibilitychange", visibility, { signal });
  const timer = setInterval(tick, 200);
  panel.dispose = () => {
    life.abort();
    clearInterval(timer);
    visibility();
  };
  visibility();
  return [...header("Live with OBS", "#/words"), panel];
}
