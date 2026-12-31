"use strict";

// Keep one navigation tree and one set of controls when rotating the device.
const phoneLayout = matchMedia("(max-width: 719px)");
const studioTabs = document.querySelector(".top .tabs");
const settingsLink = studioTabs.querySelector('[data-tab="settings"]');
const createLink = studioTabs.querySelector('[data-tab="words"]');
function positionStudioTabs() {
  const phone = phoneLayout.matches;
  createLink.href = "#/studio";
  createLink.lastChild.textContent = phone ? "New" : "Create";
  studioTabs.querySelector('[data-tab="videos"]').lastChild.textContent = phone ? "Media" : "Videos";
  studioTabs.querySelector('[data-tab="library"]').lastChild.textContent = phone ? "Projects" : "Library";
  const destination = phone ? document.querySelector(".top-right") : studioTabs;
  if (settingsLink.parentElement !== destination) destination.append(settingsLink);
  const add = document.querySelector(".library .new-post");
  if (add) add.href = createLink.href;
  const formats = document.querySelector(".phone-home .examples")?.closest("section").querySelector(".row a");
  if (formats) formats.href = createLink.href;
}
positionStudioTabs();
phoneLayout.addEventListener("change", positionStudioTabs);

function studioLauncher() {
  const choices = [
    ["upload", "Import video", "Choose footage from this device"],
    ["videos", "Edit or clip", "Browse the host’s recordings"],
    ["live", "Live capture", "Mark moments in OBS"],
    ["words", "Writing", "Make several formats at once"],
    ["compose", "Carousel", "Arrange slides and text"],
    ["card", "Quote card", "Design a single image"],
    ["reel/text", "Text reel", "Time words to a reading"],
    ["reel/generate", "Motion", "Plan scenes and narration"],
  ];
  return [el("section", { class: "overview launcher" },
    el("div", { class: "row" }, el("h1", {}, "New ", el("em", {}, "project")),
      el("a", { href: "#/library", text: "Open existing" })),
    el("a", { class: "open-editor", href: "#/workspace", text: "Open timeline editor ↗" }),
    ...["Footage", "Writing & design"].map((title, i) => el("section", {},
      el("h2", { text: title }),
      el("div", { class: "types" }, choices.slice(i ? 3 : 0, i ? undefined : 3).map(([path, label, hint]) =>
        el("a", { class: "type", href: "#/" + path },
          el("span", { class: "t" }, el("strong", { text: label }), el("span", { class: "small", text: hint })),
          el("span", { "aria-hidden": "true", text: "↗" })))))))];
}

// Switch panels without rebuilding players, text fields or pending edits.
function phoneTools(review) {
  const details = review.querySelector(":scope > .review-details, :scope > .clip-details, :scope > .scene-stack");
  if (!details) return;
  const children = Array.from(details.children);
  const groups = new Map();
  function group(name, nodes) {
    const parts = nodes.filter(Boolean);
    if (parts.length) groups.set(name, parts);
  }
  const find = selector => children.filter(node => node.matches(selector));
  const ai = details.querySelector(".clip-editor");
  if (review.matches(".clip-screen")) {
    group("Trim", find(".clip-range"));
    group("Style", find(".clip-look, .clip-shows"));
    group("Words", find(".clip-transcript"));
    group("AI Editor", [ai]);
    group("Post", find(".row:has(h2), .caption, .review-songs"));
  } else if (details.matches(".review-details")) {
    const post = find(".review-caption, .review-songs");
    const source = find(".source-copy");
    group("Edit", children.filter(n => !post.includes(n) && !source.includes(n) &&
      !n.matches(".review-actions, [role=alert], [role=status], a")));
    group("Source", source);
    group("Post", post);
  } else {
    // Scene plans contain inline instructions. Keep them with their controls.
    const caption = details.querySelector(":scope > .caption");
    if (!caption) return;
    const start = caption.previousElementSibling;
    if (!start) return;
    const plan = el("div", { class: "scene-stack" });
    while (details.firstChild !== start) plan.append(details.firstChild);
    details.prepend(plan);
    group("Scenes", [plan]);
    group("Post", [start, caption, ...find(".review-songs")]);
  }
  if (groups.size < 2) return;
  const tools = el("div", { class: "phone-only phone-tools", role: "group", "aria-label": "Editing tools" });
  const buttons = new Map();
  function select(name) {
    for (const [key, nodes] of groups) {
      buttons.get(key).setAttribute("aria-pressed", String(key === name));
      for (const node of nodes) node.classList.toggle("phone-away", key !== name);
    }
  }
  for (const key of groups.keys()) {
    const button = el("button", { type: "button", text: key, onclick: () => select(key) });
    buttons.set(key, button);
    tools.append(button);
  }
  if (ai) {
    const update = () => { buttons.get("AI Editor").hidden = ai.hidden; };
    update();
    new MutationObserver(update).observe(ai, { attributes: true, attributeFilter: ["hidden"] });
  }
  details.before(tools);
  select(Array.from(buttons).find(([, b]) => !b.hidden)[0]);
}

function preparePhoneView(view) {
  const review = view.querySelector(".review");
  if (review) phoneTools(review);
  const home = view.querySelector(".overview:has(.examples)");
  if (home) home.classList.add("phone-home");
  positionStudioTabs();
  if (!home) return;
  home.querySelector(".v-head").after(el("nav", { class: "phone-only quick-start", "aria-label": "Start a project" },
    ...[["upload", "Import video"], ["words", "Write"], ["live", "Live OBS"]].map(([path, text]) =>
      el("a", { href: "#/" + path, text }))));
}
