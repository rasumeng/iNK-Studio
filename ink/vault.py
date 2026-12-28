"""The vault: approved posts copied once into dated folders that are never edited again.

Each vault item is a folder named `YYYY-MM-DD_slug` holding `slides/NN.png`, `caption.txt`,
`songs.txt`, `poem.txt` (the text as rendered, spelling fixes applied) and `post.json`.
Only `post.json` changes afterwards, when the post is marked as posted.
`vault-index.json` lists every item so a gallery loads without opening each folder.
"""

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ink import jobs

INDEX = "vault-index.json"
ITEM_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_[a-z0-9-]+(-\d+)?$")


def vault_dir(config):
    env = os.environ.get("INK_VAULT_DIR")
    if env:
        return Path(env)
    if config.get("vault_dir"):
        return jobs.ROOT / Path(config["vault_dir"]).expanduser()
    return Path.home() / "ink-vault"


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _free_name(root, date, slug):
    name = f"{date}_{slug}"
    n = 2
    while (root / name).exists():
        name = f"{date}_{slug}-{n}"
        n += 1
    return name


def _slides(folder):
    return sorted(p for p in (Path(folder) / "slides").glob("*.png"))


def add(job, config, today=None):
    """Copy an approved, up-to-date job into the vault. Returns the new item's folder."""
    job = Path(job)
    data = jobs.read_job(job)
    if not data.get("approved"):
        raise ValueError(f"'{job.name}' is not approved yet")
    if not jobs.is_current(job, config):
        raise ValueError(f"'{job.name}' changed since it was approved; run and approve it again")
    root = vault_dir(config)
    root.mkdir(parents=True, exist_ok=True)
    date = today or datetime.now().strftime("%Y-%m-%d")
    name = _free_name(root, date, job.name)
    tmp = root / (name + ".partial")
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "slides").mkdir(parents=True)
    slides = _slides(job)
    for png in slides:
        shutil.copyfile(png, tmp / "slides" / png.name)
    if data.get("content_type") in (jobs.REEL, jobs.SCENE, jobs.CLIP):
        shutil.copyfile(job / "slides" / "reel.mp4", tmp / "slides" / "reel.mp4")
    for f in ("caption.txt", "songs.txt"):
        shutil.copyfile(job / f, tmp / f)
    analysis = json.loads((job / "analysis.json").read_text(encoding="utf-8"))
    poem_text = analysis["text"]
    if data.get("slide_text") or data.get("own_slides"):  # retyped slides: keep the text as it was posted
        board = jobs._read_json(job, "storyboard.json")
        poem_text = "\n\n".join(jobs.units_text(s) for s in jobs.final_slides(board, data)) + "\n"
    (tmp / "poem.txt").write_text(poem_text, encoding="utf-8", newline="\n")
    post = {
        "id": name,
        "title": data["title"],
        "number": data["number"],
        "content_type": data.get("content_type", jobs.CAROUSEL),
        "template": data.get("template", "ivory"),
        **({"account": data["account"]} if data.get("account") else {}),
        # The video carries a reading: the author's own, or a computer voice, which Instagram wants labelled as AI.
        **({"voice": "computer" if data.get("speaker") else True} if (job / jobs.RECORDING).is_file() else {}),
        **({"sources": jobs.sources(job)} if jobs.sources(job) else {}),
        "slides": len(slides),
        "source_job": job.name,
        "fixes_applied": analysis.get("fixed", []),
        "approved_at": _now(),
        "posted": False,
        "posted_at": None,
    }
    (tmp / "post.json").write_text(json.dumps(post, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    jobs.replace(tmp, root / name)
    _rebuild_index(root)
    return root / name


def item_folder(root, item_id):
    if not ITEM_RE.match(item_id or ""):
        raise ValueError(f"'{item_id}' is not a vault item")
    folder = Path(root) / item_id
    if not (folder / "post.json").is_file():
        raise ValueError(f"no vault item named '{item_id}'")
    return folder


def read_item(folder):
    post = json.loads((Path(folder) / "post.json").read_text(encoding="utf-8"))
    post["slide_files"] = [p.name for p in _slides(folder)]
    post["video"] = "reel.mp4" if (Path(folder) / "slides" / "reel.mp4").is_file() else ""
    return post


def mark_posted(root, item_id, posted=True):
    folder = item_folder(root, item_id)
    path = folder / "post.json"
    post = json.loads(path.read_text(encoding="utf-8"))
    post["posted"] = bool(posted)
    post["posted_at"] = _now() if posted else None
    tmp = path.with_name("post.json.tmp")
    tmp.write_text(json.dumps(post, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    jobs.replace(tmp, path)
    _rebuild_index(root)
    return post


def _rebuild_index(root):
    root = Path(root)
    rows = []
    for folder in sorted(root.iterdir()):
        if folder.is_dir() and ITEM_RE.match(folder.name) and (folder / "post.json").is_file():
            try:
                post = json.loads((folder / "post.json").read_text(encoding="utf-8"))
            except ValueError:
                continue
            row = {k: post.get(k) for k in
                   ("id", "title", "number", "content_type", "slides", "approved_at", "posted", "source_job")}
            files = _slides(folder)
            row["cover"] = files[0].name if files else None
            rows.append(row)
    rows.sort(key=lambda r: r["id"], reverse=True)
    tmp = root / (INDEX + ".tmp")
    tmp.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    jobs.replace(tmp, root / INDEX)
    return rows


def list_items(root):
    root = Path(root)
    if not root.is_dir():
        return []
    path = root / INDEX
    if not path.is_file():
        return _rebuild_index(root)
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return _rebuild_index(root)
    return rows if all("source_job" in row for row in rows) else _rebuild_index(root)  # an index from before it was listed
