"""The `ink` command: open, stop, shortcut, new, run, status, approve, vault, pixabay, editor, serve."""

import argparse
import getpass
import json
import sys
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError

from ink import helper, jobs, stock, vault
from ink.jobs import (CAROUSEL, CLIP, REEL, SCENE, SINGLE, approve, create_job, job_folder, jobs_dir, load_config,
                      make_video, read_job, run_job, status, title_from, update_options)

EXPECTED = (OSError, ValueError, PlaywrightError)


def _fix(text):
    word, sep, right = text.partition("=")
    if not sep or not word or not right:
        raise argparse.ArgumentTypeError(f"expected word=replacement, got '{text}'")
    return word.lower(), right


def _root(config):
    root = jobs_dir(config)
    if any(part.startswith("OneDrive") for part in root.parts):
        print("warning: this jobs folder is inside OneDrive, so the poems will sync to the cloud",
              file=sys.stderr)
    return root


def _report(job, result, data):
    analysis = result["analysis"]
    print(f"job: {job}")
    print(f"ran: {', '.join(result['ran']) or 'nothing, all up to date'}")
    for f in analysis["fixed"]:
        print(f"fixed: {f['from']} -> {f['to']}")
    for u in analysis["unsure"]:
        guess = u["suggestion"]
        print(f"unsure: {u['word']} (left as written)" + (f", maybe {guess}?" if guess else ""))
        print(f"  change: ink run {job.name} --fix {u['word']}={guess or 'REPLACEMENT'}")
        print(f"  keep:   ink run {job.name} --fix {u['word']}={u['word']}")
    model = data["model"]
    if data.get("content_type") == SINGLE:
        print(f"card: {data['template']} paper")
    elif data.get("content_type") in (REEL, SCENE, CLIP):
        print(f"reel: {job / 'slides' / 'reel.mp4'}")
    else:
        slides = json.loads((job / "storyboard.json").read_text(encoding="utf-8"))["slides"]
        if result["splitter"] == "rules":
            how = "rules chose the breaks" + (f" (model {model} failed, so rules were used)" if model else "")
        else:
            how = f"model {result['splitter']} chose the breaks"
        print(f"slides: {len(slides)}, {how}")
    print()
    print((job / "caption.txt").read_text(encoding="utf-8"), end="")
    print("songs:")
    for line in (job / "songs.txt").read_text(encoding="utf-8").splitlines():
        print(f"  {line}")


def _execute(job, config, new):
    try:
        result = run_job(job, config)
    except EXPECTED as e:
        kept = f"; the job was kept, use `ink run {job.name}`" if new else ""
        print(f"error: {e}{kept}", file=sys.stderr)
        return 1
    _report(job, result, read_job(job))
    return 0


def _new(args, config):
    path = Path(args.poem)
    text = path.read_text(encoding="utf-8")
    if args.rules:
        model = ""
    else:
        model = args.model if args.model is not None else config["model"]
    job = create_job(_root(config), text, args.title or title_from(path), model,
                     dict(args.fix or []), args.number,
                     content_type=REEL if args.reel else SCENE if args.scene else CAROUSEL, template=args.template,
                     feel=args.feel)
    if args.scene:
        make_video(job)
    return _execute(job, config, new=True)


def _run(args, config):
    job = job_folder(_root(config), args.slug)
    update_options(job, "" if args.rules else args.model, dict(args.fix or []))
    if read_job(job).get("content_type") in (SCENE, CLIP):
        make_video(job)
    return _execute(job, config, new=False)


def _status(args, config):
    rows = status(_root(config), config)
    if not rows:
        print("no jobs yet")
    for r in rows:
        number = f"{r['number']:03d}" if r["number"] else "---"  # cards are not numbered
        print(f"{number}  {r['state']:<9}  {r['slug']}  {r['title']}")
    return 0


def _approve(args, config):
    job = job_folder(_root(config), args.slug)
    approve(job, config)
    folder = vault.add(job, config)
    print(f"approved: {job.name}")
    print(f"saved to the vault: {folder}")
    return 0


def _vault(args, config):
    items = vault.list_items(vault.vault_dir(config))
    if not items:
        print("the vault is empty")
    for i in items:
        mark = "posted" if i["posted"] else "waiting"
        size = {SINGLE: "card", REEL: "reel", SCENE: "reel", CLIP: "reel"}.get(i["content_type"]) or f"{i['slides']} slides"
        print(f"{i['id']}  {mark:<7}  {size}  {i['title']}")
    return 0


def _pixabay(args, config):
    """Checks the key with one search and saves it in config.json, which git ignores."""
    print("Your key is on https://pixabay.com/api/docs/ once you are signed in, in the box next to \"key\".")
    key = getpass.getpass("Paste it here and press Enter (nothing shows while you paste): ").strip()
    stock.search(key, "picture", "flower")
    path = jobs.ROOT / "config.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.write_text(json.dumps({**saved, "pixabay_key": key}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("It works and is saved. Restart ink serve to search free pictures and clips.")
    return 0


