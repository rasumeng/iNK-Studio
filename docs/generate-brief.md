# Generate: screens for reels drawn by code

For Codex. Touch `ink/web/` only. The clickable prototype the author liked is `design/reels/index.html` (screens
`#reels`, `#generate`, `#plan`, `#result`). Follow its layout and wording, built from the app's own parts and tokens
(`app.css`), not its CSS. Any writing goes in, not only poems.

## What changes

1. **Reel entry (`#/reel`).** Today it opens the "From text" composer. Make it a choice: **Generate** ("Your words over
   moving pictures drawn by code") and **Plain text** ("One line at a time on paper"), which goes to today's composer at
   `#/reel/text`. Do not show Edit yet: it is not built.
2. **Compose (`#/reel/generate`).** Title (optional), your text, and "What should it feel like?" (optional, 300
   characters, placeholder such as "A slow, lonely night with rain"). A few prompt suggestions fill the field. Button:
   "Plan the reel". Keep a draft like the other composers. POST `/api/jobs` with
   `{text, title, content_type: "post.reel.scene", feel}`, then go to the job.
3. **Plan (the job screen when `content_type` is `post.reel.scene`).** Phone: preview first, then the plan. Desktop: the
   preview stays beside it.
   - **Live preview.** An iframe of `/template/scene.html`, 1080 x 1920, scaled like the present reel editor's. After it
     loads: `await frame.contentWindow.start(film)`, then `frame.contentWindow.seek(seconds)` from
     `requestAnimationFrame`. `film` comes from POST `/api/jobs/{slug}/preview` with `{}` or with unsaved changes; its
     length is `film.total`. `start` resolves to the numbers of lines that are too long to fit (normally `[]`): say which.
     Play, pause, a scrubber and the time. Do not autoplay when reduced motion is on. When `voice` in the answer is true,
     play `/api/jobs/{slug}/voice` with it and take the time from the audio element.
   - **Prompt.** The feel field and "Plan again" (`{scene: {feel, again: true}}`). If `scene.loose`, say that no scene
     matched closely. If `scene.by` is `rules` and the job `has_model`, say simple rules planned it because the model did
     not answer.
   - **One row per line:** the words (tap one to stress it; tap it again for none), the scene, the movement, its length.
     Scene and movement are selects filled from GET `/api/scenes` (`scenes[].id/name`, `moves[].id/name`). A line the
     author changed has `kept: true`: show "Kept", with a way to give it back (send `{}` for that line).
     Changing the text itself reuses the list editor that text reels have (`slides`), if that is simple; otherwise a
     textarea per line. Do not drop the ability to fix a word.
   - **"Use one scene for every line"** is worth having: a reel usually looks best with one or two scenes.
   - **Pace** (Slow, Natural, Quick), disabled with a short reason when there is a voice, which sets the timing.
   - **Voice.** "Record my voice": `getUserMedia` and `MediaRecorder`, with the lines visible to read from, a timer, stop,
     then "Use this" or "Record again". Also "Choose a recording" (file input, `audio/*,video/mp4`). POST the Blob as the plain
     body to `/api/jobs/{slug}/voice`; DELETE to remove it. Answers may be 400 with a readable `detail`, or 413.
     `scene.voice` is null or `{seconds, matched, poor}`. If `poor`, say the recording does not seem to match the text.
     Say what to do when the microphone is refused or missing (it needs HTTPS or localhost).
   - **Make the reel** is the one primary button: save any unsaved changes, wait for the job to finish, then POST
     `/api/jobs/{slug}/make`. It takes about a second and a half for each second of video.
4. **Result (same screen, `video` set).** The finished video first, then Approve, save, caption, songs and spelling as for
   text reels. "Change the plan" opens the plan again. After a change `state` is `planned` and `video` is empty until it
   is made again.

## API

- `job.state` has a new value, `planned`: the plan is ready to look at and nothing is wrong. Show "Plan ready" in lists.
- `job.scene`: `{feel, by, loose, pace, seconds, voice, lines: [{text, scene, move, strong, kept, at, seconds}]}`. `strong` is
  a word number in `text.split(whitespace)` from 0, or null. When something is wrong it is `{feel, lines: [], problem}`.
  It is missing while the job is busy.
- Changes: POST `/api/jobs/{slug}/changes` with `{title, caption, slides, breaks, scene: {feel, again, pace, lines: {"0": {scene, move, strong}}}}`.
  A line's entry replaces the author's earlier choice for that line, so send all the fields that should stay chosen.
  `template`, `look` and `reel` are refused for this type.
- POST `/preview` takes the same fields without `caption`, and saves nothing. It answers `{film, voice, slide_texts}`.
- Unsure spellings (`unsure`, `/fixes`) work as before. Text reels are unchanged.

## Rules

- Vault, project tiles and Home treat `post.reel.scene` as a reel (video player, tall cover).
- `textContent` only. No library, no build step. Leave `API_VERSION` in `app.js` as it is; Claude raises it at the end.
- 390 px and 1440 px, both themes, keyboard and screen reader labels, no horizontal scroll, targets of 44 px.
- To try it, make a temporary server on another port with `INK_JOBS_DIR` and `INK_VAULT_DIR` set to throwaway folders
  and made-up text. The author's own studio is running on 8765: do not touch it.
