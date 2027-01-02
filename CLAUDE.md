# iNK Studio

Local-first studio that turns any writing (quotes, tips, stories, poems) into carousel slides, quote cards or text
reels, with a caption and song picks. It is for general content, so word new features for any text, not only poems.
Python engine; slides are HTML/CSS rendered to PNG by headless Chromium (Playwright).

## Rules

- **Never change a poem's wording.** Only spelling is fixed, and every fix is recorded. Models choose
  positions (where slides break, which line to quote) and never return poem text. The one text a model writes is
  the reflective line in the caption: never on a slide, never copied from the poem, and the author can edit it.
- **Never commit private content**: poems, the signature, account handles. They live in the jobs folder
  (default `~/ink-jobs`, outside the repo) and in gitignored `config.json`. Tests use text written for the tests.
- **No real names, handles or file metadata in anything exported** (slides, captions, song lists).
- Never bundle audio. Popular songs are titles only and are added in the app that posts. The one music the studio downloads is
  a song the author picks from the free library (`ink/music.py`, CC BY 4.0) for a project; its credit always travels with it.
  Otherwise the only sound a reel may carry is a reading of its own text:
  the author's recording or a computer voice the author picked, kept in the job folder as `voice.wav`, or the sound of the
  video they uploaded; the vault gets only the finished video. Spotify links are
  search links made on the phone; `songs.txt` stays titles only.
- Accounts on the Profile page are labels only: no sign-in. Handles live in `<jobs>/profile.json` and leave the
  laptop only through the `/api/profile` endpoints, never in a job, vault or export.
- An edit (`jobs.request_changes`) may set the title, the caption, where slides break, the paper, how a slide is
  arranged (`look`), or a note the model reads for breaks. The author may also write the slides
  themselves (`slides`, saved as `own_slides`): that text is used exactly as typed and only redraws the slides. Nothing automatic
  ever changes the poem's words.
- Nothing posts on its own. `ink approve` only marks a job as approved. A post leaves through Buffer (`ink/buffer.py`)
  only when the author presses Send on that post: its slides or video and caption, nothing else. The Buffer key is in
  `config.json`, never in a log, error or answer. What was sent is in `<jobs>/sends.json` (channel ids, no handles).
- It must work with no model. A failed or invalid model answer falls back to the rules; the job can still be
  approved, and the next run asks the model again.
- `ink/render.py` and `ink/templates/ivory.html` are hashed into every carousel, so editing them un-approves
  finished posts. Change them only on purpose; put new looks in their own file, as `ink/card.py` does.
- The server listens on 127.0.0.1 only and every `/api` call needs the token in `<jobs>/.server-token`.
  The phone reaches it through `tailscale serve` (tailnet only). Never use Tailscale Funnel.
  Devices pair with one-time codes that expire in 10 minutes (QR in the terminal), never the token itself.
- Notifications go only to paired devices that asked for them, encrypted for that device, through the push services listed
  in `ink/notify.py`. They hold a title and a link, never the text of a post.
- Vault items are never edited after they are made, except `posted` in `post.json`.
- The phone app builds the page with `textContent`, never `innerHTML` with data.

## Layout

- `ink/poem.py`: spelling, units, rule-based slide breaks
- `ink/llm.py`: slide breaks and the caption's reflective line from a local Ollama model; `ink serve` starts Ollama
- `ink/render.py`, `ink/templates/ivory.html`: slides to PNG
- `ink/card.py`: quote cards (`post.single`), Ivory or Midnight
- `ink/reel.py`, `ink/templates/reel.html`: text reels (`post.reel.text`), a silent MP4 made with ffmpeg; the cover is `01.png`
- `ink/scene.py`, `ink/templates/scene.html`: generated reels (`post.reel.scene`), pictures drawn by code. The model picks
  scenes and movements from the menu in `scene.py` and never writes code. The job stops at `plan.json` until the author
  presses Make. Editing these two files un-approves finished generated reels
- `ink/clip.py`, `ink/templates/clip.html`: edited reels (`post.reel.clip`), a video the author recorded. The speech model
  hears the words, the local model names the kind of video, and rules in `clip.py` pick a style and suggest cuts. The job
  stops there until the author presses Make. `shows` are the cards and pictures the author put over it (in `pictures/`);
  only suggested from a spoken list, never added on their own. `part` is the stretch the author keeps; all of it
  is the default. `source.video` and `base.mp4` stay in the job folder; the vault gets only the
  finished reel. Editing these two files un-approves finished edited reels
- `ink/moments.py`: finds clips in a talk over 2 minutes (`finds.json`), a few minutes of it at a time. The model picks sentence
  numbers and a reason from a fixed list; rules do the rest. With `minute` (per recording,
  or for new ones in `usual.json`) every clip lasts over 60 seconds after its cuts, which TikTok's payouts need. Not hashed, so tune it freely. Each clip the author makes is a
  job of its own (`from` names the recording) with the video files hard-linked, so it lives on without the recording