def _videos(args, config):
    """Which folder of recordings the studio offers, saved in config.json."""
    place = Path(args.folder).expanduser().resolve()
    if not place.is_dir():
        raise ValueError(f"there is no folder {place}")
    path = jobs.ROOT / "config.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.write_text(json.dumps({**{k: v for k, v in saved.items() if k != "video_dirs"}, "videos_dir": str(place)}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"The studio now offers the videos in {place}. Restart ink serve to see them.")
    return 0


def _editor(args, config):
    """Which of Claude and Codex can edit videos here, and an API key for those who have no subscription."""
    ready = [e["id"] for e in helper.installed()]
    for who, name in helper.NAMES.items():
        print(f"{name}: {'installed' if who in ready else 'not installed'}"
              + (", uses the API key you saved" if config.get(helper.KEYS[who][0]) else ""))
    if not args.key:
        print("Each uses the account you signed in to in its own program. To pay by use instead: ink editor --key claude")
        return 0
    key = getpass.getpass(f"Paste your {helper.NAMES[args.key]} API key and press Enter (nothing shows; empty removes it): ").strip()
    path = jobs.ROOT / "config.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.write_text(json.dumps({**saved, helper.KEYS[args.key][0]: key}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Saved. Restart ink serve to use it." if key else "The key is removed. Restart ink serve.")
    return 0


def _serve(args, config):
    from ink.server import serve

    serve(args.host, args.port, tailscale=not args.no_tailscale)
    return 0


def _open(args, config):
    from ink import launch

    launch.open_studio(config, browser=not args.no_browser)
    return 0


def _stop(args, config):
    from ink import launch
    from ink.server import load_token

    if not launch.stop(load_token(jobs.jobs_dir(config))):
        raise ValueError("it did not stop: close the window the studio is running in")
    print("The studio is stopped.")
    return 0


def _shortcut(args, config):
    from ink import launch

    launch.make_shortcuts(at_login=not args.no_login)
    print("There is now an iNK Studio icon on your desktop"
          + ("." if args.no_login else ", and the studio starts when you sign in to Windows."))
    return 0


def _parser():
    p = argparse.ArgumentParser(prog="ink", description="Poem to carousel slides, a caption and song picks.")
    sub = p.add_subparsers(dest="command", required=True)

    new = sub.add_parser("new", help="create a job from a text file and run it")
    new.add_argument("poem")
    new.add_argument("--title")
    new.add_argument("--number", type=int)
    kind = new.add_mutually_exclusive_group()
    kind.add_argument("--reel", action="store_true", help="make a silent vertical video instead of slides")
    kind.add_argument("--scene", action="store_true", help="make a video with moving pictures drawn by code")
    new.add_argument("--feel", default="", help='what a --scene video should feel like, such as "a lonely, rainy night"')
    new.add_argument("--template", choices=("ivory", "midnight"), default="ivory", help="paper of a reel")
    group = new.add_mutually_exclusive_group()
    group.add_argument("--model")
    group.add_argument("--rules", action="store_true")
    new.add_argument("--fix", action="append", type=_fix, metavar="word=replacement")
    new.set_defaults(handler=_new)

    run = sub.add_parser("run", help="rerun a job after changing its options")
    run.add_argument("slug")
    group = run.add_mutually_exclusive_group()
    group.add_argument("--model")
    group.add_argument("--rules", action="store_true")
    run.add_argument("--fix", action="append", type=_fix, metavar="word=replacement")
    run.set_defaults(handler=_run)

    sub.add_parser("status", help="list jobs").set_defaults(handler=_status)

    approve_p = sub.add_parser("approve", help="approve a finished job and copy it into the vault")
    approve_p.add_argument("slug")
    approve_p.set_defaults(handler=_approve)

    sub.add_parser("vault", help="list approved posts in the vault").set_defaults(handler=_vault)

    sub.add_parser("pixabay", help="save your free Pixabay key, to search pictures and clips").set_defaults(handler=_pixabay)

    editor_p = sub.add_parser("editor", help="see whether Claude or Codex can edit videos, or save an API key for one")
    editor_p.add_argument("--key", choices=tuple(helper.NAMES))
    editor_p.set_defaults(handler=_editor)

    videos_p = sub.add_parser("videos", help="choose the folder with your recordings")
    videos_p.add_argument("folder")
    videos_p.set_defaults(handler=_videos)

    open_p = sub.add_parser("open", help="start the studio if needed and open it in the browser")
    open_p.add_argument("--no-browser", action="store_true")
    open_p.set_defaults(handler=_open)

    sub.add_parser("stop", help="stop the studio running in the background").set_defaults(handler=_stop)

    shortcut_p = sub.add_parser("shortcut", help="put an iNK Studio icon on the desktop and start it at sign-in")
    shortcut_p.add_argument("--no-login", action="store_true", help="only the desktop icon")
    shortcut_p.set_defaults(handler=_shortcut)

    serve_p = sub.add_parser("serve", help="run the local server and phone app")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8765)
    serve_p.add_argument("--no-tailscale", action="store_true",
                         help="do not look for Tailscale or run tailscale serve")
    serve_p.set_defaults(handler=_serve)
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream:  # the desktop icon runs without a console
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    try:
        return args.handler(args, load_config())
    except EXPECTED as e:
        print(f"error: {e}", file=sys.stderr)
        if sys.stderr is None and sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, str(e), "iNK Studio", 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main())
