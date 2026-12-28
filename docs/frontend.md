# iNK Studio • Frontend handoff

48 views, panels and states across desktop and phone. Code anchors point to related existing routes or functions in ink/web/app.js. They do not guarantee every proposed control exists. New means a proposed addition. Later means outside the first release.

## Start here

Read CLAUDE.md first. Work in ink/web/: index.html, app.css, app.js, start.js (Start and its three ways in), clips.js and scenes.js. Keep one responsive plain HTML, CSS and JS client with FastAPI as the source of truth. Preserve hash navigation, pairing, progress events, fallback behavior and theme preferences. Verify API support before adding actions. Keep mockups containing author text outside Git. Use fictional fixtures. Build data-bearing nodes with textContent.

- Navigation • Start, Library and Settings, the same three on phone and desktop. The older addresses (#/new, #/projects, #/vault, #/profile) still open the screen that took their place. See docs/start-brief.md.
- Primary flow • Connect if needed → Start → what you have (a video, words, something live) → formats → processing → review → optional edits → renewed review → explicit approval → Library → export. Show one approval action. Never automatically publish.
- Return flow • Start, Carry on → appropriate job state. Library → saved revision → save again or manually mark posted. Never modify a Vault snapshot except posted status.
- Fidelity • Only logged spelling corrections may be automatic. Manual slide edits stay verbatim. Separate caption suggestions from source. Song titles only. Keep profile handles and identifiers out of output. Host must be reachable for production. Never claim offline generation.
- Visual direction • Warm ivory #FCFAF7, ink #181716, cobalt #2038ED, muted #605D59, line #DFDBD6. Use local EB Garamond for headings with italic emphasis, system sans for controls. Keep Midnight theme. Spacing 4/8/12/16/24/32/48 px. Card radius 16 px. Restrained shadows on paper imagery.
- Layout • ≥1100 px three review columns 24/50/26. 720–1099 px preview plus details with collapsible source. Below 720 px stacked review, sticky actions above safe area. Keep controls at least 44 px. Provide arrow buttons alongside swipe. Show focus, announce progress and respect reduced motion.
- Delivery • First implement shell, Home and recent projects using existing data. Then creation and production, review and editing, approval and Vault, preferences and recovery. Add proposed screens only after verifying dependencies.
- Verify • Test 360, 390, 768 and 1440 px, both themes, keyboard and touch. Exercise empty and populated Home, rejected pairing, disconnection during edits, app switching, model fallback, rejected edits, stale preview, approval and failed share. Run .venv\Scripts\python -m pytest. Report results and screenshots with synthetic content. Avoid changes to hashed rendering files.

## Access

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 01 | Connect|pairScreen|Enter a one-time code from the terminal|Open QR link or enter code|Expired code → new code |
| 02 | Connection lost|Offline|Inline status and retry|Keep form visible while reconnecting|Disable submissions until connected |
| 03 | Version mismatch|outdatedScreen|Explain server restart|Reload after host updates|Recheck compatibility |
| 04 | Install guide|New|Show phone pairing instructions|Platform-specific Add to Home Screen help|Browser mode remains usable |

## Workspace

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 05 | Start|startScreen|A video, Words, Something live, and up to 4 unfinished posts|Same, stacked|Empty → one line of text |
| 06 | Library|libraryScreen|Everything made, newest first, clips under their recording; All, To check, Ready to post, Posted|Same|An approved draft and its vault copy are one entry |
| 07 | Words|#words|One text, one or more of four formats|Same, stacked|Over 400 characters the card takes one line |
| 08 | A video|#video|Videos on the laptop, or upload one|Same|Empty → says where it looks |
| 09 | Something live|#live|Marks moments while OBS records|One large round button|OBS off or locked → says what to do |

## Compose

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 10 | Carousel draft|#compose|Title, poem, optional account label and preview|Stacked fields, keyboard-safe Continue|Empty input → inline message |
| 11 | Quote card|#card|Quote beside Ivory or Midnight preview|Preview above quote and style picker|Warn on overflow |
| 12 | Quote from carousel|#card|Start separate card from selected passage|Open prefilled card editor|Keep source untouched |
| 13 | Account picker|accountField|Optional dropdown|Selection sheet|Allow no label |
| 14 | Spelling review|New|Recorded original and corrected pairs|Expandable list with line context|No fixes → skip |
| 15 | Leave editor|New|Confirm discard or stay|Back gesture opens confirmation|Keep text on cancel |

## Production

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 16 | Waiting|#job/id|Show busy worker and project status|Compact waiting panel|Prevent duplicate submit |
| 17 | Processing|#job/id|Stage progress and completed steps|Live progress with return Home|Reopen same job on resume |
| 18 | Fallback|#job/id|Explain rules used if reported|Nonblocking notice|Review remains available |
| 19 | Failure|#job/id|Failed stage and safe recovery|Short reason with retry if supported|Preserve original |

## Review

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 20 | Carousel|#job/id|Original left, slide and strip center, details right|Swipe slides, thumbnails, details below|Show slide number and revision |
| 21 | Quote card preview|#job/id|Single preview with edit controls|Large card and Edit action|Hide carousel controls |
| 22 | Full preview|New|Fit or phone aspect, arrow keys, Escape|Tap to expand, swipe, close|Return to same slide |
| 23 | Source|New|Read-only original beside preview|Read-only sheet|Never overwrite original |
| 24 | Caption|#job/id|Editable via edit route, copy action|Expand and copy or edit|Show copy failure and manual selection |
| 25 | Music|songsList|Suggested titles only|Open Spotify search from title|No bundled audio |
| 26 | Edit in place|#job/id|Title, caption and elements edited on the review screen|Same screen, sticky Save bar|See docs/edit-post-brief.md |
| 27 | Slide text|#edit/id|Edit selected slide verbatim|Previous and next with text area|Keep exact user edits |
| 28 | Breaks|#edit/id|Choose boundaries between units|Tap separators between passages|Validate boundaries |
| 29 | Edit quote|#edit/id|Quote and style alongside preview|Stacked editor|Return to card preview |
| 30 | Revised preview|#job/id|Refresh changed output before approval|Return to edited slide|Never approve stale output |

## Approval and delivery

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 31 | Confirm approval|New|Confirm current revision and Vault copy|Bottom sheet with explicit Approve|Cancel returns to review |
| 32 | Approved|#job/id|Show Vault entry and export action|Open saved version|Approval never posts |
| 33 | Export|saveAll|Download ordered images and copy caption|Native share or save with fallback links|Retry incomplete saves |
| 34 | Approved posts|#library|In the Library under Ready to post and Posted|Same|Empty → explain approval |
| 35 | Vault detail|#vault/id|Immutable preview and export options|Swipe saved slides, copy, save|No edits to archived content |
| 36 | Posted flag|#vault/id|Manual status toggle|Mark posted or undo|Changes metadata only |

## Preferences

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 37 | Settings|#settings|Usual look for videos, accounts, notifications, appearance|Same|Account labels do not sign in |
| 38 | Add or edit label|#account/id|Platform and handle form|Full-page form|Never include handles in exports |
| 39 | Appearance|applyTheme|In Settings and in the header|Same|Ivory, Midnight or system |
| 40 | Recovery|New|Missing post or invalid link → Library|Back to Home and retry|No raw error dumps |

## Roadmap

| ID | View | Code anchor | Desktop | Mobile PWA | Edge case or constraint |
|---|---|---|---|---|---|
| 41 | Photo dump|Later|Import, reorder, crop and review gallery|Multi-select photos, drag or move buttons|Handle missing media |
| 42 | Image design|Later|Photo import, crop and text overlay|Touch crop and text sheet|Separate from existing quote cards |
| 43 | Reel setup|Text, generated and edited reels built (`#/reel`)|Turn any text into a reel|Paste text, pick paper|First line previewed at 9:16 |
| 44 | Reel editor|Built (the review screen; `clips.js` for recorded videos)|Watch and edit in place|Video or Edit, lines, pace, pauses, cover|One arrangement for all screens |
| 45 | Video delivery|Later|Render progress and MP4 review|Preview and save video|Retry interrupted render |
| 46 | Brand profiles|Later|Per-account visual style and caption voice|Profile presets|Keep author text protected |
| 47 | Linked publishing|Later|Connect, choose destination, preview, confirm, receipt|Authorization return and explicit confirmation|Revoked access and duplicate prevention |
| 48 | Long recordings|Built (up to 2 hours; over 30 minutes only clips)|Clip list, player with Start here and End here|Same|One finished video is at most 30 minutes |
| 49 | Clip list|Built (`clipList` in `clips.js`, `#/job/<slug>` of a video over 2 minutes)|Keep or skip each clip, play it in place, make many at once|Same rows, sticky Make bar|The whole video is at `/whole`; none found offers both ways on |
| 50 | Edit with Claude or Codex|Built (`clipEditor` in `clips.js`)|A request, who edits, what is sent; afterwards what it did and a box for changes|Same|On the edit page and the finished video; hidden when neither is installed; up to 3 minutes |

