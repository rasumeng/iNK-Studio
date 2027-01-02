# Saved projects: the API for the new editor

Projects are saved by `ink/projects.py` and drawn by `ink/sequence.py`. Nothing approves or sends a project.

Every call needs the pairing cookie (or `Authorization: Bearer <token>`), like the rest of `/api`. After pulling this
code, restart `ink serve`.

## Capability discovery

`GET /api/projects/capabilities` (404 means the studio is older than this). It returns the schema number, the ratios,
limits, the places a layer can take, and every clip property with its default and range.

## Schema 1

```json
{
  "schema": 1,
  "id": "p_9f2c41d0a7b3e815",
  "revision": 2,
  "timebase": 1000,
  "saved_at": "2026-12-30T23:40:00+00:00",
  "name": "Made-up cut",
  "ratio": "9:16",
  "tracks": [{
    "id": "t_4b1d0c9e2a7f6531",
    "kind": "sequence",
    "clips": [
      {"id": "c_0a1b2c3d4e5f6071", "asset_id": "a_7c6b5a4938271605", "in_ms": 0, "out_ms": 1500,
       "props": {"volume": 100, "brightness": 100, "contrast": 100, "saturation": 100, "scale": 130, "size": 8,
                 "y": 50, "fade_ms": 600, "fit": "contain", "motion": "None", "color": "#ffffff",
                 "background": "#202844", "text": ""}},
      {"id": "c_1a2b3c4d5e6f7081", "asset_id": null, "in_ms": 0, "out_ms": 5000, "props": {"text": "Line one\nLine two"}}
    ]
  }],
  "assets": ["see Assets below"]
}
```

