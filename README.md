# iNK Studio

A local-first studio that turns a poem into Instagram carousel slides, a caption and song picks.
Everything runs on your own machine. Your words stay as written: only spelling is fixed, and every fix is listed.

## Setup (Windows, Python 3.12+)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m playwright install chromium --only-shell
```

## Use

```powershell
.venv\Scripts\ink new poem.txt                      # slide breaks by rules, no AI needed
.venv\Scripts\ink new poem.txt --model qwen3.5:4b   # slide breaks by a local Ollama model
.venv\Scripts\ink run my-poem                       # rerun what changed after you edit a file
.venv\Scripts\ink status
.venv\Scripts\ink approve my-poem                   # only marks it approved, nothing is posted
```

Each poem gets a folder in `ink-jobs` in your home folder, outside this repo. Edit `storyboard.json` in it to
move a slide break by hand, then use `ink run`. Use `--fix word=replacement` to correct a word the
speller wasn't sure about, or `--fix word=word` to keep it.

## Settings

Optional, in `config.json` next to this file (gitignored):

```json
{"signature": "", "signature_image": "signature.png", "model": "qwen3.5:4b", "jobs_dir": "C:/somewhere/else"}
```

## Fonts

EB Garamond and Cormorant Garamond, both under the SIL Open Font License (see `ink/fonts`).
