"""Podcast links (YouTube, Apple Podcasts, Spotify): follow a shortener with a HEAD request, classify the link, and look the
episode up as a `custom-run` candidate."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from .links import apple_collection_id

SHORTENERS = {"t.co", "bit.ly", "buff.ly", "ow.ly", "lnkd.in", "tinyurl.com", "dlvr.it", "trib.al", "spoti.fi", "apple.co"}
YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
ITUNES_LOOKUP = "https://itunes.apple.com/lookup"
ITUNES_SHOW_LIMIT = 200


class AppleLookupError(RuntimeError):
    """iTunes lookup failed at the transport, HTTP, or payload layer."""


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


def _itunes_lookup(params: dict[str, object], get=None) -> list[dict]:
    import requests

    try:
        r = (get or requests.get)(ITUNES_LOOKUP, params=params, timeout=30)
    except requests.RequestException as exc:
        raise AppleLookupError(f"iTunes lookup failed: {exc}") from exc
    if not r.ok:
        raise AppleLookupError(f"iTunes lookup returned HTTP {getattr(r, 'status_code', '?')}")
    try:
        payload = r.json()
    except ValueError as exc:
        raise AppleLookupError(f"iTunes lookup returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise AppleLookupError("iTunes lookup returned unexpected payload")
    return payload["results"]


def _exact_apple_episode(rows: list[dict], track_id: str) -> dict | None:
    for row in rows:
        if not isinstance(row, dict) or row.get("wrapperType") != "podcastEpisode":
            continue
        tid = row.get("trackId")
        if tid is not None and not isinstance(tid, bool) and str(tid) == track_id:
            return row
    return None


def apple_meta(i: str, get=None, *, collection_id: str | None = None) -> dict | None:
    rows = _itunes_lookup({"id": i, "entity": "podcastEpisode"}, get=get)
    if hit := _exact_apple_episode(rows, i):
        return hit
    if not collection_id:
        return None
    show_rows = _itunes_lookup({"id": collection_id, "entity": "podcastEpisode", "limit": ITUNES_SHOW_LIMIT}, get=get)
    return _exact_apple_episode(show_rows, i)


def lookup_candidate(kind: str, key: str, url: str, yt=None, apple=None) -> dict:
    yt = yt or youtube_meta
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
        m = apple_meta(key, collection_id=apple_collection_id(urlparse(url).path)) if apple is None else apple(key)
        if m:
            c.update(episode_id=f"apple:{key}", title=m.get("trackName", ""), show=m.get("collectionName", ""),
                     published=m.get("releaseDate", ""), audio_url=m.get("episodeUrl"), feed_url=m.get("feedUrl"),
                     description=(m.get("description") or "")[:2000],
                     duration=round(m["trackTimeMillis"] / 1000) if m.get("trackTimeMillis") else None)
    if c["duration"]:
        c["minutes"] = round(c["duration"] / 60)
    return c


def attach_podcast(pick: dict, sources_path=None) -> None:
    """Give a YouTube pick the audio and transcripts of the one feed episode that is the same episode: from the followed show
    on that channel, else from the Apple podcast named like the channel. No unique match leaves the pick as it was."""
    from .config import Source, load_sources
    from .ingest import Episode, from_rss, parse_date, same_episode
    from .links import get_json
    from .sources import itunes_by_name

    published = parse_date(pick.get("published"))
    if not published or not pick.get("show"):
        return
    try:
        followed = load_sources(sources_path)[0] if sources_path and sources_path.exists() else []
        src = next((s for s in followed if s.rss and pick.get("channel_id") and s.youtube_channel_id == pick["channel_id"]), None)
        if not src:
            hit = itunes_by_name(pick["show"], get_json)
            src = hit and Source(id="custom", name=hit.get("collectionName", ""), tier=2, rss=hit["feedUrl"])
        if not src:
            return
        video = Episode(id=pick["episode_id"], source_id=src.id, source_name=src.name, tier=2, title=pick["title"], url=pick["url"],
                        published_at=published, youtube_id=pick["youtube_id"], description=pick.get("description") or "",
                        duration=pick.get("duration"))
        matches = [e for e in from_rss(src, published + timedelta(days=4), 8) if same_episode(video, e)]
    except Exception as exc:
        print(f"[custom-run] podcast lookup ERROR {type(exc).__name__}: {str(exc)[:120]}")
        return
    if len(matches) == 1 and matches[0].audio_url:
        pick.update(audio_url=matches[0].audio_url, transcript_urls=matches[0].transcript_urls, feed_url=src.rss)
        print(f"[custom-run] podcast audio found: {src.name} | {matches[0].title[:70]}")

