# iNK Studio

A local-first studio that turns your writing into Instagram carousel slides, quote cards or text reels, with a caption and song picks.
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
.venv\Scripts\ink new tips.txt --reel               # a silent vertical video, one line at a time
.venv\Scripts\ink new tips.txt --scene --feel "a rainy night"   # moving pictures drawn by code
.venv\Scripts\ink status
.venv\Scripts\ink approve my-poem                   # marks it approved and copies it to the vault
.venv\Scripts\ink vault                             # list what is in the vault
.venv\Scripts\ink serve                             # the phone app, see below
```

The app has three places. **Start** asks what you have: a video, words, or something live. **Library** holds everything you
made, from drafts to posted. **Settings** holds your usual look for videos, notifications, and labels for the accounts
you post to, with no sign-in.

**Words** become slides, a quote card, a text reel or a reel with moving pictures, or several of these at once from the same text.

**Quote cards** are one image from up to 400 characters, or from a line of a longer text, on Ivory or Midnight paper.

**Text reels** turn a quote, tips, a story or a poem into a silent 1080x1920 video on Ivory or Midnight paper.
Each line or sentence gets its own screen, long enough to read, clear of Instagram's buttons. You can change the pace,
add a pause, emphasise a line and pick the cover. Add the song in Instagram. Reels need ffmpeg:

```powershell
winget install Gyan.FFmpeg
```

**Edited reels** start from a video you recorded, up to 2 hours long. In the app, open Start, A video: pick one from the videos
folder of the laptop, or upload one. The studio hears the words
(this needs the `[voice]` install), works out what kind of video it is, and suggests a style and cuts. You can switch
off any cut, correct the captions and try another style before it makes the reel. Your original is never changed. From a talk
over 2 minutes it also suggests clips, best first: keep the ones you like and make them all at once, each as a post of its
own, or open one to change it first. The whole video stays there to edit too, up to 30 minutes; a longer recording only gives
clips. A wide video can fill the screen, with the view following the person who speaks. You can also show a card or your own picture for a few
seconds at any word; when you say a list ("First, … Second, …"), it suggests a card for each point.
To search free pictures and clips too, make a free [Pixabay](https://pixabay.com/api/docs/) account and run `ink pixabay`
once. It asks for your key and saves it in `config.json`. Only your search words go to Pixabay.

**Have Claude or Codex edit it.** On a video of up to 3 minutes, press "Edit with Claude" (or Codex) and say what you
want. It cuts, picks a look and draws moving graphics for what you say, checks stills of its own work, and you can then ask for
changes in plain words. It uses the Claude Code or Codex program on your laptop, with the account you signed in to there. The
words you say and some still pictures are sent; the video and its sound stay on your laptop. `ink editor` shows what is
installed, and `ink editor --key claude` saves an API key if you would rather pay by use.
With Codex, which signs in with your ChatGPT plan (`codex login`), you choose Luna, Sol (the usual one) or Astra.
With Claude you also choose the model. Both is the usual one: Opus thinks of the ideas and Sonnet draws them, for a bit over half of
what Opus alone uses. Opus alone gives the cleanest result, and Sonnet alone uses the least.

**Something live** marks good moments while [OBS](https://obsproject.com) records on the laptop. In OBS, open Tools, WebSocket
Server Settings, and turn the server on. Then open Start, Something live on the phone, and press the big button whenever something good
happens. When you stop, the studio suggests clips around your marks.

**Generated reels** put your words over moving pictures drawn by code: rain, stars, a sunrise, bright type, a paper map or
a soft drift. Say what it should feel like, and the model (or simple rules) plans a picture and a movement for each line.
Watch the plan, change any line, then make the video. You can record yourself reading it, or pick a computer voice, and
the words appear as they are said. Both run on your computer and need two packages, whose models download on first use:

```powershell
.venv\Scripts\python -m pip install "onnx-asr[cpu,hub]" "pocket-tts>=4,<5" "tokenizers<1"
```

Instagram asks for its AI label on realistic computer voices. Jean's licence is non-commercial.

With a model set, new posts get one short reflective line in the caption, written by the model from the theme of your
text and checked so it does not copy it. You can edit it before approving, or empty it to get a new one. Without a model, a poem's caption quotes a line from it.

Nothing is ever posted for you. Approved posts are copied to `ink-vault` in your home folder, one dated
folder each, with the slides as separate PNGs, the caption, the songs and a `post.json`.

## Open it like a website

    .venv\Scripts\ink shortcut

This puts an iNK Studio icon on your desktop and starts the studio when you sign in to Windows, so there is nothing to type.
`ink stop` stops it (the next open starts it again, for example after an update). `ink serve` still runs it in a window,
which you need to pair a new phone.

## Post through Buffer

Make a free account on [buffer.com](https://buffer.com), connect TikTok or Instagram there, create an API key, and paste
it in the studio under Settings. Approved posts then have a Send button: now, in Buffer's next free slot, at a time, or
as a reminder on your phone. Instagram needs a Creator or Business account to post by itself. Nothing is sent until you
press Send.

## Phone setup (iPhone, over Tailscale)

Tailscale makes a private network of your own devices, called a tailnet. The phone reaches the laptop
through it from anywhere, and nobody outside your tailnet can open the studio. You do steps 1 to 5 once.

**On the laptop**

1. Install Tailscale from https://tailscale.com/download and sign in. Use the same account you will use
   on the phone.
2. Start the studio from this folder: `.venv\Scripts\ink serve`.
   It finds the laptop's Tailscale name by itself and runs `tailscale serve` for you, so the phone can
   reach port 8765 over HTTPS. The first time, Tailscale may print a link asking you to turn on
   HTTPS certificates or Serve for your tailnet. Open it, allow it, and start `ink serve` again.
3. When it is ready, the window shows a QR code and the full address,
   like `https://laptop.tail1234.ts.net/pair?code=...`.

