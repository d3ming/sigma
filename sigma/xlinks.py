"""Podcast links (YouTube, Apple Podcasts, Spotify): follow a shortener with a HEAD request, classify the link, and look the
episode up as a `custom-run` candidate."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

SHORTENERS = {"t.co", "bit.ly", "buff.ly", "ow.ly", "lnkd.in", "tinyurl.com", "dlvr.it", "trib.al", "spoti.fi", "apple.co"}
YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def host(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.").removeprefix("m.")


def resolve(url: str, head=None) -> str:
    """Where a shortened link lands (one HEAD request, redirects followed); any other URL as it is."""
    if host(url) not in SHORTENERS:
        return url
    import requests

    try:
        return (head or requests.head)(url, allow_redirects=True, timeout=10).url
    except Exception:
        return url


def classify(url: str) -> tuple[str, str] | None:
    """(kind, id) for a podcast link: ('youtube', video id), ('apple', episode id) or ('spotify', 'episode/<id>' or
    'show/<id>'); None for anything else. Shorts and channel pages are not episodes."""
    u, h = urlparse(url), host(url)
    if h == "youtu.be":
        vid = u.path.strip("/").split("/")[0]
    elif h in ("youtube.com", "music.youtube.com"):
        parts = u.path.strip("/").split("/")
        vid = parse_qs(u.query).get("v", [""])[0] if parts[0] == "watch" else parts[1] if len(parts) > 1 and parts[0] in ("live", "embed") else ""
    elif h == "podcasts.apple.com":
        i = parse_qs(u.query).get("i", [""])[0]
        return ("apple", i) if i.isdigit() else None
    elif h == "open.spotify.com":
        parts = [p for p in u.path.strip("/").split("/") if not p.startswith("intl-")]
        return ("spotify", f"{parts[0]}/{parts[1]}") if len(parts) > 1 and parts[0] in ("episode", "show") else None
    else:
        return None
    return ("youtube", vid) if YT_ID.match(vid) else None


def youtube_meta(vid: str) -> dict | None:
    from .ingest import yt_json

    info = yt_json([f"https://www.youtube.com/watch?v={vid}"])
    return info[0] if info else None


def apple_meta(i: str, get=None) -> dict | None:
    import requests

    r = (get or requests.get)("https://itunes.apple.com/lookup", params={"id": i, "entity": "podcastEpisode"}, timeout=30)
    rows = [x for x in r.json().get("results", []) if x.get("wrapperType") == "podcastEpisode"] if r.ok else []
    return rows[0] if rows else None


def lookup_candidate(kind: str, key: str, url: str, yt=None, apple=None) -> dict:
    yt, apple = yt or youtube_meta, apple or apple_meta
    c = {"episode_id": "", "title": "", "show": "", "published": "", "url": url, "audio_url": None,
         "youtube_id": None, "feed_url": None, "description": "", "duration": None, "minutes": None, "people": [],
         "queries": [], "via": [kind], "role": None, "transcribed": None,
         "channel_id": None, "show_followed": False, "pickable": False, "why_not": ""}
    if kind == "youtube":
        m = yt(key)
        if m:
            ts = m.get("release_timestamp") or m.get("timestamp")
            pub = datetime.fromtimestamp(ts, timezone.utc) if ts else (
                datetime.strptime(m["upload_date"], "%Y%m%d").replace(tzinfo=timezone.utc) if m.get("upload_date") else None)
            c.update(episode_id=f"yt:{key}", youtube_id=key, title=m.get("title", ""), show=m.get("channel") or m.get("uploader") or "",
                     channel_id=m.get("channel_id"), published=pub.isoformat() if pub else "",
                     description=(m.get("description") or "")[:2000], duration=m.get("duration"))
    elif kind == "apple":
        m = apple(key)
        if m:
            c.update(episode_id=f"apple:{key}", title=m.get("trackName", ""), show=m.get("collectionName", ""),
                     published=m.get("releaseDate", ""), audio_url=m.get("episodeUrl"), feed_url=m.get("feedUrl"),
                     description=(m.get("description") or "")[:2000],
                     duration=round(m["trackTimeMillis"] / 1000) if m.get("trackTimeMillis") else None)
    if c["duration"]:
        c["minutes"] = round(c["duration"] / 60)
    return c

