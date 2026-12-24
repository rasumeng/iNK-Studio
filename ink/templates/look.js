// The author's own arrangement of a slide, on top of ivory.html, which stays as it is (see CLAUDE.md).
// Both the renderer (ink/look.py) and the live preview in the web app run this file, so they always agree.
// A slide's look: {text: {x, y, size, align}, rule: {x, y, hide}, signature: {x, y, size, hide}, number: {...}}
// A screen of a reel (reel.html) has {title: {x, y, size, hide}} too, and no number.
// x and y are pixels moved on the 1080 wide slide or screen; size is a percentage of the automatic size.

const MARGIN = 40;  // nothing may come closer to the edge than this

function slideElements() {
  const block = document.querySelector("#frame > .text");
  const number = document.getElementById("num");
  return {
    text: block,
    rule: document.querySelector("#slide .rule"),
    title: document.getElementById("title"),
    signature: block?.querySelector(".sig, .sig-img") || null,
    number: number?.textContent ? number : null,
  };
}

// Where each visible element is on the slide, in slide pixels: {text: {left, top, right, bottom}, ...}
function slideBoxes() {
  const found = slideElements();
  const out = {};
  for (const [name, node] of Object.entries(found)) {
    if (!node || node.style.display === "none") continue;
    let rects;
    if (name === "rule" || name === "title" || node.tagName === "IMG") rects = [node.getBoundingClientRect()];
    else {
      const range = document.createRange();
      const parts = name === "text" ? [...node.children].filter((c) => !c.matches(".rule, .sig, .sig-img")) : [node];
      rects = parts.flatMap((p) => { range.selectNodeContents(p); return [...range.getClientRects()]; });
    }
    if (!rects.length) continue;
    out[name] = {
      left: Math.min(...rects.map((r) => r.left)), top: Math.min(...rects.map((r) => r.top)),
      right: Math.max(...rects.map((r) => r.right)), bottom: Math.max(...rects.map((r) => r.bottom)),
    };
  }
  return out;
}

// The automatic text size, chosen the way ink/render.py (carousel) and ink/card.py (card) choose it.
// Returns {size}, or {bad: slide index} when the text cannot fit.
async function fitSize(pages, single) {
  if (pages[0].kind === "reel") {  // every screen finds its own size in setSlide
    resetLook();
    for (let i = 0; i < pages.length; i++) if (!await setSlide(pages[i])) return { bad: i };
    return { size: 0 };
  }
  if (single) {
    const wrapped = () => [...document.querySelectorAll(".verse")].some(
      (p) => p.getBoundingClientRect().height > 1.6 * parseFloat(getComputedStyle(p).lineHeight));
    let fits = 0;
    resetLook();
    for (let size = 84; size >= 40 && !(fits && size < 44); size -= 2) {
      if (!await setSlide({ ...pages[0], size })) continue;
      fits = fits || size;
      if (!wrapped()) return { size };
    }
    return fits ? { size: fits } : { bad: 0 };
  }
  resetLook();
  let bad = 0;
  for (let size = 54; size >= 34; size--) {
    bad = -1;
    for (let i = 0; i < pages.length && bad < 0; i++) {
      if (pages[i].kind === "body" && !await setSlide({ ...pages[i], size })) bad = i;
    }
    if (bad < 0) return { size };
  }
  return { bad };
}

function resetLook() {
  for (const id of ["num", "title", "rule"]) document.getElementById(id)?.removeAttribute("style");
}

// Draws one slide with its look. Returns the names of the elements that run off the slide (none is good).
async function drawSlide(page, size, look) {
  resetLook();
  const fits = await setSlide({ ...page, size });
  const nodes = slideElements();
  const grow = (node, percent) => {
    node.style.fontSize = parseFloat(getComputedStyle(node).fontSize) * percent / 100 + "px";
  };
  const text = look?.text || {};
  const align = text.align || "left";
  if (align !== "left") {
    nodes.text.style.textAlign = align;
    for (const p of nodes.text.querySelectorAll(".verse")) Object.assign(p.style, { paddingLeft: "0", textIndent: "0" });
    for (const node of [nodes.title, nodes.rule, nodes.signature]) {
      if (node && node.tagName !== "P") Object.assign(node.style, { marginLeft: "auto", marginRight: align === "center" ? "auto" : "0" });
    }
  }
  if (text.size) grow(nodes.text.querySelector(".title") || nodes.text, text.size);
  for (const [name, node] of Object.entries(nodes)) {
    const own = look?.[name];
    if (!own || !node) continue;
    if (own.hide) { node.style.display = "none"; continue; }
    if (own.size && name !== "text") {
      if (node.tagName === "IMG") node.style.height = node.getBoundingClientRect().height * own.size / 100 + "px";
      else grow(node, own.size);
    }
    if (own.x || own.y) node.style.transform = `translate(${own.x || 0}px, ${own.y || 0}px)`;
  }
  const height = document.getElementById("slide").offsetHeight;
  const off = Object.entries(slideBoxes()).filter(([, b]) =>
    b.left < MARGIN || b.top < MARGIN || b.right > 1080 - MARGIN || b.bottom > height - MARGIN).map(([name]) => name);
  if (!fits && !look?.text && !off.includes("text")) off.unshift("text");
  return off;
}
