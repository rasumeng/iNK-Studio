# Brief: edit the text on the slide, and smooth dragging

The author tried the editor: "This is a good direction. I also want to be able to edit the text on that page. Remove the
Slide breaks section and have Slide # text drop-downs, and have that smoothly handled on the card itself. I tried to
move the text around and it was a bit laggy, but the options were amazing: I thought I messed it up but saw the reset
button, which was great." Keep the arranging tools and Reset as they are.

The screen is `jobScreen` and `slideCanvas` in `ink/web/app.js`.

## What done looks like

1. **Slide text list.** The "Slide breaks" board, the single "Slide N text" box and the reel's "Lines on each screen"
   board are gone. In their place is one list with a drop-down per slide: "Slide 1 · Title", "Slide 2", ... (a reel:
   "Screen 1", ...; a card: just "Card text"). The closed row shows the start of its text. Opening a row shows that slide
   on the canvas, and choosing a slide on the canvas opens its row. One row is open at a time. The cover row edits the
   title, the same value as the page heading.
2. **Slides can still be changed**, from an open row (not on a card): split into two at the cursor, join with the one
   above, add an empty one below, remove. Removing or joining needs no confirmation, but offers Undo in the toast or row.
   Every label says what it does.
3. **Typing on the slide itself.** Double-click the text, tap it again when it is already selected, or press an "Edit
   text" button in the toolbar. The cursor lands where the author tapped. The row's text box follows live, and typing in
   the box updates the slide live. Escape, ✓, choosing another slide or tapping outside the text ends typing. While
   typing, the outline and hit areas are out of the way and nothing moves except what the words require.
4. **Dragging is smooth.** Today every pointer move runs `drawSlide`, rebuilds the outlines and flips "Checking layout…"
   on and off, about four layouts a move. While dragging, only call `moveElement` and move the one outline, at most once
   a frame. Run `drawSlide` and the checks once, on release. Nudging with arrow keys and the size buttons may redraw.
5. **Never flash** "Checking layout…" or "Updating preview…" for work under about 400 ms, and never make the slide inert
   or drop focus or the cursor while the author types. Keep Save off while a check runs, and wait for it on click.
6. "Your original text" (reset): one action, "Start over from the original", for the whole post, shown when `own_text` is
   true, `splitter` is `author`, or there are unsaved text changes. It sends `reset_breaks: true` for carousels and reels.
   For a card it sends `slides: [the units joined as written]`. Ask before doing it.
7. "Ask the studio" stays for carousels (the note). A note regroups the slides, so say that it replaces text edits.

## API (version 8)

- `slides`: the whole list of slide texts, the cover left out, on `POST .../preview` and `POST .../changes`. It replaces
  `slide_text` and `breaks` in this screen; send it whenever any text or the number of slides changed, never together
  with `breaks`, `reset_breaks` or a new `note`. A blank line is the space the slide shows. No text may be blank: do not
  send an empty new slide; show its own hint, keep Save off and preview the rest. Limits: 1200 characters a slide, 400 a
  card, 19 slides besides the cover (reels have no limit on screens). A 400 has a readable `detail`.
- The job and the preview give `slide_texts` in the same form. Start from it. Text equal to it is not a change.
- `look`, and a reel's `pauses`, `emphasis` and `cover`, go by number. Keep each slide's look with the slide in the page's
  own state, and when slides were added, removed, split or joined, send `look` for every image (`{}` for none) and those
  three reel fields, by their new numbers. A split leaves the look on the first half; a join keeps the upper one's.
- `own_text`: the author's saved text differs from the studio's.

## In the iframe (`ink/templates/edit.js`, next to `look.js`)

- `moveElement(name, x, y)`: moves an element during a drag, no layout. `x`, `y` are its whole look offset.
- `startTyping(page, {onText, onDone, point})`: makes the drawn slide's text (on a cover, its title) editable. `page` is
  the entry of `pages` that is drawn. `point` is in slide pixels. Call it inside the tap's event handler, so phones open
  the keyboard. The layer over the iframe must let taps through while typing. `onText` gives the text in `slides` form.
- `stopTyping()`: returns the text; then draw the slide again.
- `textSize()`, `setTextSize(px)`: read and set the drawn size.
- `measureOnly()`: use a **second, hidden iframe** of the same template with this for `fitSize` and the overflow checks of
  all slides, so the visible one is never redrawn just to measure. (Hidden but laid out: `visibility: hidden`, not
  `display: none`. Add the same paper style.) While the author types, take the fresh pages from the preview, measure them
  in the hidden copy, draw the current slide there, and pass its `textSize()` to `setTextSize` in the visible one. Do not
  call `drawSlide` or `fitSize` in the visible iframe while typing: they remove the text under the cursor.

## Rules

As in `docs/edit-post-brief.md` and `AGENTS.md`: 390 and 1440 px, both themes, keyboard, 44 px targets, `textContent` only.
Test with a slide of prose, a slide of verse, a card and a reel. Remove code this leaves unused.
