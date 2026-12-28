# iNK Studio Engineering Handbook

A textbook about this codebase, for the developer who directed it and now wants to maintain, explain and rebuild it.

**Snapshot:** commit `c77b8fc` (`main`). Written from a targeted, read-only reading of the source. No code, tests or builds were run, so behaviour described here is what the code says, not what was observed.

**Status labels:** **Implemented** (in the code at this commit) · **Partial** · **Planned / absent** · **Unverified** (depends on an outside program or device that reading cannot confirm). "Inferred" marks a reason or risk that is my reading, not something the repository states.

Line numbers drift, so code is referenced as `file` + function.

**Contents:** 1 Overview · 2 Architecture · 3 Technology · 4 Repository · 5 Frontend · 6 Backend · 7 AI · 8 Data · 9 Execution flows · 10 CS techniques · 11 Security and reliability · 12 Decisions · 13 Skills · 14 Rebuilding · 15 Assessment · Answer key · 16 Glossary

---

## 1. Project overview

iNK Studio is a **local-first content studio**. One Windows laptop does all the work; a phone or browser is a remote control. It takes writing or recorded video and produces files ready to post.

| Input | Output | Content type id |
|---|---|---|
| Text | Carousel of 1080×1350 PNG slides | `post.carousel.text` |
| Short text (≤400 chars) | One quote card | `post.single` |
| Text | Silent 1080×1920 text reel | `post.reel.text` |
| Text + a "feel" | "Generated" reel: code-drawn pictures, optional voice | `post.reel.scene` |
| Recorded video (up to 2 h) | Edited vertical reel, or many clips | `post.reel.clip` |

Each comes with a caption and song titles. Approved posts are copied to a **vault** and can be sent through Buffer when you press Send.

**The mental model.** Every post is a **folder** that moves through **stages**. Each stage reads files, writes a file, and remembers a hash of what it read. Everything else (web app, AI models, renderers) either edits the folder's inputs or implements a stage.

```
input ──► stages (rerun only when inputs change) ──► review ──► approve ──► vault ──► (optional) send
```

**The engineering challenges**

1. **Fidelity.** AI is used heavily but must never rewrite the author's words.
2. **Determinism.** Models are random; renders must be repeatable and approval must mean "exactly this".
3. **Weak hardware.** A 4 GB GPU (per project notes) runs small models that cannot count characters or write animation code reliably.
4. **Remote access without a cloud.** A phone must reach the laptop without exposing it to the internet.
5. **Media at scale.** Two-hour recordings cannot be processed in one piece.
6. **Untrusted content.** Uploaded media, model output and model-written code all need containment.

Three kinds of processing, which you should always be able to tell apart:

| Kind | Meaning | Examples |
|---|---|---|
| **Generative AI** | A model produces new content | Caption line; Claude/Codex graphics code; computer voice |
| **AI-directed** | A model *chooses* among positions or menu items; code does the work | Slide breaks; scene and movement picks; clip picks; edit plan's cut list |
| **Deterministic media processing** | Same input, same rules, no model | Slide rendering, FFmpeg cuts, audio crossfades, rule-based breaks |

---

## 2. System architecture

**Style:** a **modular monolith** (one Python package, `ink/`) with a thin single-page web client, a **staged pipeline** over the file system, and **subprocesses** for heavy or external tools. There is no database, message broker or cloud backend.

```mermaid
flowchart LR
  subgraph Clients
    PWA["Web app (ink/web)\nplain JS"]
    CLI["ink CLI (cli.py)"]
  end
  subgraph Laptop["Laptop: one Python process"]
    API["FastAPI server.py\nauth, routes, SSE"]
    W["Worker thread\none job at a time"]
    J["jobs.py\nstage runner"]
    R["Renderers\nrender, look, card, reel, scene, clip, paint"]
  end
  FS[("~/ink-jobs\n~/ink-vault")]
  CH["Headless Chromium"]
  FF["FFmpeg / ffprobe"]
  OL["Ollama :11434"]
  ASR["Parakeet, Pocket TTS, YuNet\n(in process)"]
  HL["claude / codex\nprograms"]
  EXT["Buffer, Pixabay,\nweb push services"]
  OBS["OBS :4455"]

  PWA -- "HTTPS over tailnet or localhost" --> API
  CLI --> J
  API --> W --> J
  API --> J
  J <--> FS
  J --> R
  R --> CH
  R --> FF
  J --> OL
  J --> ASR
  J --> HL
  API --> EXT
  API --> OBS
```

**Boundaries**

| Boundary | Mechanism |
|---|---|
| Browser ↔ server | HTTP/JSON, raw request bodies for uploads, Server-Sent Events (SSE) for progress |
| Server ↔ pipeline | In-process function calls; a `queue.Queue` into one worker thread |
| Python ↔ Chromium | Playwright protocol; `page.evaluate` calls JavaScript in templates |
| Python ↔ FFmpeg | `subprocess`, pipes (JPEG/raw frames in, files or bytes out) |
| Python ↔ Ollama | HTTP on localhost |
| Python ↔ Claude/Codex | Child process, JSON lines on stdin/stdout |
| Python ↔ OBS | WebSocket on localhost |
| Phone ↔ laptop | `tailscale serve` HTTPS proxy to 127.0.0.1:8765 |

**Dependency direction** (read bottom-up when learning):

```mermaid
flowchart TD
  cli --> jobs
  server --> jobs & vault & buffer & notify & live & shelf
  jobs --> poem & extras & llm & voice & frame & moments & recording & editor
  jobs --> render & look & card & reel & scene & clip
  editor --> helper & paint & clip
  moments --> clip & llm
```

`jobs.py` is the hub: the one module that knows every content type. That is convenient and also the main source of complexity (chapter 12).

---

## 3. Technology stack

