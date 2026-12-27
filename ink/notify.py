"""Notifications on the author's own phone and laptop when something slow has finished.

They use web push: each message is encrypted for one device before it leaves the laptop, so the push service of
Apple, Google, Mozilla or Microsoft that carries it cannot read it. The devices and the key that signs the messages
are kept in `<jobs_dir>/.push.json`, outside the repo. Only a device that is paired can ask for them.
"""

import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from ink import jobs

FILE = ".push.json"
SLOW = 20  # seconds; what is done sooner is still on the author's screen
KEEP = 24 * 3600  # how long a push service holds a message for a device that is off
WAITS = (0, 20, 120)  # seconds before each try
MAX_DEVICES = 10
# Only the browsers' own push services. A device names its own address, so any other could be anywhere.
SERVICES = ("fcm.googleapis.com", ".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")
HELLO = {"title": "Notifications are on", "body": "The studio will tell you when something is ready.",
         "url": "/#/profile", "tag": "hello"}
CONTACT = "mailto:ink@example.com"  # the services want one; a made-up one keeps the author's address private


def installed():
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return False
    return True


class Refused(ValueError):
    """The push service would not take the message."""


class Push:
    """The devices that get notifications. A new token unpairs every device, so it also stops these."""

    def __init__(self, root, token):
        self.path = Path(root) / FILE
        self.token = jobs._sha(token.encode())
        self.lock = threading.RLock()
        self.passes = {}  # push service -> (when to renew, headers): Apple wants them kept for an hour or more

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["token"] == self.token and isinstance(data["key"], str) and isinstance(data["devices"], list):
                return data
        except (OSError, ValueError, KeyError, TypeError):
            pass
        from py_vapid import Vapid02
        vapid = Vapid02()
        vapid.generate_keys()
        data = {"token": self.token, "key": vapid.private_pem().decode(), "devices": []}
        self._save(data)
        return data

    def _save(self, data):
        jobs._write(self.path, jobs._dump(data))

    def key(self):
        """The public key a browser needs to sign up."""
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from py_vapid import Vapid02, b64urlencode
        with self.lock:
            vapid = Vapid02.from_pem(self._load()["key"].encode())
        return b64urlencode(vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))

    def add(self, device):
        with self.lock:
            data = self._load()
            device = _clean(device)
            if device not in data["devices"]:
                others = [d for d in data["devices"] if d["endpoint"] != device["endpoint"]]
                self._save({**data, "devices": [*others, device][-MAX_DEVICES:]})
        return device

    def remove(self, endpoint):
        with self.lock:
            data = self._load()
            left = [d for d in data["devices"] if d["endpoint"] != endpoint]
            if len(left) != len(data["devices"]):
                self._save({**data, "devices": left})

    def devices(self):
        if not installed() or not self.path.is_file():
            return []
        with self.lock:
            return self._load()["devices"]

    def _pass(self, endpoint):
        from py_vapid import Vapid02
        url = urlsplit(endpoint)
        service = f"{url.scheme}://{url.netloc}"
        with self.lock:
            renew, headers = self.passes.get(service, (0, None))
            if time.time() > renew:
                vapid = Vapid02.from_pem(self._load()["key"].encode())
                headers = vapid.sign({"sub": CONTACT, "aud": service, "exp": int(time.time()) + 12 * 3600})
                self.passes[service] = (time.time() + 6 * 3600, headers)
        return headers

    def send(self, device, note):
        """One try. False when it is worth trying again; Refused when it is not."""
        import requests
        from pywebpush import WebPusher
        try:
            answer = WebPusher(device).send(json.dumps(note), {**self._pass(device["endpoint"]), "Urgency": "high"},
                                            ttl=KEEP, timeout=15)
        except requests.RequestException:
            return False
        if answer.status_code in (404, 410):  # turned off on the device, or the app was removed
            self.remove(device["endpoint"])
            raise Refused("this device no longer takes notifications; turn them on again")
        if answer.status_code == 429 or answer.status_code >= 500:
            return False
        if answer.status_code >= 300:
            raise Refused(f"the push service refused the notification ({answer.status_code})")
        return True

    def tell(self, note):
        """Send to every device, without keeping anyone waiting."""
        for device in self.devices():
            threading.Thread(target=self._deliver, args=(device, note), daemon=True).start()

    def _deliver(self, device, note):
        for wait in WAITS:
            time.sleep(wait)
            try:
                if self.send(device, note):
                    return
            except Exception as e:  # a missed notification must never disturb the studio
                print(f"A notification was not sent: {e}", file=sys.stderr)
                return
        print("A notification was not sent: the push service could not be reached.", file=sys.stderr)


def _clean(device):
    """The parts of a browser's subscription that are needed, checked."""
    from py_vapid import b64urldecode
    try:
        endpoint, keys = device["endpoint"], {k: device["keys"][k] for k in ("p256dh", "auth")}
        url = urlsplit(endpoint)
        host = url.hostname or ""
        known = any(host.endswith(s) if s[0] == "." else host == s for s in SERVICES)
        sizes = [len(b64urldecode(k.encode())) for k in keys.values()]
        ok = known and url.scheme == "https" and url.port in (None, 443) and len(endpoint) < 2000 and sizes == [65, 16]
    except (KeyError, TypeError, ValueError, AttributeError):
        ok = False
    if not ok:
        raise ValueError("this browser cannot get notifications from the studio")
    return {"endpoint": endpoint, "keys": keys}


def _count(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def finished(posts, recording=None):
    """What to say about posts (as the phone sees them) that have just finished. recording made them all, as clips."""
    if len(posts) > 1 and recording:
        failed = sum(p["state"] == "error" for p in posts)
        made = len(posts) - failed
        title = f"{_count(made, 'clip')} ready" if made else f"{_count(failed, 'clip')} stopped with an error"
        return {"title": title, "url": f"/#/job/{recording['slug']}", "tag": recording["slug"],
                "body": f"From “{recording['title']}”" + (f". {failed} stopped with an error." if made and failed else "")}
    post = posts[0]
    state, seen = post["state"], post.get("clip") or {}
    found = len(seen.get("moments", []))
    if state == "error":
        title = "It stopped with an error"
    elif state == "needs you":
        title = "Check a few words"
    elif state == "planned" and found and not post.get("from"):
        title = f"{_count(found, 'clip')} found"
    elif state == "planned":
        title = "Your video is ready to edit" if "clip" in post else "Your plan is ready"
    else:
        title = "Your reel is ready" if post.get("video") else "Your post is ready"
    return {"title": title, "body": post["title"], "url": f"/#/job/{post['slug']}", "tag": post["slug"]}


def interrupted(posts):
    """What to say about posts the studio was still working on when it was closed."""
    one = posts[0] if len(posts) == 1 else None
    return {"title": "The studio closed before it finished",
            "body": f"{one['title']}. Open it to carry on." if one else f"{len(posts)} posts are waiting. Open them to carry on.",
            "url": f"/#/job/{one['slug']}" if one else "/#/projects", "tag": "interrupted"}
