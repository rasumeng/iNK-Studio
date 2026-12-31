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

async function postControls(item, history) {
  const [state, all] = await Promise.all([api("/api/buffer"), history || api("/api/sends")]);
  const sent = all[item.id] || [];
  const out = history ? [] : [el("h2", { class: "label", text: "Post" })];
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

async function postScreen(selected) {
  const [items, all] = await Promise.all([api("/api/vault"), api("/api/sends")]);
  const waiting = items.filter(i => !i.posted && !all[i.id]?.length);
  const sent = items.filter(i => all[i.id]?.length);
  const current = waiting.find(i => i.id === selected) || waiting[0];
  function row(item, history = false) {
    const active = current === item;
    const label = isCard(item) ? "Quote card" : isReel(item) ? "Reel" : "Carousel";
    return el("a", { class: "publish-row", href: "#/" + (history ? "vault/" : "post/") + enc(item.id),
      "aria-current": active ? "true" : null },
      item.cover && el("img", { alt: "", loading: "lazy",
        src: slideUrl("vault", item.id, item.cover, item.approved_at), onerror: e => e.target.remove() }),
      el("div", {}, el("strong", { text: item.title }),
        !history && el("div", { class: "small", text: label }),
        !history && el("div", { class: "good", text: "Ready to post" })),
      history ? el("div", { class: "delivery" }, all[item.id].map(send =>
        el("div", { text: sendLine(send) })))
        : el("span", { "aria-hidden": "true", text: active ? "\u2713" : "\u203a" }));
  }
  const panel = el("section", { class: "send-panel" });
  if (current) {
    panel.append(el("h2", {}, "Send ", current.title),
      el("a", { href: "#/vault/" + enc(current.id) }, "Review post"));
    try {
      const item = await api("/api/vault/" + enc(current.id));
      panel.append(...await postControls(item, all));
    } catch (error) {
      if (error instanceof NotPaired) throw error;
      panel.append(el("p", { role: "alert", text: error.message }), byHand());
    }
  } else {
    const state = await api("/api/buffer");
    panel.append(el("h2", {}, "Posting accounts"),
      ...(state.key ? state.channels : []).map(channel => el("div", {
        text: [SERVICE[channel.service] || channel.service, channel.name, channel.ready ? "Connected" : "Reconnect"].join(" - "),
      })),
      el("p", { class: "muted", text: state.error || (!state.key ? "Buffer is not connected."
        : !state.channels.length ? "Connect TikTok or Instagram on buffer.com." : "") }),
      el("a", { href: "#/settings" }, "Manage Buffer connections"), byHand());
  }
  return [el("section", { class: "publish" },
    el("div", { class: "v-head" }, el("h1", {}, "Publish ", el("em", {}, "posts")),
      el("a", { class: "btn secondary", href: "#/settings" }, "Connections")),
    el("div", { class: "publish-body" },
      el("section", { class: "waiting" }, el("h2", {}, "Ready to ", el("em", {}, "post")),
        waiting.length ? waiting.map(item => row(item)) :
          el("p", { class: "muted" }, "Approve a post and it shows up here. ", el("a", { href: "#/library" }, "Open Library"))),
      panel),
    !!sent.length && el("section", { class: "history" },
      el("h2", {}, "Scheduled & ", el("em", {}, "sent")), sent.map(item => row(item, true))))];
}

async function bufferSettings() {
  const state = await api("/api/buffer");
  const key = el("input", { class: "text", id: "buffer-key", "aria-label": "Buffer API key", type: "password", autocomplete: "off", spellcheck: "false",
    placeholder: state.key ? "Saved. Paste a new one to replace it" : "Paste your Buffer API key" });
  const save = el("button", { class: "btn secondary", type: "submit", text: "Save key" });
  const store = value => act(save, async () => {
    await api("/api/buffer/key", { json: { key: value } });
    toast(value ? "Buffer connected" : "Key removed");
    render(true);
  });
  return [
    el("h2", { class: "label", text: "Connections" }),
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