| Technology | What it does here | Why it fits | Alternatives |
|---|---|---|---|
| **Python ≥3.12** | Engine, server, CLI | ML and media libraries; one language for the backend | TypeScript/Node, Go (weaker ML) |
| **FastAPI + Uvicorn** | HTTP API, static files, SSE | Small, async, easy request streaming | Flask, Starlette alone, Django |
| **Playwright + Chromium** | Lays out HTML/CSS and screenshots PNGs and video frames | A browser is a free, excellent typesetting engine | Pillow, Cairo, Skia, Remotion |
| **HTML/CSS/SVG/Canvas** | Slide, reel, scene and graphics templates | Same files drive preview and export | Native canvas libraries |
| **FFmpeg / ffprobe** | Probe, scale, tonemap, cut, overlay, mix, encode | The standard media toolchain | GStreamer, PyAV, MoviePy |
| **Ollama** | Serves a local LLM (configured model e.g. `qwen3.5:4b`) | Private, free per call, JSON-schema output | llama.cpp, LM Studio, a cloud API |
| **onnx-asr + Parakeet** | Speech to text with timestamps (optional) | Runs locally on ONNX Runtime | Whisper, faster-whisper |
| **Pocket TTS** | Computer voices (optional) | Local, small | Kokoro, Piper |
| **YuNet (ONNX)** | Finds faces for reframing | Tiny, CPU-only | MediaPipe, OpenCV cascades |
| **NumPy** | Audio levels, crossfades, frame arrays | Vectorised math | `array` module (slow) |
| **pyspellchecker, codespell** | Conservative spelling fixes | Deterministic, explainable | LanguageTool, an LLM (would break fidelity) |
| **pywebpush / VAPID** | Encrypted web push | The web standard | Email, Telegram bot |
| **Tailscale** | Private network and HTTPS to the phone | No port forwarding, no public endpoint | Cloudflare Tunnel, VPN |
| **websocket-client** | Talks to OBS | OBS exposes WebSocket | OBS scripts |
| **qrcode** | Pairing QR in the terminal | | |
| **Vanilla JS** | Web client, no build step | No toolchain to maintain | React, Svelte, Vue |
| **pytest** | Tests in `tests/` | | unittest |

**Absent:** database, ORM, embeddings, vector store, retrieval, Docker, CI workflow, TypeScript, Remotion, HyperFrames, and a native desktop shell. A Tauri window appears in early planning only. Dependencies use `>=` ranges with no lockfile, so two installs can differ.

---

## 4. Repository anatomy

```
ink/
  cli.py          `ink` commands (new, run, approve, serve, open, stop, ...)
  server.py       FastAPI app, auth, Worker queue, SSE, pairing
  jobs.py         job folders, stage runner, hashing, edits, approval   <-- the core
  vault.py        immutable-ish copies of approved posts
  poem.py         spelling, text units, rule-based slide breaks
  extras.py       moods, pull quote, caption text, songs
  llm.py          all Ollama prompts, schemas and validation
  render.py       carousel PNGs      look.py   author-arranged slides
  card.py         quote cards        reel.py   text reels
  scene.py        generated reels    clip.py   edited video: cuts, captions, FFmpeg graph
  recording.py    long videos        frame.py  face tracking
  moments.py      clip finding       voice.py  speech recognition   speak.py  speech synthesis
  editor.py       Claude/Codex edit plan   helper.py  runs their programs   paint.py  sandboxed graphics
  shelf.py        list of watched videos   stock.py  Pixabay   usual.py  default look
  live.py         OBS marking        buffer.py publishing   notify.py  web push
  tailnet.py      Tailscale setup    launch.py background start/stop, Windows shortcuts
  profile.py      account labels
  templates/      ivory.html reel.html scene.html clip.html graphics.html look.js edit.js
  web/            index.html app.js start.js clips.js scenes.js live.js post.js sw.js app.css
  data/           songs.json, yunet.onnx        fonts/  (OFL licences)
tests/            one test_*.py per module (about 310 test functions)
tools/            codex_ui.py (delegates UI work to Codex), shots.py (screenshots)
docs/             design briefs, frontend.md
CLAUDE.md         project rules and layout (read first)    AGENTS.md  rules for Codex
```

**Warning on older docs:** `README.md` and `docs/frontend.md` describe three navigation places (Start, Library, Settings). `ink/web/index.html` at this commit has six tabs (Home, Videos, Create, Library, Publish, Settings). Trust the code.

**Reading order**

1. `CLAUDE.md`, `README.md`, `pyproject.toml`
2. `poem.py` and `tests/test_poem.py` (pure functions, easiest start)
3. `jobs.py`: `create_job` → `_hashes` → `run_job` → `approve`
4. `vault.py`
5. `render.py` + `templates/ivory.html`, then `reel.py`
6. `server.py`: `Worker`, `create_app`, `job_view`
7. `web/app.js`: `el`, `api`, `render`
8. `llm.py`
9. `clip.py`, `recording.py`, `moments.py`, `frame.py`, `voice.py`
10. `editor.py`, `helper.py`, `paint.py`, `templates/graphics.html`

---

## 5. Frontend engineering

### 5.1 Architecture

A **single-page application with no framework and no build step**. `index.html` holds a fixed shell (header, tabs, `<main id="view">`) and loads classic scripts in order: `scenes.js`, `clips.js`, `start.js`, `live.js`, `post.js`, `app.js`. They share one global scope, so there are no imports; load order is the dependency system. (Inferred trade-off: zero tooling, but no module boundaries and name collisions are possible.)

The "component hierarchy" is **functions that return DOM nodes**:

```
render()                         router
 ├─ startScreen / videoScreen / wordsScreen / libraryScreen / postScreen / settingsScreen
 └─ jobScreen → jobContent       review and editing
      ├─ slideCanvas             live preview in iframes
      ├─ reelPlayer / clipPlayer
      └─ clipList / clipEditor / clipPart / clipShows / clipTranscript   (clips.js)
```

The element factory in `app.js` is the whole templating system:

```js
function el(tag, attrs, ...kids) { /* class, text, on* listeners; strings become text nodes */ }
```

**Problem solved:** cross-site scripting. Titles, transcripts and captions are untrusted text. Because they enter the DOM through `textContent` and text nodes, `<script>` in a title is displayed, not executed. The only `innerHTML` uses in `web/` are fixed icons. Without this rule, one crafted string could act with the paired device's cookie.

### 5.2 Routing, state and lifecycle

**Hash routing:** the address after `#/` selects a screen (`#/library`, `#/job/<slug>`, `#/vault/<id>`). `hashchange` calls `render()`.

State lives in four places:

| State | Where |
|---|---|
| Truth about posts | The server; re-fetched on each render |
| UI memory | Module variables (`route`, `renderToken`, `reviewPosition`) |
| Preferences | `localStorage` (theme), `sessionStorage` (library filter) |
| Unsaved edits | The DOM itself (`.review[data-dirty="true"]`) |

`render()` shows four techniques worth mastering:

