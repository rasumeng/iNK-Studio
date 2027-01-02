# Codex in this repo

Read `CLAUDE.md` first; its rules apply to you too, above all: never change a poem's wording, and never commit
poems, the signature or account handles.

- Your job is UI and UX design: `ink/web/`. Claude does the backend (the rest of `ink/`, tests, tools).
- You decide every change to how the studio looks or works on screen, however small, even one button. When Claude builds
  something with a part on screen, it asks you how that part should look and work before it ships.
- Need a backend change? Describe the endpoint or field you need; don't make the change.
- `docs/frontend.md` is the screen map and visual direction. Mockups are in `design/`, which git ignores: save new
  mockups and screenshots there, never in `ink/`. Sample text that ships must be fictional.
- Commit only when the task says you may: only files under `ink/web/`, added by name (never `git add -A` or `.`), on a
  `codex/<topic>` branch. Never commit to or push `main`; Claude reviews the branch and merges it.
- Check 390 px and 1440 px, both themes, and keyboard focus.
- Finish with at most 8 lines: what changed, what to check, what the backend needs.
