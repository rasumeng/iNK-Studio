# Brief: the sidebar and the Videos page

The author approved the mockup `design/redesign/index.html` (on the laptop, not in Git). Build its first part for real in
`ink/web/`: the shell with the sidebar, and the Videos page. Match the mockup's look. Other screens keep working inside the
new shell and keep their present content; do not redesign them yet.

## Shell
Desktop first (1440 px): persistent left sidebar with Home `#/home`, Videos `#/videos`, Create `#/words`, Library `#/library`,
Publish `#/post`, Settings `#/settings`, the online dot and the light/dark switch. Under 720 px it becomes a bottom or top bar.
Old addresses keep working (`#/video` opens Videos). Create may stay the present Words screen plus a link to Something live
(`#/live`). Use the width: no narrow single column on desktop for Videos.

## Videos
- `GET /api/videos` → `{folders: [{id, name, path, missing, count}], videos: [{id, name, folder, bytes, changed, seconds,
  state, made: [{slug, title, kind}]}]}`, newest first. `changed` is in seconds. `seconds` may be null.
  `state`: `new` (Not used), `working`, `started` (In progress), `clips` (Clips ready), `posted`.
- `GET /api/videos/picture?id=` a JPEG (may be 404: show a drawn placeholder). Load lazily. `GET /api/videos/info?id=` →
  `{seconds}`, fetch it only for cards on screen whose `seconds` is null. `GET /api/videos/file?id=` for the player.
  Always `encodeURIComponent` the id.
- Grid of cards with picture, name, date, length, size and state; search by name; filters by state; show about 48 and a
  "Show more". Clicking a card opens a side panel (a full sheet on a phone): player, the actions, and "Made from this"
  linking to `#/job/<slug>`.
- Actions: nothing made yet → "Open in the studio": `POST /api/videos {id}` then go to `#/job/<slug>`; say that clips are
  found for videos over 2 minutes and shorter ones open in the editor, where Claude or Codex can edit up to 3 minutes. Do not
  show three separate buttons that would do the same thing. With something made → link to each, and "Start another".
- Add videos: drag and drop onto the page and a button. Each file: `POST /api/videos/add?name=<name>` with the file as the
  body, showing progress and Cancel (see how upload is done today). It only adds the video; nothing is made yet.
- Folders: list with counts and "Stop watching" (`POST /api/videos/folders/remove {id}`, nothing is deleted); "Watch a folder"
  with a text field for a pasted path (`POST /api/videos/folders {path}`), with a short hint on copying it from File
  Explorer. Both answer like `GET /api/videos`.
- Empty state: how to add the first video. Refresh states while something is working (there are progress events already).

Keep `textContent` for all data, 44 px controls, visible focus, both themes. Update `tools/shots.py` is not your job.