1. **Stale-response rejection.** `const mine = ++renderToken;` then, after awaiting, discard the result if `mine !== renderToken`. Without it, a slow earlier request can overwrite the screen you navigated to.
2. **No-op redraws.** `changed(key, data, refresh)` compares the JSON text with the last one and throws `Unchanged`, so live updates do not tear down images mid-load.
3. **Protecting input.** Refreshes are skipped while a draft is dirty; leaving asks to discard; `beforeunload` covers closing the tab; form routes are not redrawn on app switching.
4. **Disposal.** Screens with timers or players expose `dispose()`.

### 5.3 Communication

`api(path, options)` wraps `fetch` and converts failures into types: `Offline` (network), `NotPaired` (401), or `Error` with the server's message. `API_VERSION` (19) must match `server.py`; a mismatch shows a "restart the studio" screen, which prevents a new page calling an old server.

`connectEvents()` opens an `EventSource` on `/api/events`. The server sends only a **version number**; the client debounces 250 ms and re-fetches. This "invalidate, then pull" design means no state diffs can drift.

### 5.4 Live preview

`slideCanvas` loads the **same HTML template the renderer uses** in an `<iframe>`, scaled with a CSS transform (`ResizeObserver`), plus `look.js` and `edit.js` injected by `server.py::_template`. A second hidden iframe measures text fit without disturbing what you see. A transparent hit layer handles pointer drag and arrow keys. A `revision` counter plus `requestAnimationFrame` coalesces rapid edits.

**Why it matters:** preview equals export by construction. With separate preview code, line breaks would differ between screen and PNG.

`clips.js::clipPlayer` previews a cut video **without rendering it**: a `<video>` element seeks across the kept parts while a caption iframe is overlaid and CSS transforms imitate zoom and face-following. It is deliberately softer than the final.

### 5.5 Styling and PWA

`app.css` uses CSS custom properties on `:root`, overridden by `:root[data-theme="dark"]`; layouts switch by media queries (about 720, 900, 1100 px) and respect safe areas and reduced motion.

**PWA status: partial.** There is a web manifest, a home-screen icon and a service worker (`sw.js`), but the worker **only shows notifications**. It caches nothing, so the app does not work offline. That is consistent with a remote control for a laptop.

---

## 6. Backend engineering

### 6.1 Application factory

`server.py::create_app(config, run, token, pairing)` builds the app with its collaborators injectable. Tests can pass a fake `run`, so routes are testable without Chromium or models (**dependency injection**).

Route groups: pairing and health; jobs (`/api/posts`, `/api/jobs/{slug}/changes|preview|approve|run`); video (`/api/videos...`, `/api/jobs/{slug}/clips...`, `/edit`, `/voice`, `/pictures`); vault and Buffer; live marking; profile, settings, notifications; events; templates.

### 6.2 The worker: one job at a time

`Worker` owns a `queue.Queue` and one daemon thread.

- **Problem:** two Chromium renders or two model calls at once would exhaust a small GPU and RAM.
- **Mechanism:** request handlers only `submit()` folders and return at once. The thread calls `jobs.run_job`, which reports progress through an `on_stage(stage, share)` callback.
- **Change notification:** a `threading.Condition` plus a version counter. SSE generators block on `wait_change` and wake on progress, or send a keep-alive comment every 15 s. Streams close after 300 s and the browser reconnects.
- **Batches:** several jobs (e.g. 10 clips) share a batch so you get one notification.
- **Failure:** any exception becomes job state `error` with a message; the thread survives.
- **Crash recovery:** `.unfinished.json` records queued work. On next start you are told what was cut short. Jobs are **not** resumed automatically, but finished stages stay cached.

Without the single worker you would need locks around every GPU and browser use.

### 6.3 Derived job state

`job_view` does not trust a stored status. It computes one from facts:

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running
  running --> error
  running --> needs_you : unsure words
  running --> planned : video stops at a plan
  running --> ready
  planned --> queued : Make
  needs_you --> queued : words answered
  ready --> approved : Approve
  approved --> needs_run : input changed
  needs_run --> queued
```

(`needs_you` and `needs_run` are written `needs you` and `needs run` in code.) Deriving state from hashes means it cannot silently disagree with the files.

### 6.4 Processes and lifecycle

- `serve()` sets up Tailscale, starts Ollama if a model is configured, prints a QR code, and runs Uvicorn.
- `launch.py` runs that server detached (no console window on Windows, output to `serve.log`), checks `/api/health`, restarts an older version, and opens a paired browser. `make_shortcuts` writes Windows `.lnk` files through PowerShell, passing values in environment variables rather than splicing them into the script.
- This is the extent of the "desktop application": **a local web server with shortcuts**. No native window, tray or overlay.

### 6.5 Error handling conventions

- Domain errors are `ValueError` with a sentence a person can act on; routes map them to 400/404/409.
- External failures are translated (`helper._plain`, `buffer._request`, `live.Problem`).
- "Outcome unknown" is its own type: `buffer.Unsure`.
- Model failure is not an error: fall back to rules and mark the stage for retry.
- Long uploads stream in chunks with size limits, and blocking work moves off the event loop with `run_in_threadpool`. Without that, one large upload would freeze every other request.

---

## 7. AI and machine learning engineering

### 7.1 Inventory

| Capability | Model | Runs | Code | If it fails |
|---|---|---|---|---|
| Slide breaks | Ollama LLM | Local | `llm.break_by_model` | Dynamic-programming rules |
| Caption line | Ollama LLM | Local | `llm.caption_line` | Quoted line or title |
| Scene plan | Ollama LLM | Local | `llm.scene_plan` | `scene.plan_by_rules` |
| Video kind (vision) | Ollama multimodal | Local | `llm.video_kind` | Rules on speaking rate |
| Clip finding and labels | Ollama LLM | Local | `llm.video_moments`, `clip_kind` | Longest pauses |
| Speech recognition | Parakeet int8 | Local | `voice.listen` | Editing needs it; voice timing spreads words evenly |
| Speech synthesis | Pocket TTS | Local | `speak.read` | No voice |
| Face detection | YuNet | Local CPU | `frame.faces` | No face following |
| Video editor | Claude or Codex | **Cloud**, via local program | `editor.py`, `helper.py` | Local editing path remains |

**Absent:** embeddings, vector search, retrieval-augmented generation, fine-tuning, model tool calling, autonomous agents, long-term model memory. Do not claim any of them in an interview.

### 7.2 Inference basics

An LLM predicts the next token from a context window. **Temperature** scales randomness: 0 picks the most likely token, higher values explore. `top_p` restricts sampling to the most probable mass. `num_ctx` is the context size, `num_predict` the output cap, `seed` makes sampling repeatable. `llm._chat` POSTs to Ollama's `/api/chat` with `stream: False`, `think: False`, `num_ctx: 4096` (8192 for long transcripts) and a 300 s timeout, since a cold load can take minutes.

### 7.3 Structured output: constrain, then validate

`format=<JSON Schema>` asks the runtime to decode only schema-conforming JSON (**constrained decoding**). A schema guarantees *shape*, not *meaning*, so code checks again. `llm._check` requires starts that begin at 1, are integers in range and strictly increasing, and respect the slide limit. On failure the reason is appended as a new turn and the model gets **one** repair attempt:

```
prompt → answer → validate ─ok→ use
                     └─bad→ "That answer was invalid: <reason>" → answer → validate → else fallback