- `ink/recording.py`: videos over 10 minutes (up to 2 hours) and videos picked on the laptop, which stay where they are. A long one gets a
  light copy to preview (`base.mp4`), is heard in pieces, and its clips are drawn from the original and keep only the words around them. Over 30 minutes
  it only gives clips. It also raises the limits in `clip.py` from outside. Not hashed: raise `DRAWN` to redraw finished clips on purpose
- `ink/shelf.py`: the Videos page: every recording in the watched folders (`video_dirs` in `config.json`), what was made
  from each, and its picture and length (cached in `<jobs>/.thumbs`). The recordings are only read
- `ink/frame.py`, `ink/data/yunet.onnx`: finds the speaker in a wide video (`frame.json`) so that it can fill the screen. Only where a face is gets saved
- `ink/editor.py`: Claude or Codex as the editor of a recorded video of up to 3 minutes, only when the author asks. It answers with
  one plan (`edit.json`: cuts by word number, a look, `shots`); the studio times it, draws stills, and lets it correct its work twice.
  `ink/helper.py` runs the author's own `claude` or `codex` program without tools; the studio never handles a sign-in. Only the
  words and some stills are sent, never the video or its sound. Captions stay the words that were heard, and words in a graphic
  that nobody said are listed. `ink/paint.py` and `ink/templates/graphics.html` draw it: the graphics are a model's code, so
  they run only in that closed browser (no network, no files, a time limit) and never on the phone. Editing `editor.py`,
  `paint.py` or `graphics.html` un-approves finished videos edited this way, and no others
- `ink/live.py`: marks moments while OBS records, over OBS's own WebSocket server on this laptop. The marks (`marks` in the job) become the first clips
- `ink/usual.py`: the usual look new videos start with (`<jobs>/usual.json`)
- `ink/stock.py`: free pictures and clips from Pixabay, only when the author searches or their request to the animated edit asks for real
  pictures (then the editor picks, `pictures` in `ink/motion.py`, and the author can swap it). Only the search words leave the
  laptop, the key stays in `config.json` (never in a log, error or answer), and the page each came from is saved with the post
- `ink/music.py`: free songs for a project from Kevin MacLeod's catalogue (incompetech.com), by mood. The local model picks the mood,
  rules rank the songs. Nothing about the project leaves the laptop. An export plays them without asking and lists `credits`. Songs
  listened to are kept in `<jobs>/.music`
- `ink/voice.py`: the author's recording and when each word is said (Parakeet, optional `[voice]` install)
- `ink/speak.py`: computer voices that read a generated reel (Pocket TTS, same install). Check a voice's own licence before
  adding it: some are non-commercial (`paid: False`)
- `ink/look.py`, `ink/templates/look.js`: the author's arrangement of a slide (move, resize, align, hide, paper).
  `look.js` also runs in the editor's live preview (`/template/slide.html`), so preview and PNG match. Only arranged
  posts are hashed with these files
- `ink/templates/edit.js`: typing and dragging on the slide in the live preview. The renderer never loads it and nothing
  is hashed with it, so put editor-only code there, not in `look.js`
- `ink/buffer.py`, `ink/web/post.js`: the Post screen and sending through Buffer
- `ink/launch.py`: `ink open`, `ink stop` and `ink shortcut` run the studio in the background (log in `<jobs>/serve.log`)
- `ink/profile.py`: account labels
- `ink/extras.py`, `ink/data/songs.json`: mood, caption, songs
- `ink/jobs.py`: job folders and stage caching; `ink/cli.py`: the `ink` command
- `ink/projects.py`: saved projects of the local editor (`<jobs>/.projects`), revision-checked, separate from jobs.
  Deleting one sets it aside in `.projects/.deleted`; only the author removes it for good. Contract in `docs/projects-api.md`. Its `layers` track is tied to recording time (`projects.placed`),
  `music` under the sound rule above
- `ink/sequence.py`, `ink/templates/sequence.html`: preview and export of a saved project. An export leaves sound files
  silent unless the author says each is their own reading. Never approved, sent or put in the vault. Not hashed:
  raise `DRAWN` to draw renders again. An export may carry a small "Edited by iNK Studio" (`mark`), on unless the author unticks it
- `ink/cuts.py`: moves a cut the studio made in a talk to where the picture and the sound jump the least, never over a word.
  `proposals.settled` uses it for every new pause, um or AI cut
