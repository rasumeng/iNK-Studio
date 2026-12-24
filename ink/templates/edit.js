// Editing on the slide itself, in the web app's live preview only. The renderer never loads this file and no post is
// hashed with it, so it can change without touching finished posts. ivory.html, reel.html and look.js do the drawing.

let typing = null;

// Moves an element while it is being dragged, without laying out or drawing the slide again. Call drawSlide at the end.
function moveElement(name, x, y) {
  const node = slideElements()[name];
  if (!node) return;
  node.style.willChange = "transform";
  node.style.transform = `translate(${x}px, ${y}px)`;
}

// For a hidden second copy of the page that only measures: the paper is slow to paint and changes no sizes.
function measureOnly() {
  document.querySelector(".grain")?.remove();
}

const textNode = () => {
  const block = slideElements().text;
  return block.querySelector(":scope > .title") || block;
};

// The size the text is drawn at now, in slide pixels. Measure it in the hidden copy, then pass it to setTextSize here.
const textSize = () => parseFloat(getComputedStyle(textNode()).fontSize);
const setTextSize = (px) => { textNode().style.fontSize = px + "px"; };

// Lets the author type on the slide that is drawn now. On a carousel cover that is the title, elsewhere the text.
// onText(text) runs after every change, with a blank line for every gap. onDone() runs on Escape, or Enter in a title.
// point: {x, y} in slide pixels puts the cursor there; without it the cursor goes to the end.
function startTyping(page, { onText, onDone, point }) {
  stopTyping();
  const block = slideElements().text;
  const title = block.querySelector(":scope > .title");
  const asTyped = new Map();  // a line as drawn, with its curly apostrophe -> the line as the author wrote it
  let host, sample, kind;
  if (title) {
    host = title;
    asTyped.set(title.textContent, page.title);
  } else {
    const lines = [...block.children].filter((c) => !c.matches(".rule, .sig, .sig-img"));
    host = document.createElement("div");
    host.style.whiteSpace = "pre-wrap";
    block.prepend(host);
    sample = lines[0]?.style.cssText || "";
    kind = (lines[0]?.className || "").replace("gap", "").trim();
    lines.forEach((p, i) => {
      asTyped.set(p.textContent, page.units[i].text);
      if (p.classList.contains("gap")) host.append(document.createElement("p"));
      p.classList.remove("gap");
      host.append(p);
    });
  }
  // The same height as the space the renderer puts there.
  const blank = page.kind === "reel" ? 0.6 : kind === "verse" ? 1.5 : 0.75;

  function tidy() {
    if (title) return;
    const at = getSelection();
    const caret = at.rangeCount ? [at.anchorNode, at.anchorOffset] : null;
    let moved = false;
    for (const node of [...host.childNodes]) {
      if (node.nodeName === "P") continue;
      const p = document.createElement("p");  // some browsers leave bare text or a div after deleting
      node.replaceWith(p);
      p.append(...(node.nodeName === "DIV" ? node.childNodes : [node]));
      moved = true;
    }
    if (!host.children.length) { host.append(document.createElement("p")); moved = true; }
    for (const p of host.children) {
      const empty = !p.textContent.trim();
      if (!p.childNodes.length) p.append(document.createElement("br"));
      p.className = kind;
      p.style.cssText = sample;
      if (empty) Object.assign(p.style, { height: blank + "em", lineHeight: blank + "em", textIndent: "0" });
    }
    if (moved && caret) {
      const inside = host.contains(caret[0]) && caret[0] !== host;
      at.collapse(inside ? caret[0] : host.lastElementChild, inside ? caret[1] : 0);
    }
  }
  const read = () => (title ? [title] : [...host.children]).map((p) => {
    const line = p.textContent.replace(/[\u00a0\n]/g, " ");
    return asTyped.get(line) ?? line;
  }).join("\n");
  const changed = () => { tidy(); onText(read()); };
  const newLine = () => { if (title) onDone?.(); else document.execCommand("insertParagraph"); };

  const events = {
    input: (e) => { if (!e.isComposing) changed(); },
    compositionend: changed,
    beforeinput: (e) => {
      if (e.inputType.startsWith("format") || e.inputType === "insertFromDrop") e.preventDefault();
      if (e.inputType === "insertLineBreak" || (title && e.inputType === "insertParagraph")) { e.preventDefault(); newLine(); }
    },
    paste: (e) => {
      e.preventDefault();
      const lines = e.clipboardData.getData("text/plain").replace(/\r\n?/g, "\n").split("\n");
      if (title) { document.execCommand("insertText", false, lines.join(" ").trim()); return; }
      lines.forEach((line, i) => {
        if (i) document.execCommand("insertParagraph");
        if (line) document.execCommand("insertText", false, line);
      });
    },
    keydown: (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); onDone?.(); }
    },
  };
  for (const [name, fn] of Object.entries(events)) host.addEventListener(name, fn);
  tidy();
  document.execCommand("defaultParagraphSeparator", false, "p");
  Object.assign(host, { contentEditable: "true", spellcheck: false });
  host.setAttribute("role", "textbox");
  host.setAttribute("aria-label", title ? "Title on the slide" : "Text on the slide");
  host.style.outline = "none";
  host.style.caretColor = "#2038ED";
  typing = { host, events, read };
  host.focus({ preventScroll: true });
  const spot = point && document.caretRangeFromPoint?.(point.x, point.y);
  const range = document.createRange();
  if (spot && host.contains(spot.startContainer)) range.setStart(spot.startContainer, spot.startOffset);
  else { range.selectNodeContents(title || host.lastElementChild); range.collapse(false); }
  getSelection().removeAllRanges();
  getSelection().addRange(range);
}

// Ends typing and returns the text, or null when nobody was typing. Draw the slide again afterwards.
function stopTyping() {
  if (!typing) return null;
  const { host, events, read } = typing;
  for (const [name, fn] of Object.entries(events)) host.removeEventListener(name, fn);
  host.contentEditable = "false";
  host.blur();
  typing = null;
  return read();
}