```

### 7.4 The central safety pattern: models pick positions, never text

The breaks prompt numbers the text units; the model returns `{"starts": [1, 4, 7]}`. Code slices the **original** units. A hallucination can produce a bad break but cannot alter a word. Without this design every output would need a diff against the source.

The same idea reappears as menu picks (`scene.SCENES`, `scene.MOVES`), sentence numbers (clips), closed label sets (`moments.WHY`), and word indices (the editor's `drop` and `strong`).

### 7.5 Compensating for a small model

- **It cannot count:** `_split_long` keeps the model's breaks and adds rule-based ones where a slide is too long.
- **It retells the text:** `caption_line` uses a three-step **prompt chain**: (1) name theme and open question; (2) write five *kinds* of caption from the theme only, never seeing the text; (3) pick the best, seeing both.
- **It invents claims:** `_good_line` rejects handles, hashtags, links, sweeping words ("no one", "everything"), copies of the examples and copies of the text.
- **It overreacts:** `scene_plan` keeps "breaks/scatters/fades" only when the line says something of the kind.
- **It praises everything:** clips are not asked "is this good?", only what kind they are.

These are **hybrid systems**: the model supplies judgement, deterministic code supplies guarantees.

### 7.6 Prompting and context management

Prompts state the task, the constraints, the output form, and that the supplied text is **data, not instructions** (prompt-injection mitigation; partial, and the schema plus validation limit the damage). Context is managed by truncation (`text[:10000]`, marked as a shortcut in a comment) and by **windowing**: `moments.stretches` reads about 170 s of talk at a time with 50 s of overlap so no moment is split at a boundary, then ranks and de-overlaps the picks.

### 7.7 Rhythm, tone and meaning

- **Rhythm** is heuristic: stanza gaps, repeated openings, sentence ends (`poem._start_penalty`), plus the model prompt. There is no metre or rhyme analysis.
- **Tone** is keyword counting: `extras.moods` scores words from `songs.json` and keeps two, else "reflective". It misses negation and irony ("no joy" counts as joy).
- **Meaning** comes only from the LLM theme step and Claude/Codex.

### 7.8 Speech, alignment and vision

- **ASR:** `voice.listen` cuts audio at the quietest point between 15 and 25 s, merges subword tokens into words, and keeps each start time.
- **Forced-alignment substitute:** `voice.match` aligns *known* text with *heard* words using `difflib.SequenceMatcher`, then interpolates unmatched words in proportion to length. Heard words set timing only, never text.
- **Timestamp repair:** `clip.settle` and `clip.sharpen` move marks out of silences and re-check doubtful cuts against audio changes.
- **Vision:** `frame.faces` decodes YuNet outputs at strides 8/16/32 and applies **non-maximum suppression** so one face is reported once. `camera` adds hysteresis so the view does not jitter.

### 7.9 Claude or Codex as editor

This is the one **orchestration** subsystem. It is a bounded **generate, check, revise loop**, not an autonomous agent.

```mermaid
flowchart TD
  A[Brief: words with numbers and times, request, face position, stills] --> B{two models?}
  B -- yes --> C[Director writes creative direction]
  B -- no --> D
  C --> D[Maker returns one JSON plan]
  D --> E{editor.clean valid?}
  E -- no, once --> D
  E -- yes --> F[film: apply cuts, time shots]
  F --> G[review: draw stills, measure problems]
  G --> H{round under 2 and plan changed?}
  H -- yes --> D
  H -- no --> I[edit.json: plan, unsaid words, usage]
```

- **Plan schema:** `drop` (word ranges to cut), `strong`, `style`, `theme`, and up to 40 `shots`, each with word range, layout (`full`/`split`/`corner`/`away`), zoom and HTML/CSS/JS.
- **Delegation:** `helper.ask` runs *your* `claude` or `codex` program. Claude runs with tools disabled, no settings, no session, in an empty temp folder; Codex with a read-only sandbox and the shell tool disabled. The answer is just text, so **there is no tool calling** by design. Whether those flags behave as intended depends on the installed program version (**Unverified**).
- **Privacy:** the words, request and stills leave the laptop. The video and sound do not.
- **Grounding check:** words shown in graphics that nobody said are recorded as `unsaid`. This reports; it does not block.
- **Models:** for Claude, Sonnet, Opus, or an Opus-directs/Sonnet-draws pair (default). Codex uses its program's own default (model choice for Codex is **planned**, in separate work).

**Agent or not?** An agent chooses actions and tools toward a goal in a loop with an environment. Here code fixes the sequence, the model has no tools and the loop has a hard bound. "AI-directed programmatic editing" is the accurate label.

---

## 8. Data and storage

### 8.1 The file system is the database

```
~/ink-jobs/                      working data (outside the repo)
  <slug>/ original.txt job.json analysis.json storyboard.json plan.json voice.json
          heard.json look.json frame.json finds.json edit.json
          source.video base.mp4 pictures/ voice.wav
          slides/{01.png..., reel.mp4} caption.txt songs.txt
  .server-token .push.json .unfinished.json profile.json usual.json sends.json serve.log .thumbs/
~/ink-vault/
  YYYY-MM-DD_slug/ post.json poem.txt caption.txt songs.txt slides/
  index.json
