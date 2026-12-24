# Brief: edit a post in place

The author: "That page shouldn't be solely asking the AI to make a change, but should also act as a way for me to edit
the post on that page, whether it's changing the title, editing the caption wording, or playing around with the
elements on the actual cards."

Today `#/job/<slug>` (jobScreen) is read-only and `#/edit/<slug>` (editScreen, editCardScreen) is a long form with no
picture. Make `#/job/<slug>` one screen where you look at the post and edit it. `#/edit/<slug>` redirects there.
Reels come later; keep the parts (title, caption, elements, save bar) independent of the slide canvas.

## What done looks like

- **Title** is edited where it stands, as the page heading. **Caption** is edited where it stands, with Copy.
- **The slide is a live canvas.** Tap an element (text, rule, signature, number) to select it: a visible outline and a
  small toolbar with size − / +, align left / center / right (text only), hide (not text), reset. Drag to move it, with a
  snap to center. Arrow keys nudge it 10 px (Shift: 1 px). Hidden elements can be brought back. Swiping between slides
  must still work when nothing is selected.
- **Text** of the shown slide can be retyped (`slide_text`), and put back to the poem's own words.
- **Paper**: Ivory or Midnight, for the whole post, cards and carousels.
- **Slide breaks** stay available for carousels in their own section, as today.
- **Ask the studio** is a secondary, collapsed section: the note (carousels only), and "Go back to automatic breaks".
- **Save bar**: only when something changed. "Save changes" and "Discard". Approve is unavailable until saved. Leaving
  with unsaved edits asks first. A live refresh (SSE) must never wipe unsaved edits.
- Works when the state is `ready`, `approved` (say that saving needs a new approval), `needs you`, and `error` (so an
  edit can fix what failed). Say why Save is off when an element runs off the slide.

## API

`POST /api/jobs/<slug>/preview` saves nothing. Send any of `title`, `slide_text`, `breaks`, `template`, `look`; `{}` gives
the saved post. Returns `{pages, single, slide_texts, template, look, styles}`. Debounce it while typing. 400 has a
readable `detail`.

`POST /api/jobs/<slug>/changes` saves the same fields plus `caption`, `note`, `reset_breaks`, then redraws. Send only what
changed. Breaks cannot be sent with `slide_text`, or with `look` for any image but 0; saving them clears both (the cover's
look stays). Tell the author before that happens.

- `look`: `{"<image index>": {text: {x, y, size, align}, rule: {x, y, hide}, signature: {x, y, size, hide},
  number: {x, y, size, hide}}}`. Image 0 is the cover, or the card. A slide's look is replaced whole; `{}` resets it.
  `x`, `y`: whole pixels on the 1080 by 1350 slide. `size`: whole percent, 50 to 200. All optional.
- `slide_text`: `{"<body slide index>": text}`, where 0 is image 1 on a carousel, and 0 is the card itself. `""` restores
  the poem's words.
- A new `look` moves the signature with the text, because it sits in the same block; its own x and y add to that.

Live canvas: a same-origin iframe of `/template/slide.html`, 1080 by 1350, scaled with a CSS transform. It has these
functions, the same ones that make the PNG:

- `await fitSize(pages, single)` → `{size}` or `{bad: index}`; run it again when `pages` changes.
- `await drawSlide(pages[i], size, look[i])` → names of elements that run off the slide (empty is good).
- `slideBoxes()` → `{text: {left, top, right, bottom}, ...}` in slide pixels, for outlines and hit areas.

Add `styles[template]` as a `<style>` in the iframe for the paper. Calls are async and share one page, so run them one at
a time and drop stale ones. Cover the iframe with your own layer for pointer events.

## Rules

`AGENTS.md`, `docs/frontend.md` (visual direction). 390 and 1440 px, both themes, keyboard focus, touch targets of 44 px,
reduced motion. Data only through `textContent`. Do not say the AI wrote or changed the author's words.
