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
.venv\Scripts\ink approve my-poem                   # marks it approved and copies it to the vault
.venv\Scripts\ink vault                             # list what is in the vault
.venv\Scripts\ink serve                             # the phone app, see below
```

Nothing is ever posted for you. Approved posts are copied to `ink-vault` in your home folder, one dated
folder each, with the slides as separate PNGs, the caption, the songs and a `post.json`.

## Phone app (iPhone, over Tailscale)

1. Install Tailscale on the laptop and the iPhone and sign in to the same account on both.
2. On the laptop, start the studio: `.venv\Scripts\ink serve`. It prints a pairing link with a token.
3. In a second terminal, share it with your own devices only: `tailscale serve --bg 8765`.
   It prints an address like `https://laptop.your-tailnet.ts.net`. Do not use `tailscale funnel`,
   which would put it on the public internet.
4. On the iPhone, open `https://laptop.your-tailnet.ts.net/pair?token=<token>` in Safari once.
   Then use Share, Add to Home Screen.
5. In the Tailscale iPhone app, turn on VPN On Demand so the app always reaches the laptop.

The token is in `ink-jobs\.server-token`. Delete that file and restart `ink serve` to unpair every device.
From the phone you can type a poem, answer spelling questions, watch progress, approve, and save the
slides to Photos with Save all slides.

Each poem gets a folder in `ink-jobs` in your home folder, outside this repo. Edit `storyboard.json` in it to
move a slide break by hand, then use `ink run`. Use `--fix word=replacement` to correct a word the
speller wasn't sure about, or `--fix word=word` to keep it.

## Settings

Optional, in `config.json` next to this file (gitignored):

```json
{"signature": "", "signature_image": "signature.png", "model": "qwen3.5:4b", "jobs_dir": "C:/somewhere/else",
 "vault_dir": "C:/somewhere/ink-vault"}
```

## Fonts

EB Garamond and Cormorant Garamond, both under the SIL Open Font License (see `ink/fonts`).