- The `captions` track of a project holds single captions set apart (look, place, the author's wording); the rest stay automatic.
  The AI editor may change how captions look, where they sit and which words share one, never their wording
- `ink/motion.py`, `ink/templates/motion.html`: the animated edit of a project, the same idea as `ink/editor.py` for the timeline.
  Each graphic becomes a silent video asset (`source.type` `graphic`, its code in `<project>/graphics/`) and a layer. The code is a model's: it runs
  only in paint.py's closed browser, never on the page. Words in graphics that nobody said are listed. Words it thinks were misheard are only
  asked about (`misheard`): the captions change when the author says so. Not hashed, so tune the guide freely
- `ink/style.py`: the author's saved style (fonts by job, colours, caption colours, motion, habits; `<jobs>/style.json` over
  the built-in "Calm") and the other styles a project may choose (`style` in the project, `capabilities.styles`). The
  animated edit follows it and its graphics are held to it. Captions of projects are in Bricolage Grotesque in every style
- `ink/blocks.py`: ready-made shots of the styles (highlighted page, verse card, notebook card, torn paper, glowing line,
  huge word). The AI editor names one and the word numbers, the studio writes the code, so the words are the said ones.
  A style the studio made takes few drawings of the editor's own (`style.owns`). The camcorder style's REC light is drawn by `sequence.py`. A style also sets how captions look and may grade the footage (`style.GRADES`, drawn in `ink/sequence.py`)
- `ink/cutout.py`: cuts the speaker out of a project's video (Robust Video Matting, GPL-3.0, so it is downloaded to
  `~/.cache/ink-studio` when the author asks and never bundled), for layers with `behind`. Not hashed: raise `DRAWN` there to cut out again
- `ink/framing.py`: where the speaker is in a project's video (`fit` `follow`), with `ink/frame.py`
- `ink/proposals.py`: edit operations Claude or Codex propose for a project, applied only by the author. No operation from a
  model may carry text. Only what `SENDS` lists leaves the laptop
- `ink/words.py`: what is heard in a project's videos and sounds, for subtitles (clip prop `captions`), pause cutting and
  the AI edit; the author's corrections are kept beside it and never overwrite what was heard. It also keeps the
  moments to post on their own (`moments.find`); `projects.extract` makes one a project of its own
- `ink/vault.py`: approved posts copied to `~/ink-vault/YYYY-MM-DD_slug/` (setting `vault_dir`)
- `ink/server.py`: FastAPI server, one-job-at-a-time worker, SSE progress, pairing codes and QR
- `ink/notify.py`, `ink/web/sw.js`: a notification when work that took over 20 seconds is done, needs the author or failed; clips
  made together are one. Devices and the signing key are in `<jobs>/.push.json`; `.unfinished.json` lists what is
  running, so the next start can say what closing the studio cut short
- `ink/tailnet.py`: finds the Tailscale name and runs `tailscale serve` for `ink serve`
- `ink/web/`: the phone web app (plain HTML/CSS/JS, light Ivory and dark Midnight themes)

A job folder holds `original.txt`, `job.json`, `analysis.json`, `storyboard.json`, `slides/`,
`caption.txt` and `songs.txt`. A stage reruns only when its inputs change.

## Working with Codex

Claude does the backend and orchestrates; Codex does UI and UX design in `ink/web/` (rules in `AGENTS.md`).
**Codex decides every change to how the studio looks or works on screen, however small**: one button, one label or one
moved control goes to Codex too. An implementation with a part on screen is not done, and not merged, until Codex has designed
that part. Claude never ships a placeholder.

Hand it one task at a time with `tools/codex_ui.py`, then review the diff, run the tests and look at screenshots
before committing. The script never commits. From the ChatGPT app, Codex may commit `ink/web/` files on a `codex/<topic>`
branch; review it the same way (no poems, names or handles in images or sample text), then merge.

- Brief: the screen, the problem, what done looks like, and the API fields it may use. Attach a screenshot with `-i`
  only when the look matters.
- Screenshots: `tools/shots.py` captures any screen with made-up content, on phone and desktop in both themes.
- Show the author screenshots when UI work is merged; corrections come from them and go in a new pull request.
- Model: `gpt-6-luna` for small CSS or copy fixes, the default `gpt-6.2-sol` for most work, `gpt-6.3-astra` for
  designing a new screen.
- Corrections go to the same session with `--resume`; a new task starts a new one.
- Claude edits `ink/web/` itself only where nothing on screen changes: wiring, a crash, an API field or version.

## Merging

Merge your own finished pull requests into `main` for the author, so they can test right away; don't wait to be asked.
First: the tests pass, you have reviewed the diff, and there are no conflicts. Then say what merged and whether
`ink serve` needs a restart. Ask first only when it could lose their work or un-approve finished posts, or when they said to hold it.

## Commands

    .venv\Scripts\python -m pip install -e .[dev]
    .venv\Scripts\python -m playwright install chromium --only-shell
    .venv\Scripts\python -m pytest
