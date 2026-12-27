# Brief: many clips from one video

**Problem.** One recording gives one post, and suggested moments hide under "Which part?" in the editor. Clips are what the
author uses most, so a long recording should open on a list of clips to keep or skip.

**Files.** `ink/web/clips.js`, `ink/web/app.css`, and `app.js` only for routing and small hooks. Plain JS with `el(...)` and
`textContent`, both themes, phone first, controls at least 44 px, keyboard and screen reader friendly.

## The clip list

Shown first at `#/job/<slug>` when the job is an edited video, is not busy, has no `from`, and `clip.moments` is not empty
or `clip.clipping` is false on a video longer than 2 minutes. The editor of the whole video moves to `#/job/<slug>/whole`,
reached by a quiet "Edit the whole video" link; its back link returns to the list. Short videos open the editor as today.

- Heading "9 clips *found*" (same serif and italic pairing as Home), the video's title and length above it, "Best first" below.
- One row per clip: a 9:16 thumbnail, the opening words in quotes (two lines at most, then an ellipsis), the length and the
  reason (`0:52 · tells a story`; no dot when `why` is empty), and two buttons, Keep and Skip. A kept row is highlighted
  the way selected things already are. Skipped rows fade and move to a closed "Skipped" group at the end, where they can be kept again.
- Tapping the thumbnail or the words plays that clip in place, with its cuts and captions: reuse `clipPlayer`, with the film
  from the preview call below. One player at a time. An "Open to change it" button beside the player opens the clip in its own editor.
- A clip that is already made shows its state instead of Keep and Skip (Waiting, Making the video 40%, Ready to check, Approved) and
  opens its own page on tap. A made clip that is `planned` was opened but not made yet: say "Not made yet" and keep Keep and Skip.
- A sticky bar: "Make 3 clips", counting kept clips that are not made yet; hidden at zero. After the tap the rows show progress live.
- "Add a clip yourself" goes to the whole video. There, "Which part?" gets a "Make this a clip" button when a part is chosen.
- No clips found: say so in one line and offer "Add a clip yourself" and "Edit the whole video".
- `clipping` false: one line and a button "Find clips", then the usual working screen.

A job with `from` has a back link "‹ All clips" to the recording instead of Home. In Home, Projects and Vault nothing else changes.

## API

- `GET /api/jobs/{slug}/clips` gives `{clipping, original_seconds, clips: [{part: [start, end], seconds, opening, why, pick:
  "keep" | "skip" | null, job: slug | null, made: {title, state, progress, slide_rev, video} | null}]}`. `seconds` is the length after cuts.
- `POST /api/jobs/{slug}/clips/pick` `{part, pick}` saves a choice and gives the same view back.
- `POST /api/jobs/{slug}/clips` `{parts: [[start, end], ...], make: true}` makes them (20 at most) and gives the same view plus
  `jobs`, their slugs in order. With `make: false` it only creates the clip, to open its editor at `#/job/<slug>`.
- `POST /api/jobs/{slug}/clips/find` starts the search on an older video.
- `GET /api/jobs/{slug}/still?at=<seconds>` is a small vertical JPEG; use `part[0] + 1`.
- `POST /api/jobs/{slug}/preview` `{clip: {part}}` gives `{film}`, what `clipPlayer.update` takes.
- `/api/events` already announces changes; keep the list where it is, and the playing clip playing, when it refreshes.

Send back each `part` exactly as it came. A 400 or 409 carries `detail`, a sentence to show.

**Done when** keeping two clips and pressing Make works with one thumb at 390 px, nothing scrolls sideways, the list survives a
reload, both themes look right, and the existing editor still works for short videos and for a clip on its own.