(The second clip's `props` are shortened here; the server always returns all of them.)

- A title card is a clip with `asset_id: null`. There is no card asset.
- Clips play in list order, one after another. Nothing stores a start position.
- One `sequence` track, and optionally a `layers` track after it (below). Anything else is refused.
- `assets` is not part of a save. Adding media does not change the revision.
- Selection, playhead, mode and the undo stack are view state and are not stored.

### Layers: pictures and clips over the speaker

The optional second track is `{"id": "t_…", "kind": "layers", "clips": [layer]}`, always after the sequence track.
A project without it is unchanged; the schema is still 1. Capabilities: `"tracks": ["sequence", "layers", "captions", "music"]`,
`max_tracks: 3`, `max_layers: 100`, `places`, `split`. Tracks are found by `kind`; their order is sequence, layers,
music, each at most once. A save whose `tracks` leaves one out removes it.

```json
{"id": "c_2b3c4d5e6f708192", "asset_id": "a_8d7c6b5a49382716", "over": {"asset_id": "a_7c6b5a4938271605", "at_ms": 12345},
 "in_ms": 0, "out_ms": 4000, "place": "Full"}
```

- `asset_id`: a video or picture of this project. `in_ms`/`out_ms`: the part of it that shows, at least 500 ms. A
  picture starts at 0 and lasts up to 60 s.
- `over`: the moment the layer belongs to, in the time of a **recording** (a video or sound asset), from 0 to its
  duration, not in timeline time. Splitting, trimming, cutting pauses and moving clips need no change to layers.
- `place` and its box as shares of the canvas, `[x, y, w, h]`: `Full` (default) `[0,0,1,1]`, `Top` `[0,0,1,0.5]`,
  `Corner` `[0.56,0.08,0.38,0.24]`. The picture fills its box and is cropped in the middle. No rounded corners.
- A layer has no sound. Captions and titles are drawn above layers. Later layers in the list are on top.

**Where a layer shows** (the page and the renderer use this one rule): walk the sequence clips in order, `t0` being each
one's start on the timeline. The layer starts at the first clip with `clip.asset_id == over.asset_id`,
`clip.out_ms > over.at_ms` and `clip.in_ms < over.at_ms + (out_ms - in_ms)`, at `t0 + max(0, over.at_ms - clip.in_ms)`.
It lasts `out_ms - in_ms` from there, over whatever clips follow, cut at the end of the video. With no such clip it is
hidden: kept, not drawn, and its media may be missing.

**Split screen.** While a layer with place `Top` shows, the picture under it (recording, still or card) is moved down
by `split` (0.25) of the canvas height, after fit, zoom and follow; what falls off the bottom is lost, so the speaker
fills the lower half. It is a cut, on the layer's own frames. Titles do not move; `Full` and `Corner` change nothing;
two overlapping `Top` layers count once. On those same frames captions sit just above the seam, in the graphic's half,
whatever `caption_place` says. An older studio has no `split`: nothing moves.

`captions: false` on a layer hides the captions on exactly the frames where it shows; a caption running across the
edge is cut there. Only `false` is stored (`true` or nothing is the default).

**Graphics.** A graphic is a moving picture drawn by code on the laptop (capabilities: `"graphics": true`). It is a
silent video asset with `source: {"type": "graphic"}` and is only ever a layer: a save refuses it on the sequence and
as `over`. Every asset has `alpha` (true only for a see-through graphic). The file of an `alpha` graphic is twice as
wide as `width`: the left half holds the colours premultiplied by alpha (over black), the right half the alpha as grey.
A player shows the left half and takes its opacity from the right; `thumb` and `strip` show the left half only. One
that no saved revision uses may be removed.

**Behind the speaker.** `behind: true` on a `Full` layer (capabilities: `"behind": true`; only `true` is stored) draws the
speaker once more over it, cut out of the video, so a word stands behind their head, or they stand on a drawn background.
In a project with the style `collage` they get a white cut-paper border. Without the cut-out model, or over a picture,
title card or sound, the layer is in front as any other. `GET` and `POST /api/projects/{id}/assets/{asset_id}/cutout?from_ms=&to_ms=`
(a stretch of a video, up to 60 s) answer `{state, share, error, megabytes, url}`; `state` is `missing` (the model has to be
fetched first: `POST /api/cutout/model`, only when the author presses for it), `none`, `queued`, `running`, `error` or `ready`. The
video at `url` is laid out as a graphic with alpha is.

### Style

`style` beside `name` and `ratio` is the id of one of `capabilities.styles` (`[{id, name, about, needs, ready}]`). A project
that never chose one has none, which means `calm`; a save without it keeps the current one. An animated edit follows it, and
it may change the colours of the footage.

### Free pictures and clips

`POST /api/stock/search {kind: "picture"|"clip", words, page}` answers `{hits: [{id, kind, preview, alt, seconds}], more}`;
`POST /api/projects/{id}/assets/stock {kind, id}` downloads one of them and answers the new asset, whose `source` is
`{"type": "import", "page": its address on Pixabay}`. Only when the author searches, or asks the
animated edit for real pictures: then the proposal has `pictures: [{layer, start_ms, end_ms, kind, words, behind}]`, their layers are in
`result`, and the `source` of each asset also has `words`, what it was found with. Capabilities: `"stock"` is whether there is a key.

Extract copies the layers whose `over` is inside the stretch, with their assets (graphics with their code). No proposal operation touches layers, only an
animated edit does; pause cutting, proposals and restore keep them.

### Music: one song under the video

The optional track `{"id": "t_…", "kind": "captions", "clips": [piece]}` sets single captions apart. A piece is
`{"id": "c_…", "asset_id", "from_ms", "to_ms", "text"?, "props"}`: the words said from `from_ms` up to `to_ms` of the recording
(times in the recording, so a piece stays with its words when clips move) become one caption. `props` holds what differs from
the clip: any of `capabilities.captions.props`, where `captions: "Off"` hides it. `text` is the author's own wording; no
model may write it. All other captions stay automatic. Capabilities: `"captions": {"max", "max_text", "props"}`.

The optional track `{"id": "t_…", "kind": "music", "clips": [song]}` holds no song or one:

```json
{"id": "c_3c4d5e6f70819203", "asset_id": "a_9e8d7c6b5a493827", "in_ms": 0, "volume": 20}
```

- `asset_id`: an **imported sound** of this project. `in_ms`: where in the song it begins, from 0 to its duration less
  1000. `volume` 0–100, default 20. Capabilities: `"music": {"volume": {"default": 20, "min": 0, "max": 100},
  "fade_ms": 1500}`.
- It starts with the video and plays under everything until the video or the song ends; it does not loop. The last
  `fade_ms` before that fade linearly to silence. The speech is no quieter and the video no longer.
- A preview plays it. An export leaves it out and lists it in `silenced` unless its id is in `own_audio`, as for sounds
  on the sequence. A song from the music library is the exception: see below.
- Pause cutting, proposals, restore and rename keep it. Extract does not copy it. No proposal operation touches it and
  nothing about it is sent to a model.

### The music library

`capabilities.music.library` is true. The songs are Kevin MacLeod's (incompetech.com), all CC BY 4.0: free also for posts that
earn money, as long as the credit goes with the post. The catalogue is downloaded once a week and searched on the laptop.

| Request | Body | Answer |
|---|---|---|
| `GET /api/projects/{id}/music?mood=&page=` | | `{mood, moods, by, songs, more}` |
| `POST /api/projects/{id}/music` | `{song}` | `{asset, volume}`: the song among the project's files, and the volume that keeps it under the speech |
| `GET /api/music/{song}` | | the song itself (MP3), downloaded first when it is new |

- Without `mood` the local model chooses it from the words heard so far, which can take a minute when it starts cold. `by`:
  `model`, `words` (rules, without the model), `author` (a `mood` was given) or `start` (nothing was heard yet).
- A song: `{id, title, seconds, bpm (0: unknown), feel, instruments, short (it ends before the video), url}`.
- The asset has `source.song`, `source.credit` and `source.licence`. Adding it does not change the timeline: the page saves the
  `music` track as for any sound. The same song is added once.
- An export plays it without `own_audio` and has its credit in `credits`, to be pasted into the caption or description.

### Time

Stored times are whole milliseconds. In the browser: `ms = Math.round(seconds * 1000)` and `seconds = ms / 1000`.
Round the source time itself, never a sum of lengths, and give both halves of a split the same boundary number.

- Video and sound: `0 <= in_ms`, `out_ms <= asset.duration_ms`, at least 50 ms apart. Use the server's
  `duration_ms` (rounded down), not the browser's `duration`, which can be a few ms longer.
- Pictures and title cards: up to 3,600,000 ms. `in_ms` may be above 0 after a split.

### Units

As in `workspace.js`: `volume` 0–100, `brightness`, `contrast`, `saturation` 0–200 (percent), `scale` 100–220
(percent), `size` 2–18 (percent of canvas width, `cqw`), `y` 10–90 (title centre, percent of canvas height),
`fade_ms` 100–3000 (the UI's `fade` seconds × 1000), `fit` `contain`/`cover`/`follow` (fill
the frame and keep the speaker in view; video only, else as `cover`), `caption_style` `Clean`/`Punchy`/`Highlight`,
`caption_place` `Low`/`High`/`Free` (its middle at `caption_x`, `caption_y`, in percent), `caption_size` (percent), `caption_color`,
`caption_mark` (the box in `Highlight`), `join` `Cut`/`Soft` (how the picture goes over at a jump inside one recording:
`Soft` lets the old one fade for 4 frames; the sound always runs over for 50 ms), `motion` `None`/`Fade`/`Rise`,
`captions` `Off`/`On` (subtitles from the words heard in the clip's file; drawn by Preview and Export),
colours `#rrggbb`. `text` and `name` are stored exactly as sent. A textarea already turns `\r\n` into `\n`.

### IDs

Opaque strings. The editor may name new clips itself (`"c_" + crypto.randomUUID().replaceAll("-", "")`), or leave
`id` out and read it from the answer. A new project already has its track id: send it back.

## Endpoints

| Call | Body | Answer |
| --- | --- | --- |
| `GET /api/projects` | | `[{id, revision, name, ratio, saved_at, clips, duration_ms}]`, newest first |
| `POST /api/projects` | `{}` or `{"name", "ratio"}` | the project, revision 1, one empty sequence track |
| `GET /api/projects/{id}` | | the project with `assets` |
| `DELETE /api/projects/{id}` | | `{id}`. It is set aside with all its files. 409 while the studio works on it |
| `GET /api/projects/deleted` | | those set aside, as in the list, with `bytes` |
| `POST /api/projects/deleted/{id}/restore` | | `{id}`, back in the list |
| `DELETE /api/projects/deleted/{id}` | | `{id}`, removed for good with its imported copies and renders. Nothing does this on its own |
| `PUT /api/projects/{id}` | `{base_revision, name, ratio, tracks}` | the project at its new revision |
| `GET /api/projects/{id}/revisions` | | summaries, newest first |
| `GET /api/projects/{id}/revisions/{n}` | | that revision, without `assets` |
| `POST /api/projects/{id}/revisions/{n}/restore` | `{base_revision}` | a new revision with `n`'s content |
| `POST /api/projects/{id}/assets?name=talk.mp4` | the file's bytes | an asset |
| `POST /api/projects/{id}/assets/reference` | `{"job": slug}` or `{"video": shelfId}` | an asset |
| `GET /api/projects/{id}/assets/{assetId}/media` | | the file; `Range` works |

A save replaces `name`, `ratio` and `tracks` as a whole. A save that changes nothing keeps the revision.

```js
const project = await api("/api/projects", { json: { name: "Made-up cut", ratio: "9:16" } });
const asset = await api(`/api/projects/${project.id}/assets?name=${encodeURIComponent(file.name)}`,
  { method: "POST", body: file });
const tracks = [{ ...project.tracks[0], clips: [
  { asset_id: asset.id, in_ms: 0, out_ms: asset.duration_ms, props: {} }] }];
const saved = await api(`/api/projects/${project.id}`, { method: "PUT", json: {
  base_revision: project.revision, name: project.name, ratio: project.ratio, tracks } });
```

### Assets

```json
{"id": "a_7c6b5a4938271605", "name": "talk.mp4", "kind": "video", "mime": "video/mp4", "bytes": 48211,
 "duration_ms": 2000, "width": 320, "height": 180, "source": {"type": "video", "id": "talk.mp4"},
 "status": "ok", "url": "/api/projects/p_9f2c41d0a7b3e815/assets/a_7c6b5a4938271605/media"}
```

- `kind` is `video`, `audio` or `image`. A picture has `duration_ms: null`; sound has no width or height.
- `source.type` is `import` (copied into the project, up to 10 GB), `job` (the light `base.mp4` of a recorded video's
  post) or `video` (a file on the Videos page, `GET /api/videos` `id`, read where it is).
- `status: "missing"`: the file was moved, changed or deleted, the folder is no longer watched, its drive is not
  there, or another post took the job's name. The clips stay and can still be saved. The media URL answers 404.
- `name` is for showing only. No response holds a path on the laptop.

### Errors

`{"detail": "..."}` with 400 (bad value), 401 (not paired), 404 (no such project, revision or asset file), 409 (stale
save, or a recording not processed yet), 413 (import too large), 415 (unsupported file). A stale save also has
`current_revision`:

```json
{"detail": "the project was saved somewhere else since you opened it", "current_revision": 5}
```

Nothing is overwritten on 409: the newer work stays on the laptop and yours stays in the page.

### Change events

`GET /api/events` (the existing stream) sends a new `{"version"}` after a project is created, saved, restored or
given an asset. It does not say which. Fetch the open project again and compare `revision`; also check the assets.

## Storage

`<jobs>/.projects/<id>/`: `revisions/000001.json …` (the highest number is the project), `assets.json`, `media/`,
and `graphics/<asset id>.json` (the code each graphic was drawn from).
It is outside the repo, inside the folder `INK_JOBS_DIR` and `jobs_dir` already choose, and has no `job.json`, so
jobs, the queue, the vault and notifications never see it. There is nothing to migrate: no job or vault item is read
differently or written to.

`GET /api/projects/{id}/assets/{asset_id}/thumb?at_ms=` is a small JPEG of a video at that second, for the timeline.

## Render, preview and export (milestone 2)

`capabilities` now has `render: true` and `renders: ["preview", "export"]`. The schema is still 1.

| Call | Body | Answer |
| --- | --- | --- |
| `POST /api/projects/{id}/renders` | `{revision, kind, own_audio?, mark?}` | the render |
| `GET /api/projects/{id}/renders` | | every kept render, newest first |
| `GET /api/projects/{id}/renders/{renderId}` | | the render |
| `GET /api/projects/{id}/renders/{renderId}/video` | | the MP4; `Range` works, `?download=1` saves it |

```json
{"id": "export-3f1c9a0b7d2e4c58", "kind": "export", "revision": 4, "state": "done", "share": null, "error": null,
 "width": 1920, "height": 1080, "duration_ms": 8000, "own_audio": [], "silenced": ["a_7c6b5a4938271605"],
 "url": "/api/projects/p_9f2c41d0a7b3e815/renders/export-3f1c9a0b7d2e4c58/video"}
```

- `revision` is the saved revision to draw, so save first. Later saves do not change a render.
- `preview` is half size and plays all sound, as the editor does. `export` is full size: 1920×1080, 1080×1920,
  1080×1080 or 1080×1350, 30 frames a second, H.264 and AAC, with no metadata. It is named `sequence-v4.mp4`.
- `state`: `queued`, `running` (`share` 0 to 1), `done` (`url` is set), `error`, or `interrupted` (the studio closed
  during it). Posting the same body again retries; when it is done, it answers at once.
- `mark: true` writes a small "Edited by iNK Studio" at the top of an export (left, or right when the speaker's face is in
  that corner). Left out, there is none. The page's export window has it ticked until the author unticks it, and remembers that.
- A `Top` layer slides in and out and a drawing of the studio that fills the screen dissolves, over `capabilities.ease` seconds,
  except at the ends of the video and where another one is there too (`projects.eased`; `workspace.js` has the same rule).
- Renders wait in the same line as every other job, one at a time. Each change sends `/api/events`.
- One finished video of each kind is kept per project. A newer one replaces it.
- A video can last up to 30 minutes. Errors: 400 (empty, too long, bad `kind` or `own_audio`), 404, 409 (missing media,
  named in `detail`). A render that fails says `see serve.log`, so that no answer holds a path.
- Rendering never approves, sends, or adds anything to the vault.

### Sound in an export

The sound of video assets is included at the clip's volume. **Sound files (`kind: "audio"`), the music included, are silent
unless their ids are in `own_audio`** or they come from the music library, which means the author says each one is their own reading. The studio does not
bundle songs.
`silenced` lists what was left out. The choice is per render and is not saved. Loudness is not normalised, so the
export keeps the levels of the preview.

### How it compares with the editor

Measured with made-up media in headless Chromium at 16:9: the flat colours, the colour bars and the filtered picture
were within 3 of 255 levels, and the line breaks, position, size and the middle of a Rise and a Fade matched. Known
differences:

- The word "Audio" that the preview shows over a sound clip is not drawn.
- The title's shadow is scaled from a canvas half the export's size, so it can look slightly different.
- An HDR recording is tone mapped as recorded-video edits are, which a browser may show differently.
- An HD video that does not say its colour space is read as BT.709, as Chrome does. Not checked on a phone.

## Edit proposals (apply or reject)

`capabilities` has `proposals: true`. A proposal never changes the project until it is applied.

| Call | Body | Answer |
| --- | --- | --- |
| `POST /api/projects/{id}/proposals` | `{base_revision, who, request, model?}` asks Claude or Codex | the proposal, `working` |
| `POST /api/projects/{id}/proposals` | `{base_revision, ops, summary?}` | the proposal, `ready` |
| `GET /api/projects/{id}/proposals` and `/{proposalId}` | | proposals, newest first, or one |
| `POST …/{proposalId}/apply` | nothing, or `{base_revision}`: the revision to put it in place of, when the timeline changed since it was made | `{proposal, project}`: a new revision |
| `POST …/{proposalId}/reject` | | `{proposal, project: null}` |

`who` is `claude` or `codex`; the installed ones and their models are in `GET /api/editors`.

```json
{"id": "e_5b0c2d9a41f78e36", "base_revision": 4, "who": "claude", "request": "Tighten the opening", "state": "ready",
 "summary": "Trimmed the first clip and moved the card first.",
 "ops": [{"op": "trim", "clip": "c_0a1b2c3d4e5f6071", "in_ms": 400, "out_ms": 1500}],
 "changes": {"name": null, "ratio": null, "added": [], "removed": [],
             "changed": [{"id": "c_0a1b2c3d4e5f6071", "before": {"in_ms": 0}, "after": {"in_ms": 400}}],
             "order_before": ["c_0a1b2c3d4e5f6071"], "order_after": ["c_0a1b2c3d4e5f6071"]},
 "result": {"name": "Made-up cut", "ratio": "9:16", "tracks": []},
 "sent": {"to": "Claude", "what": ["your request", "…"]},
 "activity": ["Asked Claude", "Checked 1 operation(s)"],
 "usage": {"input": 1200, "output": 90, "dollars": null}, "error": null}
```

(`before`, `after` and `tracks` are shortened here; they are whole clips and tracks.)

Operations, applied in order, all or nothing: `set_name {name}`, `set_ratio {ratio}`, `remove {clip}`,
`move {clip, after}`, `trim {clip, in_ms, out_ms}`, `split {clip, at_ms}`, `props {clip, props}`,
`add {after, asset_id, in_ms, out_ms, props?}`. `after: null` means first. In the same list, `new1`, `new2` name the
second halves made by earlier splits. Each result is checked like a save.

- **Claude and Codex cannot write text.** Their operations may not carry `text` or rename the project.
- `state`: `working`, `ready`, `failed` (`error` says why; an answer with no operations is one, and `error` starts "Nothing was changed."), `applied`, `rejected`, `interrupted`.
- Apply answers 409 if the project was saved since `base_revision`. Ask again from the new revision.
- Undo an applied proposal by restoring `base_revision`.
- **What leaves the laptop** is listed in `sent.what`: the request; the timeline, including the text on clips; each
  file's kind and length; the words heard in the videos and sounds on the timeline; and up to 16 small still frames from its
  videos, half spread evenly and half where the picture changes most, eight to a picture. No video or sound files, file names or project name.
- Words are heard on the laptop by the speech model the first time a request or a captioned render needs them, and
  kept in `<project>/words/<asset id>.json`. A ten-minute video takes a few minutes. The author's corrections are what is sent.
- It uses the author's own Claude Code or Codex sign-in, without tools, and one refused answer is asked for again.

### Animated edit

`POST …/proposals` with `{base_revision, who, animate: true, request?, model?, from?}`. `from` is the id of a `ready` proposal of
the same revision: the editor changes that suggestion, which stays as it is, and leaves a new one (also without `animate`). The editor cuts pauses and passages,
turns on captions when there are none, zooms, and draws graphics (see Layers) timed to the words. For up to 3 minutes
of video with speech. It is `working` for several minutes; the worker makes nothing else meanwhile.

- More fields: `animate`, `share` (0–1 while working), `graphics: [{start_ms, end_ms, idea}]`, `unsaid` (words in the
  graphics that nobody said), `misheard: [{asset_id, i, heard, maybe}]` (words the speech model probably got wrong: `PUT` the
  words endpoint with `maybe`, or with `heard` to keep it, and it leaves the list). `ops` is empty: `result` is the whole new timeline.
- `result` uses assets that `GET /api/projects/{id}` lists as soon as the proposal is `ready`. Reject removes those no
  saved revision uses, and stops an edit that is still working.
- With graphics on the timeline already, the editor gets its own plan back with the request, and the author's cuts stay.
- The graphics are a model's code and run only in the closed browser on the laptop; the page gets videos.
- What is sent: the request, the words heard, small stills with and without the graphics, and its earlier graphics. Two to four
  questions are asked, more when the model is "Both".

## Timeline strip, words, pauses and cancel

`capabilities` has `strip: {frames: 20, steps: [250, 500, …]}`, `words`, `pauses` and `cancel`. All under `/api/projects/{id}`.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /assets/{aid}/strip?every_ms=500&part=3` | | one JPEG, 20 equal tiles in a row; tile i is the video at `every_ms * (part * 20 + i + 0.5)`. `every_ms` is one of `steps`. 404 if not a video, or past its end |
| `GET /assets/{aid}/words` | | `{state, share, error, words}` |
| `POST /assets/{aid}/words` | | starts listening; the same object |
| `PUT /assets/{aid}/words` | `{i, text}` | the same object. `text: null` undoes the correction |
| `POST /assets/{aid}/captions` | `{in_ms, out_ms, style, pieces}` (the pieces as the page has them) | `{state, lines: [{text, start_ms, end_ms, from_ms, to_ms, piece, props, words: [{text, start_ms, at_ms}]}]}`: `start_ms` and `end_ms` count from `in_ms`, `from_ms`, `to_ms` and `at_ms` are times in the recording |
| `POST /tools/pauses` | `{base_revision}` | a proposal, `who: "studio"` |
| `DELETE /renders/{renderId}` | | 204: cancels a queued or running render, or removes a finished one |

- `state`: `none`, `queued`, `running`, `ready` or `error`; `words` is empty unless `ready`. Each word is
  `{i, text, heard, start_ms}`: `text` is the correction when there is one. An empty `text` leaves the word out of captions.
- A correction is one line of up to 80 characters. Corrections are kept in `<project>/words/<asset id>.fixes.json`;
  what was heard is never rewritten. Captions, exports and what Claude or Codex get use the corrected words. A
  correction in a captioned file gives the next render a new id.
- Ask for the captions of an unbroken stretch at once: clips where one starts where the last stopped (a split, a zoom) share
  their lines (`words.run`). A render is brought to about -16 LUFS with one steady gain, so volumes set by the author stay relative.
- Pause cutting uses what was heard. It cuts long pauses, "um"s and restarts inside each spoken video clip (gentler for a
  file over 2 minutes) with `split`, `trim` and `remove` operations, never text. It is `working` while the words are
  heard, then `ready`, or `failed` with an `error` that starts "Nothing was changed:".

## Caption styles and following the speaker

`capabilities` has `framing: true`. `ink/templates/sequence.html` is the reference for how captions look. `Clean` is up
to 8 words a line; `Punchy` up to 3, larger and shown in capitals by CSS; `Highlight` up to 5, with the word being said
marked from its `start_ms` to the next word's (the last until the line ends). `High` puts them at top 16% on 4:5 and
9:16, top 8% otherwise.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /assets/{aid}/framing?ratio=9:16` | | `{state, share, error, found, ease_ms, jump, moves}` |
| `POST /assets/{aid}/framing?ratio=9:16` | | looks for the speaker on the laptop; the same object |

- `moves` are `[ms in the file, x]`, empty unless `ready`: the middle of the view as a share of the picture's width,
  from that time on. `found` is false when no face was seen; `moves` is then the middle.
- The view at file time t is `x0 + sum((x_i - x_(i-1)) * step_i(t))`. When `|x_i - x_(i-1)| < jump`, `step_i` is
  `s*s*(3-2s)` with `s = clamp((t - t_i) / ease_ms, 0, 1)`; otherwise 1 from `t_i`, else 0. The picture covers the
  canvas (times zoom); with W its width and w the canvas's, its left edge is `max(0, min(W - w, W*x - w/2))`.
- A render with `follow` looks first when that was not done; if it cannot, or sees no face, it draws the middle.
- Kept in `<project>/words/<asset id>.framing.json`. In a recording over 10 minutes only the stretches the saved timeline uses are
  looked through, so the state is `none` again once a clip goes outside them.

## Moments and extract

`capabilities` has `moments: true`; without it, hide the feature. All under `/api/projects/{id}`.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /assets/{aid}/moments` | | `{state, share, error, moments}` |
| `POST /assets/{aid}/moments` | | starts looking (again, when `ready`), hearing the words first if needed; the same object |
| `POST /tools/extract` | `{asset_id, in_ms, out_ms, ratio, name}` | a new project, as `GET /api/projects/{id}` |

- `state`: `none`, `queued`, `running` (`share` 0 to 1, else null), `ready` or `error`. Each change sends `/api/events`.
- `moments`, best first and empty unless `ready`: `{start_ms, end_ms, why, text}`. `why` is a fixed phrase such as
  "tells a story", or `""`. `text` is the words said in it, with the author's corrections. A file under 2 minutes, or
  with little speech, is `ready` with `[]`.
- The model in `config.json` picks them; with none, longer pauses do. Kept in `<project>/words/<asset id>.moments.json`.
- Extract makes a project with one clip of that stretch, captions `On`, fit `follow` for a video wider than the ratio, else `cover`; `ratio` and `name` as in a new
  project. The asset keeps its id and what was heard. An imported file is hard-linked (copied if that fails). The
  project it came from is not changed. 400 bad value, 404 no such project, 409 missing media.

## Not built yet

- Deleting a project or asset, and pruning old revisions.
- A notification when a long render is done.
- Referencing a vault item, or the finished video of a non-recording job.
- Making a light copy of a format the browser cannot play (some HEVC `.mov` or `.mkv` files import or reference fine
  and then fail to preview, though they render).
- Transitions between clips, more kinds of track.

## Follow-up sizes (rough guesses, not measured)

Independent tracks, transcript alignment and isolated coded animation: several sessions. Assess WhisperX and Remotion
before estimating further. An MCP server can submit the same operations; it must not be allowed to send `text`.

## Frontend checklist (Codex, `ink/web/`)

1. On open, call `capabilities`; on 404, say that `ink serve` needs a restart.
2. Keep `project_id`, `revision`, and the track id in `studioSession`. List and reopen saved projects, and keep the
   open one in the address (`#/workspace/<id>`) so a reload comes back to it.
3. Replace `clip.asset` (array index) with `asset_id`, `start`/`end` with `in_ms`/`out_ms`, the flat look fields with
   `props`, `fade` with `fade_ms`, and the `card` asset with `asset_id: null`.
4. Import: send the `File` to `/assets` only when the author picks or drops it, and say that it is copied into the
   studio on the laptop. Play `asset.url`, never a blob URL. Studio recordings and Videos page files use `/reference`.
   For the AI panel, use `asset.source.slug` when `source.type` is `job`.
5. Save one request at a time (debounced or a button), sending the last answer's `revision`. Keep newer local edits
   when an answer arrives.
6. `api()` drops the status and body of an error, so handle 409 where you can read them. Offer: load the newer
   version, or save mine over it (send again with `current_revision`; the other one stays in History).
7. On an events message, refetch. Reload silently only when there are no unsaved edits.
8. Show `status: "missing"` in the bin and the preview.
9. Change the "Unsaved edits stay in this tab" wording and the `beforeunload` guard to match the real save state.
10. If the page starts to require this API, bump `API_VERSION` in `app.js` and ask Claude to bump `ink/server.py`
    (a test checks that they match).
11. Call the editor connected only after a browser saves a cut, reloads, and reopens it unchanged.

### Render and export (milestone 2)

1. Add Preview and Export buttons. Disable them while there are unsaved changes (or save first), and send
   `state.revision`.
2. Show `queued`, the `share` of `running`, `error` with a retry, and `interrupted`. Refetch the render on each events
   message, and list renders when a project opens so that a reload finds a running one.
3. Play a preview from `url`; offer an export as a download link with `?download=1`. Say which revision it is.
4. **Warn before an export leaves a sound out** (the author asked for this). The sounds at stake are the assets of
   `kind: "audio"` that a clip of the saved revision uses; work that list out from the project before posting. List
   them by name, unchecked: "This is my own reading". While any is unchecked, say that it will be silent in the
   exported video, though the preview plays it, and let the export go ahead. Send the checked ids as `own_audio`.
   The answer's `silenced` is what the server is leaving out: show those names beside the finished export too.
   A preview always has `silenced: []`.
5. Replace the "Project export is not available yet" wording.

### Edit proposals

1. In the AI Editor pane, offer "change this timeline" with the installed editors and their models (`/api/editors`),
   beside the older source-recording editor. Say which of the two each one changes.
2. Require a saved project (no unsaved edits). Before sending, show what is sent (the list above) and to whom, and ask.
3. Show `working`, `failed` with its error and a retry, and `interrupted`. Refetch on events; list proposals when a
   project opens.
4. For `ready`, show the summary and a readable list from `changes` (added, removed, changed, reordered, ratio), and let
   the author look at `result` in the preview without saving it. Then Apply or Reject. Nothing applies by itself.
5. After Apply, load the returned project and offer Undo (restore `base_revision`). On 409, say the timeline changed
   and offer to ask again.

