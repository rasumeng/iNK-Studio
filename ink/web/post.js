// Sending approved posts to TikTok and Instagram through Buffer. Nothing is sent until the author presses Send.

const SERVICE = { tiktok: "TikTok", instagram: "Instagram" };

function whenText(iso) {
  return new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function sendLine(send) {
  const where = SERVICE[send.service] || send.service;
  if (send.unsure) return `${where}: Buffer did not answer on ${whenText(send.at)}. Check buffer.com.`;
  if (send.remind) return `${where}: your phone will remind you${send.due ? " " + whenText(send.due) : ""}`;
  if (send.due) return `${where}: ${new Date(send.due) > new Date() ? "scheduled for" : "set for"} ${whenText(send.due)}`;
  return `${where}: ${send.when === "queue" ? "added to the queue" : "sent"} ${whenText(send.at)}`;
}

function tick(text, checked) {
  const box = el("input", { type: "checkbox" });
  box.checked = !!checked;
  return [el("label", { class: "tick" }, box, el("span", { text })), box];
}

function byHand() {
  return el("p", { class: "muted" }, "By hand: save the file, copy the caption, then open ",
    el("a", { href: "https://www.tiktok.com/tiktokstudio/upload", target: "_blank", rel: "noreferrer", text: "TikTok’s upload page" }), " or ",
    el("a", { href: "https://www.instagram.com/", target: "_blank", rel: "noreferrer", text: "Instagram" }), ".");
}

async function postControls(item) {
  const [state, all] = await Promise.all([api("/api/buffer"), api("/api/sends")]);
  const sent = all[item.id] || [];
  const out = [el("h2", { class: "label", text: "Post" })];
  if (sent.length) out.push(el("div", { class: "card" }, sent.map(s => el("div", { class: "small", text: sendLine(s) }))));
  if (!state.key) {
    out.push(el("a", { class: "btn secondary", href: "#/settings", text: "Connect Buffer to post from here" }), byHand());
    return out;
  }
  const ready = state.channels.filter(c => c.ready);
  if (state.error || !ready.length) {
    out.push(el("p", { class: "warn", text: state.error || "Connect TikTok or Instagram on buffer.com, then come back." }), byHand());
    return out;
  }
  const accounts = ready.map(c => {
    const [row, box] = tick(`${SERVICE[c.service]} · ${c.name}`, ready.length === 1);
    return { channel: c, row, box };
  });
  const when = choice("When", [["now", "Now"], ["queue", "Next free slot"], ["at", "At a time"]], "now");
  const due = el("input", { class: "text", type: "datetime-local", "aria-label": "Time to post", hidden: true });
  when.addEventListener("click", () => { due.hidden = when.dataset.value !== "at"; });
  const [remindRow, remind] = tick("Remind my phone instead, so I can add music in the app");
  const [aiRow, ai] = tick("Label it as made with AI", item.voice === "computer");
  const [paidRow, paid] = tick("Paid partnership (TikTok)");
  const send = el("button", { class: "btn", type: "button", text: "Send", onclick: () => act(send, async () => {
    const picked = accounts.filter(a => a.box.checked).map(a => a.channel);
    if (!picked.length) throw new Error("Tick an account first");
    if (when.dataset.value === "at" && !due.value) throw new Error("Pick the time first");
    const again = picked.some(c => sent.some(s => s.channel === c.id));
    if (again && !confirm("This was already sent to that account. Post it a second time?")) { send.disabled = false; return; }
    send.textContent = "Sending…";
    try {
      for (const c of picked) {
        await api(`/api/vault/${enc(item.id)}/send`, { json: { channel: c.id, when: when.dataset.value,
          due: due.value ? new Date(due.value).toISOString() : null, remind: remind.checked, ai: ai.checked,
          paid: paid.checked, again } });
      }
      toast("Sent to Buffer");
    } finally {
      send.textContent = "Send";
      render(true);
    }
  }) });
  out.push(el("div", { class: "types" }, accounts.map(a => a.row), when, due, remindRow, aiRow,
    ready.some(c => c.service === "tiktok") ? paidRow : null, send), byHand());
  return out;
}

async function postScreen() {
  const [items, all] = await Promise.all([api("/api/vault"), api("/api/sends")]);
  const row = (item, lines) => el("a", { class: "type", href: `#/vault/${enc(item.id)}` },
    el("span", { class: "t" }, el("span", { class: "title", text: item.title }),
      lines.map(text => el("span", { class: "small", text }))),
    el("span", { "aria-hidden": "true", text: "›" }));
  const waiting = items.filter(i => !i.posted && !all[i.id]);
  const sent = items.filter(i => all[i.id]);
  return [
    ...header("Post"),
    el("h2", { class: "label", text: "Ready to post" }),
    waiting.length ? el("div", { class: "types" }, waiting.map(i => row(i, [])))
      : el("p", { class: "muted", text: "Approve a post and it shows up here." }),
    sent.length ? el("h2", { class: "label", text: "Scheduled and sent" }) : null,
    sent.length ? el("div", { class: "types" }, sent.map(i => row(i, all[i.id].map(sendLine)))) : null,
  ];
}

async function bufferSettings() {
  const state = await api("/api/buffer");
  const key = el("input", { class: "text", id: "buffer-key", type: "password", autocomplete: "off", spellcheck: "false",
    placeholder: state.key ? "Saved. Paste a new one to replace it" : "Paste your Buffer API key" });
  const save = el("button", { class: "btn secondary", type: "submit", text: "Save key" });
  const store = value => act(save, async () => {
    await api("/api/buffer/key", { json: { key: value } });
    toast(value ? "Buffer connected" : "Key removed");
    render(true);
  });
  return [
    el("h2", { class: "label", text: "Posting through Buffer" }),
    state.error ? el("p", { class: "warn", text: state.error }) : null,
    state.channels.length ? el("div", { class: "card" }, state.channels.map(c =>
      el("div", { class: "small", text: `${SERVICE[c.service]} · ${c.name}${c.ready ? "" : " (reconnect on buffer.com)"}` }))) : null,
    el("p", { class: "muted" }, "Make a free account on ",
      el("a", { href: "https://buffer.com", target: "_blank", rel: "noreferrer", text: "buffer.com" }),
      ", connect TikTok or Instagram there, then create an API key in its settings. The key stays on your laptop."),
    el("form", { class: "types", onsubmit: e => { e.preventDefault(); if (key.value.trim()) store(key.value.trim()); } }, key, save),
    state.key ? el("button", { class: "btn secondary danger", type: "button", text: "Remove key",
      onclick: () => confirm("Stop posting through Buffer?") && store("") }) : null,
  ];
}
