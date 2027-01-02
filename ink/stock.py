"""Free pictures and clips from Pixabay, found only when the author searches, or asks the AI editor for one.

The search words go to Pixabay; nothing else about the post does. What the author picks is downloaded into the job
folder, because Pixabay asks apps not to link to its files for good.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

API = {"picture": "https://pixabay.com/api/", "clip": "https://pixabay.com/api/videos/"}
HOSTS = ("pixabay.com", "cdn.pixabay.com")  # pictures come from the first, clips from the second
KEEP = 24 * 3600  # Pixabay asks for answers to be kept a day
MAX_CLIP = 200_000_000
_answers, _hits = {}, {}  # shortcut: forgotten when the server stops; save them if the 100 searches a minute ever run out


def _get(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "local-studio/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("that file is too large")
    return data


def _ours(url):
    parts = urllib.parse.urlsplit(url if isinstance(url, str) else "")
    return parts.scheme == "https" and parts.hostname in HOSTS


def search(key, kind, words, page=1, wide=False):
    """{"hits": [{"id", "kind", "preview", "alt", "seconds"}], "more"} for these search words. wide: lying pictures, not
    standing ones."""
    words = " ".join(words.split())
    if kind not in API or not words or len(words) > 100 or not 1 <= page <= 20:
        raise ValueError("search for 1 to 100 characters")
    if not key:
        raise ValueError("searching needs your free Pixabay key: run `ink pixabay` on the laptop")
    asked, now = (kind, words.lower(), page, wide), time.time()
    if asked in _answers and now - _answers[asked][0] < KEEP:
        return _answers[asked][1]
    query = {"key": key, "q": words, "safesearch": "true", "per_page": 24, "page": page,
             **({"orientation": "horizontal" if wide else "vertical", "image_type": "photo"} if kind == "picture" else {})}
    try:
        found = json.loads(_get(API[kind] + "?" + urllib.parse.urlencode(query), 5_000_000))
    except urllib.error.HTTPError as e:  # never repeat the address: it holds the key
        raise ValueError("Pixabay is busy, try again in a minute" if e.code == 429 else
                         "Pixabay did not accept the key: run `ink pixabay` again" if e.code in (400, 401, 403) else
                         "Pixabay is not answering right now") from None
    except (OSError, ValueError):
        raise ValueError("could not reach Pixabay: check the laptop's internet") from None
    hits = []
    for hit in found.get("hits", []):
        if kind == "clip":
            size = hit["videos"].get("medium") or {}
            url, preview, seconds = size.get("url"), size.get("thumbnail"), hit.get("duration")
        else:
            url, preview, seconds = hit.get("largeImageURL"), hit.get("webformatURL"), None
        if _ours(url) and _ours(preview):
            _hits[kind, hit["id"]] = {"url": url, "page": hit.get("pageURL", "")}
            hits.append({"id": hit["id"], "kind": kind, "preview": preview, "alt": hit.get("tags", ""),
                         "seconds": seconds})
    out = {"hits": hits, "more": page * 24 < min(found.get("totalHits", 0), 480)}
    _answers[asked] = (now, out)
    return out


def small(hit):
    """The bytes of a search result's small picture."""
    return _get(hit["preview"], 5_000_000)


def fetch(kind, hit):
    """(bytes, address of its page) of a search result. Only something a search here returned can be fetched."""
    found = _hits.get((kind, hit))
    if not found:
        raise ValueError("search again, then pick it")
    try:
        return _get(found["url"], 20_000_000 if kind == "picture" else MAX_CLIP), found["page"]
    except OSError:
        raise ValueError("could not download it from Pixabay, try another") from None