config.json   (repo root, gitignored: model, folders, signature, API keys)
```

Not every job has every file. **Why files:** one user, human-inspectable, hand-editable, trivial backup. **Cost:** no transactions across files, no queries, listing is a directory scan.

### 8.2 `job.json`

Key fields: `number`, `title`, `content_type`, `template`, `model`, `fixes`, `approved`, `requests`, edit fields (`breaks`, `caption`, `look`, `own_slides`, `clip`...), and the two that drive caching:

```json
"done":    {"analysis": {"in": "<sha256 of inputs>", "out": "<sha256>", "retry": true}},
"written": {"analysis.json": "<sha256 of what the studio last wrote>"}
```

Hand-edited JSON is shape-checked (`_shape_ok`) before anything is written.

### 8.3 Content-addressed stage caching

**Problem:** rendering and models are slow, and approval must be invalidated by real changes only. **Mechanism:** `jobs._hashes` builds, per stage, a SHA-256 of a canonical JSON (`sort_keys=True`) of every input, including the **hashes of the template and renderer files**. `_current` skips a stage if the stored hash matches and the output exists. It is the idea behind `make` and build systems, using content instead of timestamps.

Consequences:

- Editing `render.py` or `ivory.html` changes every carousel's `slides` hash and **un-approves finished posts**. That is why new looks go in new files.
- Model behaviour is not hashed, only the model name.
- `moments.py` is deliberately not hashed; `recording.DRAWN` is a manual cache-buster.

Three related rules: `_put` backs up a file you edited before overwriting it (`*.edited.json`); `_retry` re-asks a failed model only if that cannot destroy your own edits; `_done` clears `approved` when output changes.

### 8.4 Atomicity and file sharing

`_write` writes `name.tmp` then `os.replace` (atomic rename), so readers never see half a file; `replace` retries on Windows `PermissionError`. `vault.add` builds in `*.partial` then renames. Renderers build into a temp directory first.

`_share` **hard-links** video files into clip folders: two names, one set of bytes. This is safe only because of an invariant: *files are replaced, never modified in place*. Break it and editing one clip changes its siblings.

`vault/index.json` is a **materialised view**: rebuilt from `post.json` files and regenerated if missing or corrupt.

### 8.5 Lifecycle and metadata hygiene

create → run → edit/rerun → approve → vault copy → mark posted / send → delete job (the vault copy stays; `remove_job` renames first, then deletes).

Exports are scrubbed: `render.strip_png` keeps only pixel-related PNG chunks; FFmpeg uses `-map_metadata -1` and bit-exact flags on reel encodes; recordings are re-encoded.

---

## 9. End-to-end execution flows

### 9.1 Text to approved carousel (raw material to export)

```mermaid
sequenceDiagram
  participant U as Browser
  participant S as server.py
  participant W as Worker
  participant J as jobs.run_job
  participant M as Ollama
  participant C as Chromium
  U->>S: POST /api/posts (text, title, formats)
  S->>J: create_posts → create_job (folder, original.txt, job.json)
  S->>W: submit(folder)
  S-->>U: job views (queued)
  W->>J: run_job
  J->>J: analysis: fix_spelling, split_units, moods, pull_quote
  J->>M: break_by_model (else break_by_rules)
  J->>C: render_slides → ivory.html → PNGs
  J->>M: caption_line (else quote/title)
  J->>J: songs_for
  W-->>U: SSE version bump → GET /api/jobs/{slug}
  U->>S: POST /api/jobs/{slug}/approve
  S->>J: approve (refuse if stale)
  S->>S: vault.add → ~/ink-vault
```

Inside `render_slides`: `_fit_size` tries font sizes 54 down to 34 px and takes the **largest at which every slide fits**, using `setSlide`'s overflow check in the browser. All images are collected in memory before any file is written.

### 9.2 Editing and re-approval

`POST /preview` returns page data without saving. `POST /changes` → `request_changes` → `_apply` validates and records the edit, sets `approved=False`, and resubmits. Only stages whose hashes changed rerun: a caption edit does not redraw slides; new breaks do. `slides` (your retyped text) is used exactly as typed.

### 9.3 Recorded video to finished reel

```mermaid
sequenceDiagram
  participant U as User
  participant J as run_job
  participant F as FFmpeg
  participant A as Parakeet
  U->>J: choose video (create_clip: probe, job folder)
  J->>F: listen: make_base (vertical 1080x1920, HDR tonemap)
  J->>A: hear: words + quiet parts
  J->>J: look: kind → style; frame: face track; finds: clips if over 120 s
  J-->>U: stops at plan (cuts, captions, preview in browser)
  U->>J: adjust, press Make (make_video)
  J->>F: clip.render: select kept frames, zoom, overlay captions, join audio, loudnorm, encode
  J-->>U: slides/reel.mp4 + cover 01.png
```

Details that matter:

- **Cuts** (`find_cuts`): pauses, fillers, stutters, dead start and end. `kept_parts` converts to integer **frame** ranges so picture and sound stay aligned.
- **Audio** (`_cut_sound`): 30 ms sine/cosine crossfades borrowed from both sides of each cut prevent clicks and room-tone dropouts.
- **Filtergraph** (`render`): `select` + `setpts` rebuild the timeline; `_within` nests sums as a tree because FFmpeg rejects very long flat expressions; the graph goes in a script file to avoid Windows command-line limits.
- **Captions** are image layers overlaid with a concat list, not burned-in subtitle files.
- **Encoding:** H.264 CRF 20 with an 8 Mbit cap, AAC 192 k, loudness −16 LUFS, BT.709 tags.
- **Long recordings:** `make_light` builds a small preview copy, `hear` processes 8–10 minute pieces split at quiet moments using a memory-mapped file, and finals are drawn from the original.

### 9.4 Frame-based generated and text reels

A video is a function of time. `scene.film` produces timed lines; `scene.html::seek(t)` draws the frame for any `t` **with no dependence on earlier frames**. Python calls `seek(n / 30)`, screenshots, and pipes JPEGs into FFmpeg's stdin.

Because frames are independent, `scene.render` draws with several browser tabs in threads: chunk *k* goes to tab `k mod tabs`, each tab has a bounded `Queue(maxsize=2)`, and the main thread reads the queues round-robin. This preserves order, gives **backpressure** and needs no reorder buffer. Sound is muxed afterwards with the video stream copied.

`reel.py` optimises differently: only fade frames are screenshotted; a still screen repeats one JPEG.

### 9.5 Edit with Claude

`POST /api/jobs/{slug}/edit` → `jobs.ask_editor` → worker runs stage `edit` → `editor.work` (7.9) → `edit.json`; `editor.render` then cuts the video, `paint.draw` composites speaker, graphics and captions in a sealed browser, and FFmpeg encodes. If the edit stage raises, `_forget_ask` removes the request so the video can still be made or asked for again.

**Phone to laptop, in one line:** pairing sets a cookie; every later request travels phone → Tailscale (WireGuard) → `tailscale serve` (TLS) → 127.0.0.1:8765; progress returns over SSE, or web push when the app is closed.

---

## 10. Computer science and engineering techniques

### 10.1 Dynamic programming: slide breaking

`poem._solve` partitions *n* units into slides minimising total cost, like TeX line breaking:

```
best[0] = 0
best[end] = min over start < end of
            best[start] + ((size(start,end) - ideal)/ideal)² + penalty(start)
