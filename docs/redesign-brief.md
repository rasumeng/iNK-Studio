# Brief: the approved design, on every screen

The author approved `design/redesign/index.html` (on the laptop, not in Git) and wants the whole site like it, end to end,
not only the shell and Videos (built, see docs/videos-brief.md). Match the mockup's layout and look: designed for 1440 px,
wide layouts that use the space, real imagery, the same headings, cards, buttons and side panels as Videos. No screen may
still look like the old narrow phone column on desktop. 390 px and both themes must keep working.

Work in `ink/web/`, in passes, one screen group at a time, looking at screenshots after each:

1. **Home** (`#/home`): replaces "What do you have?". What needs attention (to check, ready to post, work running), the
   newest videos, clear ways to make something. Data: `/api/jobs`, `/api/vault`, `/api/videos`.
2. **Create** (`#/words`, `#/live`, `#/upload`, `#/compose`, `#/card`, `#/reel/...`): every way to make something shown by
   example, then the editor for it.
3. **Library** (`#/library`, `#/vault/<id>`, `#/making/...`): a visual grid with real aspect ratios, filters.
4. **Publish** (`#/post`): ready posts, accounts and time, what was scheduled and sent. Data: `/api/vault`, `/api/buffer`,
   `/api/sends`. Connection state visible, linking to Settings.
5. **Settings** (`#/settings`, `#/account...`): grouped sections across the width. **Connections**: TikTok and Instagram
   through Buffer (paste the Buffer key), shown as not connected, connected or needs attention. Never a username or password.
6. **Every screen reached from these** (`#/job/<slug>`: carousel, card and reel review, clip list, video editor, edit with
   Claude or Codex; `#/edit/...`; pairing, offline and error states): the same visual language and desktop layout.

Keep every feature, route and behaviour that exists now; this changes how screens look and are arranged, not what they do.
Do not add features the studio does not have (no analytics, no view counts). Do not change `ink/templates/` or anything
outside `ink/web/`: rendered posts must stay identical. Keep `ink/templates/look.js` previews working. `textContent` for all
data, 44 px controls, visible keyboard focus. Sample text must be fictional. If a screen needs data the API does not give,
leave that part out and say what is needed.