**On the iPhone**

4. Install Tailscale from the App Store, sign in with the same account, and allow the VPN profile.
   In the Tailscale app's settings, turn on VPN On Demand so it stays connected.
5. Scan the QR code with the Camera app and open the link. The phone is now paired.
   In Safari, tap Share, then Add to Home Screen, to get the iNK app icon.

**Day to day**

Start `ink serve` on the laptop and open the iNK icon on the phone. To pair another device, press
Enter in the `ink serve` window for a new QR code. With a model set, it also starts Ollama if that is not
running, and leaves it on when you stop the studio.

**Notifications**

Open the studio from its Home Screen icon, then turn them on under Settings, or tap "Tell me when it's done" while something
is being made. It works in a browser on the laptop too; each device is turned on by itself. You hear when something that
took more than 20 seconds is ready, needs you or has stopped. Clips made together are one notification.

If you installed the studio before it had notifications, run `.venv\Scripts\python -m pip install -e .` once and restart `ink serve`.

**Why this is safe**

- The studio only listens on the laptop itself. `tailscale serve` passes on traffic from your own
  devices only. `ink serve` never turns on `tailscale funnel` (the public version), and warns you
  if something else on the laptop has.
- A QR code holds a short pairing code, not the real key. Each code works once and expires after
  10 minutes, so a photo of an old QR code is useless.
- Pairing leaves a cookie on the phone that only this site can read. To unpair every device, delete
  `ink-jobs\.server-token` and restart `ink serve`.

- A notification travels through the push service of the phone or browser (Apple, Google, Mozilla or Microsoft). It is encrypted
  for your device first, so that service cannot read it, and it holds only a title.

Use `ink serve --no-tailscale` to keep the studio on the laptop only.

## Settings

Optional, in `config.json` next to this file (gitignored):

```json
{"signature": "", "signature_image": "signature.png", "model": "qwen3.5:4b", "jobs_dir": "C:/somewhere/else",
 "vault_dir": "C:/somewhere/ink-vault", "pixabay_key": "",
 "videos_dir": ""}
```

## Fonts

EB Garamond and Cormorant Garamond, both under the SIL Open Font License (see `ink/fonts`).

The computer voices are made with [Pocket TTS](https://huggingface.co/kyutai/pocket-tts) by Kyutai (CC BY 4.0). Eponine,
Azelma and Fantine come from the [VCTK corpus](https://datashare.ed.ac.uk/handle/10283/3443) (CC BY 4.0), and Jean from the
[EARS dataset](https://sp-uhh.github.io/ears_dataset/) (CC BY-NC 4.0).
