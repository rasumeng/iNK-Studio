# Brief: Start, Library and Settings

**Problem.** The studio asks for a format before it knows what the author has, six menu entries overlap (Projects and Vault
both hold posts, Templates only covers two formats), and one text has to be typed again for every format.

**The idea.** Three places: **Start** (what do you have?), **Library** (everything made), **Settings**. One recording or one
text gives many posts. Everything built so far stays reachable; what is rarely used sits one level down.

**Files.** `ink/web/`: `index.html`, `app.css`, `app.js`, `clips.js`, and a new `start.js` if it keeps things readable. Plain JS with
`el(...)` and `textContent`, both themes, phone first (390 px), controls at least 44 px, keyboard and screen reader friendly.
Follow the look already there: serif headings with one italic word, warm paper, cobalt for what is chosen. No em dashes in text.

## Menu

Start `#/home`, Library `#/library`, Settings `#/settings`, the same three on phone and desktop. Old addresses keep working:
`#/new` opens Start; `#/projects` and `#/vault` open Library; `#/profile` opens Settings; `#/vault/<id>`, `#/job/<slug>`, `#/account`,
`#/compose`, `#/card`, `#/reel/...` stay as they are. Notifications link to `#/job/<slug>`, `#/projects` and `#/profile`.
Remove the Templates screens: the paper is already chosen in the editor of each post. Photo dump leaves until it exists.

## Start

"What do you *have?*" with three large choices, then "Carry on" with up to 4 of the newest posts that are not finished.

1. **A video.** One screen: videos already on the laptop (`GET /api/videos`), newest first, with name, date and size, one tap to
   use; and "Upload one" from this device (the present upload, now up to 2 hours; no size check in the page). A recording
   over 10 minutes takes a while: say "You'll get a notification" the way the working screen does. With an empty list, say where it
   looks (`folder`) and that `ink videos <folder>` on the laptop changes it.
2. **Words.** One text box, an optional title, and "Make" with four switches, more than one allowed: Slides, Quote card, Text reel,
   Reel with moving pictures. `POST /api/posts`. With one format, go to that post. With more, show them together in Library or on a
   small "Making 3 posts" list. For a text over 400 characters say that the card takes one line of it. Keep the draft while typing, as
   compose does. The present compose screens with a live preview stay for one format ("Try it on paper first" or similar), if that is simple.
3. **Something live.** See below.

## Something live

Marks good moments while OBS records on the laptop. `GET /api/live` every 2 seconds while the screen is open and visible.
States: `ready` (button "Start recording", and say that pressing record in OBS works too), `recording` and `paused` (the time
running, one very large round button "Mark that moment", the marks so far, "Take back the last one", and a separate "Stop and find
clips" that asks once more before it stops), `stopped` (a recording ended in OBS: "Find clips" or "Leave it"), and `off`, `locked`,
`missing`, where `problem` says what to do. The button must work without looking: at least 200 px, instant feedback, disabled only
while its own request runs. The phone should stay awake here (`navigator.wakeLock` when it exists).

## Library

One list of everything, newest first: drafts and finished posts together, clips grouped under their recording (`from`), with filters
All, To check, Ready to post, Posted. An approved draft and its vault copy are one entry (vault items have `source_job`): show the vault
one. Each entry says its state in plain words. Delete a draft from its own screen, asking once: `DELETE /api/jobs/{slug}`; say that what is
in the vault stays, and for a recording that its clips stay. Vault items cannot be deleted.

## Settings

Usual look for videos (`/api/usual`: style with "Let the studio choose", captions on or off, captions low or high, follow the speaker in wide
videos), accounts, notifications, light or dark. Leave out "Spotify taste" until it exists.

## In the video editor

- `clip.view`: `{fill, suggested, camera: [[time, x], ...], inset: [x, y, w, h] | null}`. With `inset`, show a switch "Fill the screen and
  follow the speaker", sent as `clip: {fill: true | false}` in preview and changes; the preview answers `{film, view}`. In `clipPlayer`, with `fill`, scale the
  video so that the inset picture (shares of the 9:16 frame) fills the frame's height, and move it so that `x` (0 left to 1 right in the
  inset picture) is in the middle, never past its edges. `camera` times are seconds of the recording: at each time the view starts moving to `x`,
  taking 0.7 s with `s*s*(3-2*s)`; a step of 0.35 or more jumps. Combine it with the zoom that is there. The preview is softer than the finished video: say so quietly.
- `clip.only_clips` is true for a recording over 30 minutes: it cannot become one video. Its `/whole` screen then only has the player, Start here,
  End here and "Make this a clip"; no cuts, transcript, style, caption or Make.
- On a finished clip or text post, "Use these words" opens Start, Words, filled with what was said or written.

## API

- `GET /api/videos` `{folder, videos: [{id, name, bytes, changed}]}`; `changed` in seconds. `POST /api/videos` `{id, title?, account?}` gives the job.
- `POST /api/posts` `{text, title?, formats: ["post.carousel.text", "post.single", "post.reel.text", "post.reel.scene"], account?}` gives `{jobs}`.
- `GET /api/live`, and `POST /api/live/start`, `/mark`, `/unmark`, `/forget` give `{state, seconds, marks, problem}`. `POST /api/live/finish` `{title?, account?}`
  gives the job, after up to 15 seconds.
- `GET` and `POST /api/usual` `{style: null | id, captions, place: "low" | "high", fill}`. Styles: `GET /api/clip-styles`.
- `DELETE /api/jobs/{slug}`.
- Slow stages now have `progress.share`, 0 to 1. `GET /api/jobs` no longer carries `clip`.

A 400 or 409 carries `detail`, a sentence to show.

**Done when** a new visitor finds each of the three ways in with one tap, one text becomes two posts without typing it twice, a mark takes one
thumb press, nothing scrolls sideways at 390 px, both themes look right, old links still open something sensible, and the editors still work.
