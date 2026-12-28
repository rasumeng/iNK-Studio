"""Send an approved post to TikTok or Instagram through Buffer, only when the author presses Send.

The finished slides or video and the caption go to Buffer; nothing else does. The key is the author's own,
kept in `config.json` and never put in a log, an error or an answer. What was sent is noted in
`<jobs>/sends.json` (channel ids, never handles), because vault items are not edited.
"""

import base64
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ink import jobs, vault

API = "https://api.buffer.com"
UPLOADS = "https://uploads.buffer.com/uploads"
SERVICES = ("tiktok", "instagram")
MAX_UPLOAD = 100_000_000  # one request; shortcut: larger files need tus parts, add them if a video ever gets there
MODES = {"now": "shareNow", "queue": "addToQueue", "at": "customScheduled"}
LOG = "sends.json"
_lock = threading.Lock()  # one send at a time, so two presses never post twice


class Unsure(ValueError):
    """Buffer may or may not have taken the post."""


def _request(url, key, data, headers):
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Authorization": f"Bearer {key}", "User-Agent": "local-studio/1.0",
                                              **headers})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.loads(response.read(5_000_000))
    except urllib.error.HTTPError as e:
        raise ValueError("Buffer is busy, try again in a few minutes" if e.code == 429 else
                         "Buffer did not accept the key: paste it again in Settings" if e.code in (401, 403) else
                         f"Buffer refused that (error {e.code})") from None
    except (OSError, ValueError):
        raise Unsure("Buffer did not answer: check the laptop's internet") from None


def _ask(key, query, variables=None):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    answer = _request(API, key, body, {"Content-Type": "application/json"})
    if answer.get("errors"):
        raise ValueError(f"Buffer said: {str(answer['errors'][0].get('message'))[:300]}")
    return answer["data"]


def channels(key):
    """The author's TikTok and Instagram accounts in Buffer."""
    if not key:
        raise ValueError("add your Buffer key in Settings first")
    found = []
    for org in _ask(key, "query { account { organizations { id } } }")["account"]["organizations"]:
        data = _ask(key, "query Channels($input: ChannelsInput!) { channels(input: $input) "
                         "{ id name service type isDisconnected isLocked hasActiveMemberDevice } }",
                    {"input": {"organizationId": org["id"]}})
        found += [{"id": c["id"], "org": org["id"], "service": c["service"], "name": c["name"], "type": c.get("type"),
                   "ready": not (c.get("isDisconnected") or c.get("isLocked")),
                   "phone": bool(c.get("hasActiveMemberDevice"))}
                  for c in data["channels"] if c["service"] in SERVICES]
    return found


def _upload(key, org, path):
    size = path.stat().st_size
    if size > MAX_UPLOAD:
        raise ValueError("this video is over 100 MB: save it and post it by hand")
    b64 = lambda text: base64.b64encode(text.encode()).decode()
    answer = _request(UPLOADS, key, path.read_bytes(), {
        "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream", "Upload-Length": str(size),
        "Upload-Metadata": f"filename {b64(path.name)},organizationId {b64(org)}"})
    asset = answer.get("asset", answer)
    wait = 2
    while asset.get("status") == "processing" and wait <= 64:
        time.sleep(wait)
        wait *= 2
        edges = _ask(key, "query Assets($input: AssetsInput!) { assets(input: $input) { edges { node { id status } } } }",
                     {"input": {"organizationId": org, "ids": [asset["id"]]}})["assets"]["edges"]
        asset = edges[0]["node"] if edges else asset
    if asset.get("status") != "ready":
        raise ValueError("Buffer could not read the file, try again")
    return asset["id"]


def sends(root):
    """{vault item id: [what was sent, oldest first]}."""
    try:
        data = json.loads((Path(root) / LOG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _note(root, item_id, entry):
    data = sends(root)
    data.setdefault(item_id, []).append(entry)
    jobs._write(Path(root) / LOG, jobs._dump(data))
    return entry


def _due(text):
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        at = None
    if not at or not at.tzinfo or at < datetime.now(timezone.utc) + timedelta(minutes=1):
        raise ValueError("pick a time in the future")
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def send(root, vroot, key, item_id, channel_id, when="now", due=None, remind=False, ai=False, paid=False, again=False):
    """Upload one vault item and make one post in Buffer. Returns what was noted."""
    if when not in MODES:
        raise ValueError("send it now, to the queue, or at a time")
    due = _due(due) if when == "at" else None
    folder = vault.item_folder(vroot, item_id)
    with _lock:
        if not again and any(s["channel"] == channel_id for s in sends(root).get(item_id, [])):
            raise ValueError("this was already sent to that account")
        channel = next((c for c in channels(key) if c["id"] == channel_id and c["ready"]), None)
        if not channel:
            raise ValueError("that account is not connected in Buffer")
        post = vault.read_item(folder)
        files = [post["video"]] if post["video"] else post["slide_files"]
        kind = "video" if post["video"] else "image"
        assets = [{kind: {"id": _upload(key, channel["org"], folder / "slides" / name)}} for name in files]
        fields = {"channelId": channel_id, "text": (folder / "caption.txt").read_text(encoding="utf-8").strip(),
                  "assets": assets, "mode": MODES[when], "needsApproval": False,
                  "schedulingType": "notification" if remind else "automatic"}
        if due:
            fields["dueAt"] = due
        if channel["service"] == "instagram":
            fields["metadata"] = {"instagram": {"type": "reel" if post["video"] else "post",
                                                "shouldShareToFeed": True, "isAiGenerated": bool(ai)}}
        else:
            fields["metadata"] = {"tiktok": {"isAiGenerated": bool(ai), "isBrandedContent": bool(paid)}}
        entry = {"channel": channel_id, "service": channel["service"], "when": when, "due": due,
                 "remind": bool(remind), "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
        try:
            made = _ask(key, "mutation Create($input: CreatePostInput!) { createPost(input: $input) "
                             "{ __typename ... on PostActionSuccess { post { id dueAt } } "
                             "... on MutationError { message } } }", {"input": fields})["createPost"]
        except Unsure:
            _note(root, item_id, {**entry, "unsure": True})
            raise Unsure("Buffer did not answer. Look on buffer.com before you send it again.") from None
        if not made.get("post"):
            raise ValueError(f"Buffer said: {str(made.get('message') or 'no')[:300]}")
        entry = _note(root, item_id, {**entry, "post": made["post"]["id"], "due": due or made["post"].get("dueAt")})
    if when == "now" and not remind:
        vault.mark_posted(vroot, item_id)
    return entry
