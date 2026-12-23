"""Accounts a post can be labelled with, kept in `<jobs_dir>/profile.json` (outside the repo).

An account is a label only: the studio never signs in and never uses the network for it. The handle
is shown on the profile screen and nowhere else.
"""

import json
import secrets
import threading
from pathlib import Path

from ink import jobs

FILE = "profile.json"
PLATFORMS = ("instagram", "tiktok")
MAX_NAME, MAX_HANDLE, MAX_ACCOUNTS = 40, 60, 20
_lock = threading.RLock()  # reads take it too: Windows cannot replace a file that is open


class UnknownAccount(ValueError):
    pass


def _shape_ok(data):
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), list) or "default" not in data:
        return False
    if not all(isinstance(a, dict) and all(isinstance(a.get(k), str) for k in ("id", "name", "platform", "handle"))
               for a in data["accounts"]):
        return False
    return data["default"] is None or data["default"] in [a["id"] for a in data["accounts"]]


def load(root):
    path = Path(root) / FILE
    with _lock:
        if not path.exists():
            return {"accounts": [], "default": None}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            data = None
    if not _shape_ok(data):
        raise ValueError(f"{FILE} in the jobs folder is damaged; fix it, or delete it to start again")
    return data


def _save(root, data):
    Path(root).mkdir(parents=True, exist_ok=True)
    jobs._write(Path(root) / FILE, jobs._dump(data))
    return data


def _find(data, account_id):
    for account in data["accounts"]:
        if account["id"] == account_id:
            return account
    raise UnknownAccount("there is no such account")


def _clean(data, account):
    """The account with its fields checked and tidied, or a ValueError."""
    name, platform, handle = account["name"], account["platform"], account["handle"]
    if not isinstance(name, str) or not isinstance(handle, str):
        raise ValueError("the name and the handle must be text")
    name = " ".join(name.split())
    if not 1 <= len(name) <= MAX_NAME:
        raise ValueError(f"the name must be 1 to {MAX_NAME} characters")
    if any(a["id"] != account["id"] and a["name"].casefold() == name.casefold() for a in data["accounts"]):
        raise ValueError("another account already has that name")
    if platform not in PLATFORMS:
        raise ValueError(f"the platform must be {' or '.join(PLATFORMS)}")
    handle = handle.strip().removeprefix("@")
    if len(handle) > MAX_HANDLE or any(c.isspace() for c in handle):
        raise ValueError(f"the handle must be at most {MAX_HANDLE} characters, with no spaces")
    return {"id": account["id"], "name": name, "platform": platform, "handle": handle}


def add_account(root, name, platform, handle=""):
    """Every change returns the whole profile. The first account becomes the default."""
    with _lock:
        data = load(root)
        if len(data["accounts"]) >= MAX_ACCOUNTS:
            raise ValueError(f"there can be at most {MAX_ACCOUNTS} accounts")
        account = _clean(data, {"id": secrets.token_hex(4), "name": name, "platform": platform, "handle": handle})
        data["accounts"].append(account)
        data["default"] = data["default"] or account["id"]
        return _save(root, data)


def update_account(root, account_id, **fields):
    if not fields or not fields.keys() <= {"name", "platform", "handle"}:
        raise ValueError("change the name, the platform or the handle")
    with _lock:
        data = load(root)
        account = _find(data, account_id)
        account.update(_clean(data, {**account, **fields}))
        return _save(root, data)


def remove_account(root, account_id):
    with _lock:
        data = load(root)
        data["accounts"].remove(_find(data, account_id))
        if data["default"] == account_id:
            data["default"] = data["accounts"][0]["id"] if data["accounts"] else None
        return _save(root, data)


def set_default(root, account_id):
    with _lock:
        data = load(root)
        data["default"] = _find(data, account_id)["id"]
        return _save(root, data)


def account_name(root, account_id):
    """The label shown on jobs and vault items: "" if unset, removed since, or the file is damaged."""
    try:
        return _find(load(root), account_id)["name"]
    except (OSError, ValueError):
        return ""