```

Prefix sums give each size in O(1); total time O(n²). Multi-unit slides over the limit are forbidden. `penalty` rewards a stanza break and punishes splitting repeated openings or unfinished sentences. If more than 19 slides result, limit and ideal grow by 25% and it solves again. Greedy filling would leave an ugly last slide; this optimises globally. It is **optimal substructure and overlapping subproblems** from your algorithms course.

### 10.2 Catalogue

| Concept | Where |
|---|---|
| Edit distance (distance 1 test) | `poem._one_edit` |
| Divide and conquer | `poem._cap_length` |
| Memoisation | `functools.cache` on dictionaries |
| Sequence alignment + interpolation | `voice.match` |
| Hashing for cache invalidation | `jobs._hashes` |
| Finite-state derivation | `server.job_view` |
| Pipeline with incremental builds | `jobs.run_job` |
| Producer–consumer, work queue | `server.Worker`, `scene.render` |
| Condition variables | `Worker.wait_change` |
| Publish/subscribe | SSE, web push |
| Exponential backoff | `buffer._upload`, `notify.WAITS` |
| Interval arithmetic | cuts and kept parts in `clip.py` |
| Balanced expression tree | `clip._within`, `frame.crop` |
| Percentile thresholding, signal windows | `clip.quiet_parts` |
| Non-maximum suppression | `frame.faces` |
| Hysteresis, smoothstep easing | `frame.camera`, `frame._eased` |
| Binary format parsing | `render.strip_png` (length-type-data-CRC chunks) |
| Hard links, memory mapping, atomic rename | `jobs._share`, `recording.hear`, `jobs._write` |
| Challenge–response authentication | `live._answer` |
| Sandboxing, capability restriction | `paint.py`, `helper.py` |
| Graceful degradation | every model call |
| Dependency injection, injectable clock | `create_app`, `Pairing(clock=...)` |

**Paradigms:** mostly procedural and functional modules passing plain dicts; few classes (`Worker`, `Pairing`, `Push`, `paint.Page`, `paint.Frames`). That keeps data serialisable, at the cost of no static schema. **Computer organisation** shows up in GPU contention, subprocess pipes, memory-mapped audio and integer frame arithmetic.

---

## 11. Security, privacy and reliability

### 11.1 Trust boundaries

1. Network → server. 2. Uploaded media → FFmpeg. 3. Text → model. 4. Model output → code and pixels. 5. Laptop → outside services.

### 11.2 Protections (implemented)

| Threat | Protection |
|---|---|
| Internet or LAN access | Binds 127.0.0.1; `tailscale serve` only; warns if Funnel is on |
| Unauthenticated API use | Every `/api/*` except health needs the token (bearer or cookie), compared with `secrets.compare_digest` (resists timing attacks) |
| Leaked QR photo | Single-use 96-bit codes, 10-minute expiry |
| CSRF | Cookie is `HttpOnly`, `SameSite=Strict`, `Secure` on HTTPS |
| Path traversal | `job_folder` rejects separators; vault ids match a regex; slide names must be digits; upload names are rebuilt |
| Malicious media (playlists that open other files or URLs) | `-format_whitelist`, `-protocol_whitelist file` |
| Disk or memory exhaustion | Size limits on video, picture, voice |
| XSS | `textContent` only |
| Server-side request forgery via push | Endpoint host must be a known push service, HTTPS, port 443 |
| Model-written code | New browser context, all requests aborted except page, fonts, this video's frames; CSP `default-src 'none'`; DNS mapped to nothing; downloads and service workers blocked; 4 s per evaluation; never sent to the phone |
| Prompt-driven side effects | Claude/Codex run without tools in an empty folder |
| Double posting | Lock, send log, explicit `again`, `Unsure` result |
| Privacy leaks in exports | Metadata stripping; no handles in jobs or vault |

`paint.py` is **defence in depth**: each layer assumes another may fail. It still relies on Chromium being patched.

`graphics.html` also replaces `Math.random`, `Date.now` and timers and drives CSS animations by setting `currentTime`, so model code renders deterministically.

### 11.3 Credentials

The server token (`.server-token`), push signing key (`.push.json`) and API keys (`config.json`) are **plain files** protected only by your Windows account. They are gitignored or outside the repository. The studio never handles your Claude or Codex sign-in; an optional API key is passed to the child process in its environment.

### 11.4 Weaknesses and failure scenarios

Found by reading; none reproduced (**inferred**).

1. **Check-then-act races.** Sync routes run in a thread pool. `changes`, `approve` and others check "not busy" without a lock, and `job.json` is read-modify-written; two requests (or CLI plus server) could lose an update. `_write` also uses one fixed temp name per file. Only some routes use `clips_lock`.
2. **Job numbers** are `max + 1` without a lock.
3. **One token for everything.** The cookie *is* the master token, lives 400 days, and one device cannot be revoked; delete `.server-token` to revoke all.
4. **No Content-Security-Policy on the app page** itself; XSS protection rests on coding discipline.
5. **Prompt injection** is mitigated, not solved. A transcript could steer an edit plan; the sandbox limits what that can do, but not what words appear.
6. **One queue:** a ten-minute AI edit delays a quick slide job.
7. **Laptop asleep or off** means no service; unfinished work is reported, not resumed.
8. **Unpinned dependencies** and no CI: an upstream release could break an install, and tests run only when someone runs them.
9. **Buffer uploads** read the whole file into memory and stop at 100 MB.
10. **External program flags** (`claude`, `codex`) may change between versions.

---

## 12. Engineering decisions and trade-offs

"Documented" means stated in `CLAUDE.md`, README or code comments.

| Decision | Reason | Gain | Cost / alternative |
|---|---|---|---|
| Local-first | Documented | Privacy, no hosting bill | One machine; alternative: cloud service with accounts |
| Models pick positions only | Documented | Fidelity guarantee | No AI rewriting |
| Must work with no model | Documented | Robust | Two paths to maintain |
| HTML + headless Chromium | Partly documented (preview matches PNG) | Great typography | Heavy dependency; Pillow is lighter but weak at layout |
| Own FFmpeg + browser pipeline, no Remotion | Project notes | No Node toolchain | You maintain timing and parallelism |
| Scene menu instead of model-written animation (local) | Documented | Reliable output | Limited variety |
| Model-written graphics (Claude/Codex) | Documented sandbox | Creative range | Cost, latency, security surface |
| Files as database | Inferred | Simple, inspectable | Concurrency, querying; SQLite would be the next step |
| Hash design files into stages | Documented consequence | Approval means these pixels | Refactors un-approve posts |
| Single worker | Documented (GPU, Chromium) | No contention | No priority or cancellation |
| SSE, not WebSocket | Inferred | One-way, auto-reconnect | No client-to-server push |
| No JS framework | Documented (plain HTML/CSS/JS) | No build | Large files |
| Run user's `claude`/`codex` | Documented | Uses existing sign-in | Cannot be offered to other users this way; use API keys then |
| Buffer for posting | Project notes | No platform app review | Third party, limits |

**Technical debt** (inferred unless marked):

- `jobs.py` (~1,500 lines) branches on content type in many functions (`_hashes`, `run_job`, `_apply`). A **strategy/registry** with one object per content type, each declaring stages, inputs and runner, would localise change.
- `app.js` (~1,900 lines) and global scripts; ES modules would add boundaries without a build.
- Untyped dicts everywhere; `TypedDict` or Pydantic models would document schemas.
- Stage lists duplicated between `jobs.py` and `app.js`.
- Repeated screenshot-retry and PNG-writing code across renderers.
- Stale README and `docs/frontend.md` navigation.
- Comments beginning `shortcut:` are **documented** debt with an upgrade path; search for them.

**Is it an "AI OS" or agent?** No. It is a local creative application with a web interface, a production pipeline, and AI components at specific decision points.

---

## 13. Skills and competency inventory

The first four columns describe the **project**. None of it shows **your mastery**: you directed and tested the product, but the handbook cannot observe what you can write unaided. Treat every skill as unproven until you finish its exercise.

| Skill / technology | Concept | Where | Understand | Exercise (no AI) |
|---|---|---|---|---|
| Python modules | Packaging, entry points | `pyproject.toml`, `cli.py` | How `ink` becomes a command | Package a tiny CLI |
| REST with FastAPI | Verbs, status codes, middleware | `server.py` | 400/401/404/409/413 | CRUD API with token middleware |
| Threads and queues | Producer–consumer, conditions | `Worker` | Why one consumer | Write a queue with SSE progress |
| Incremental builds | Content hashing | `jobs._hashes` | What must be in a hash | Three-stage cached pipeline |
| File atomicity | Rename semantics | `jobs._write` | Torn writes, races | Fix a lost update with a lock |
| Dynamic programming | Optimal partition | `poem._solve` | Recurrence, complexity | Re-derive and implement it |
| Text processing | Regex, Unicode | `poem.py` | Why abbreviations break splitting | Sentence splitter with tests |
| LLM integration | Sampling, schemas, repair | `llm.py` | Shape vs meaning | Classifier with validation and fallback |
| Prompt engineering | Chaining, grounding | `caption_line` | Why hide the text in step 2 | Build and compare 1-step vs 3-step |
| LLM security | Injection, least privilege | `helper.py`, `paint.py` | Defence in depth | Threat-model an edit request |
| DOM programming | Events, rendering, XSS | `app.js` | Stale renders | Hash router with `textContent` |
| CSS layout | Flex, grid, variables | `app.css`, templates | Fit and overflow | Auto-fit text card |
| Headless browser | Automation | `render.py` | `evaluate`, fonts | HTML-to-PNG tool |
| Video engineering | Frames, codecs, filtergraphs | `clip.py`, `reel.py` | fps, pts, CRF, pixel formats | Cut silences with FFmpeg |
| Audio DSP | Samples, dB, crossfade | `quiet_parts`, `_cut_sound` | Sample rate maths | Silence detector |
| ML inference | ONNX, pre/post-processing | `frame.py` | NMS, tensor layout | Run a detector, draw boxes |
| Speech alignment | Sequence matching | `voice.match` | Interpolation | Align a script to timestamps |
| Networking | Loopback, TLS proxy, VPN | `tailnet.py` | Why not bind 0.0.0.0 | Serve a local app over Tailscale |
| Authentication | Tokens, cookies, pairing | `server.py` | CSRF, expiry | One-time pairing flow |
| Testing | Fakes, injected clocks | `tests/` | Testing without models | Test `Pairing` expiry |
| AI-assisted engineering | Review, delegation | `tools/codex_ui.py`, `AGENTS.md` | Scoping and verifying agent work | Review a diff and explain every line |

---

## 14. Rebuilding the application

Build a vertical slice first, then widen. Write tests at every stage. Do not look at the original until you have tried.

| # | Build | Prerequisites | Done when you can explain |
|---|---|---|---|
| 1 | Text units, spelling log, rule breaks (greedy, then DP) | Python, regex, DP | Why DP beats greedy |
| 2 | HTML template → PNG with auto-fit | CSS, Playwright | Fit search, font loading, metadata |
| 3 | Job folders, hashed stages, CLI | Files, hashing | Why hashes beat timestamps |
| 4 | Approve and vault | Atomic rename | What makes approval trustworthy |
| 5 | FastAPI, one worker, SSE | HTTP, threads | Race conditions you introduced |
| 6 | Vanilla web client with preview | DOM, async | Stale renders, XSS |
| 7 | Token auth, pairing, Tailscale | Security basics | Threat model |
| 8 | Ollama breaks with validation and fallback | LLM basics | Constrain then validate |
| 9 | Text reel: frames piped to FFmpeg | Video basics | fps, H.264, pixel format |
| 10 | `seek(t)` scenes, parallel tabs | Canvas, queues | Determinism, backpressure |
| 11 | Speech recognition and word timing | ONNX, alignment | ASR limits |
| 12 | Cut list → edited video with captions | FFmpeg filtergraphs | Frame/sample alignment |
| 13 | Clip finding, long recordings | Windowing | Context limits, memory mapping |
| 14 | Face tracking and reframing | CV basics | Smoothing and hysteresis |
| 15 | Model-directed edit with sandbox | Stages 8–14, web security | Why each layer exists |
| 16 | Push, publishing, OBS | Web APIs, WebSocket | Idempotency and unknown outcomes |

Stages 1–6 are a complete, respectable project. Stop there, explain it aloud, then continue.

---

## 15. Knowledge assessment

### Conceptual
- C1. Why can a model not change your wording during slide breaking?
- C2. What is the difference between JSON-schema constraint and validation?
- C3. Why does editing `ivory.html` un-approve posts?
- C4. Why is `seek(t)` better than letting animations play while recording?
- C5. Why does the server listen on 127.0.0.1 when a phone must reach it?

### Debugging
- D1. A new model is configured; slides do not change on `ink run`. Where do you look?
- D2. After you fix a typo in one clip's `heard.json`, a sibling clip changes too. What invariant was broken?
- D3. The page shows "restart the studio" after a pull. Why?
- D4. A reel's audio drifts ahead of the picture after many cuts. Which conversion would you check?
- D5. Two quick taps on Save lose one change. Explain and fix.

### Coding
- P1. Add a penalty so a slide never ends on a line ending with a colon.
- P2. Add a per-job lock around read-modify-write of `job.json`.
- P3. Add negation handling to `moods`.
- P4. Add a `/api/jobs/{slug}/cancel` design: what can be cancelled safely?

### Architecture
- A1. How would you support a second, desktop worker machine?
- A2. When would you move to SQLite, and what stays as files?
- A3. Refactor content types into a registry. What is the interface?
- A4. What changes if other people use the product?

### Interview
- I1. "Describe a system where you made an unreliable model reliable."
- I2. "How do you run untrusted code to produce video?"
- I3. "Is your project an AI agent?"
- I4. "Walk me through what happens between pressing Make and getting an MP4."

---

## Answer key

- **C1.** It returns unit numbers; code slices the original text.
- **C2.** Constraint shapes tokens; validation checks meaning (ranges, order, limits).
- **C3.** Design file hashes are inputs of `slides`; a rerun clears `approved`.
- **C4.** Each frame depends only on `t`: repeatable, never drops frames, parallel.
- **C5.** `tailscale serve` runs on the laptop and proxies to loopback; nothing else can connect.
- **D1.** Check `data["model"]` in `job.json` (copied at creation), then `update_options`, then whether your breaks or note override.
- **D2.** A hard-linked file was written in place; replace it instead. Note that your manual editor may write in place, breaking the link invariant.
- **D3.** `API_VERSION` differs: old server process, new page.
- **D4.** Seconds → frames → samples (`48000 // 30` samples per frame); variable frame rate input not normalised.
- **D5.** Concurrent read-modify-write; lock per job, or serialise mutations through one thread; use unique temp names.
- **P1.** In `_start_penalty`, add cost when `previous["text"].rstrip().endswith(":")`; a soft penalty discourages, a hard rule belongs in `_solve`. Test both.
- **P2.** Keep a lock dictionary keyed by folder; wrap read → apply → save. A thread lock does not cover the CLI process; that needs a file lock.
- **P3.** Skip a mood word within two tokens after "no/not/never"; add tests; note this is still crude.
- **P4.** Queued jobs: remove safely. Running jobs: cooperative flag checked between stages and chunks, kill child processes, rely on temp-then-rename.
- **A1.** A job protocol with leases, artifact transfer, idempotent stages; identical design files or hashes disagree.
- **A2.** When you need queries or concurrency: metadata and queue in SQLite, media stays on disk.
- **A3.** `stages(data)`, `inputs(stage)`, `run(stage, context)`, `validate_edit(changes)`, `export_files()`.
- **A4.** Per-user auth and isolation, API keys instead of personal sign-ins, quotas, storage, abuse handling, licences.
- **I1.** Schema, validation, one repair, rules fallback, positions-only output; cite `llm._check`.
- **I2.** No network, CSP, request allow-list, time limit, no filesystem, output is pixels only; admit browser-bug risk.
- **I3.** No. Fixed bounded loop, no tools, human trigger and approval.
- **I4.** Route → stage check → worker → `run_job` → cut frames and audio → overlay captions → encode → atomic replace → SSE/push.

---

## 16. Glossary

- **Atomic rename:** a file swap that readers see entirely before or after.
- **ASR / TTS:** speech to text / text to speech.
- **Backpressure:** a slow consumer making producers wait.
- **Backoff:** waiting longer between retries.
- **Constrained decoding:** limiting which tokens a model may emit so output matches a schema.
- **Context window:** the tokens a model can consider at once.
- **CRF:** constant rate factor; H.264 quality setting, lower is better and larger.
- **CSP:** Content-Security-Policy, browser rules on what may load or run.
- **CSRF / XSS / SSRF:** forged cross-site requests / injected script / tricking a server into calling a chosen address.
- **Filtergraph:** FFmpeg's graph of video and audio operations.
- **HDR tonemapping:** converting high dynamic range to standard range.
- **Hard link:** a second directory entry for the same file data.
- **Idempotent:** safe to repeat with the same effect.
- **LUFS:** perceived loudness unit.
- **Mux:** packing video and audio streams into one file.
- **ONNX:** portable model format with its own runtime.
- **PWA:** web app installable like an app.
- **Quantisation:** storing weights in fewer bits (int8) to save memory.
- **SSE:** one-way server-to-browser event stream over HTTP.
- **Stage:** one cached step of a job.
- **Tailnet:** your private Tailscale network.
- **VAPID:** keys identifying the sender of web push.
- **Vault:** the store of approved posts.

---

## Gaps and what to inspect next

Not read, or only skimmed, so verify before relying on detail:

- Most of `web/app.js`, `clips.js`, `start.js`, `scenes.js`, `live.js`, `post.js`, `app.css`.
- `jobs._apply` and the other edit and clip helpers; `card.py`, `shelf.py`, `stock.py`, `profile.py`, `usual.py`, `cli.py` internals.
- `templates/` beyond `ivory.html` and parts of `scene.html`, `clip.html`, `graphics.html`; `look.js`, `edit.js`.
- `paint.py` drawing loop, `editor.film/review`, `clip.plan/captions/sharpen`.
- Test contents, so coverage quality is unknown.
- Runtime behaviour, performance, iPhone behaviour and the current flags of external programs.

Unmerged work on other branches is not described.
