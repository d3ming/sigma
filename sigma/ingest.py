from __future__ import annotations

import hashlib
import re
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime


from .config import Source
from .feedcache import image_url


@dataclass
class Episode:
    id: str
    source_id: str
    source_name: str
    tier: int
    title: str
    url: str
    published_at: datetime
    youtube_id: str | None = None
    transcript_urls: list | None = None
    transcript_url: str | None = None  # where a reader can open the transcript we used; set by get_transcript
    media_seconds: float | None = None
    transcript_complete: bool | None = None
    audio_url: str | None = None
    description: str = ""
    via: str = ""
    methods: list | None = None
    feed_url: str | None = None
    duration: int | None = None  # seconds, when the feed/search reports it
    style: str = "interview"  # the show's style in sources.yaml; influencer episodes are scored apart (sigma/rank.py)
    image_url: str | None = None
    show_image_url: str | None = None


def canonical_id(guid: str | None, youtube_id: str | None, link: str | None) -> str:
    if guid:
        return "rss:" + hashlib.sha1(guid.encode()).hexdigest()[:16]
    if youtube_id:
        return "yt:" + youtube_id
    return "url:" + hashlib.sha1((link or "").encode()).hexdigest()[:16]


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


UA = {"User-Agent": "sigma/0.1 (+https://github.com/d3ming/sigma)"}
RERUN = re.compile(r"\b(replay|re-?air(ed|ing)?|rebroadcast|encore|rerun|best of|from the archive|originally (aired|released|published))\b", re.I)


def is_rerun(title: str, description: str = "") -> bool:
    return bool(RERUN.search(title or "") or RERUN.search((description or "")[:400]))


def parse_duration(v) -> int | None:
    """itunes:duration: seconds, MM:SS or HH:MM:SS."""
    try:
        parts = [int(float(x)) for x in str(v).strip().split(":")]
    except (TypeError, ValueError):
        return None
    if not parts or len(parts) > 3:
        return None
    sec = 0
    for x in parts:
        sec = sec * 60 + x
    return sec or None


def in_window(dt: datetime, now: datetime, days: int) -> bool:
    return now - timedelta(days=days) <= dt <= now + timedelta(hours=1)


def transcript_links(entry) -> list[dict]:
    links = []
    for key in ("podcast_transcript",):
        val = entry.get(key)
        if isinstance(val, dict):
            links.append(val)
        elif isinstance(val, list):
            links.extend(v for v in val if isinstance(v, dict))
    for link in entry.get("links", []):
        if link.get("rel") == "transcript" or "transcript" in (link.get("type") or ""):
            links.append({"url": link.get("href"), "type": link.get("type")})
    return [l for l in links if l.get("url")]


AUDIO_URL = re.compile(r"\.(mp3|m4a|aac|ogg|opus|wav)(\?|$)|podtrac|swap\.fm|traffic\.megaphone|/redirect\.mp3|chtbl\.com|pdst\.fm", re.I)


def page_url(entry, audio: str | None, feed_link: str | None = None) -> str:
    """Episode page for display. In order: item link, item id/guid when it is itself a page URL, other non-audio
    alternate links, then the show page. Enclosure, audio and tracking URLs never qualify; nothing is invented."""
    guid = entry.get("id") or entry.get("guid")
    cands = [entry.get("link"), guid if isinstance(guid, str) and re.match(r"https?://", guid) else None]
    cands += [l.get("href") for l in entry.get("links", [])
              if l.get("rel") in (None, "alternate") and not (l.get("type") or "").startswith("audio")]
    for u in cands:
        if u and u != audio and not AUDIO_URL.search(u):
            return u
    return feed_link if feed_link and not AUDIO_URL.search(feed_link) else ""


STALE_FEED_DAYS = 45  # a show with no feed episode this long has usually moved to YouTube or stopped


def from_rss(src: Source, now: datetime, days: int, parsed=None) -> list[Episode]:
    """Episodes in the window. Without `parsed`, the feed comes through feedcache (conditional GET, parse in a worker process)."""
    from . import feedcache

    if parsed is None:
        data = feedcache.load_feed(src.rss)
    else:  # an already-parsed feedparser result (tests, callers that parsed it themselves)
        data = feedcache.reduce_parsed(parsed)
        if data["error"]:
            raise ValueError(f"no entries from {src.rss}: {data['error']}")
    dates = [d for e in data["entries"] if (d := parse_date(e.get("published") or e.get("updated")))]
    if dates and max(dates) < now - timedelta(days=STALE_FEED_DAYS):
        # a feed the show stopped updating (it moved to YouTube) fails like a dead one, so find() tries the next finder
        raise ValueError(f"stale feed {src.rss}: newest entry {max(dates).date()}")
    out = []
    for e in data["entries"]:
        dt = parse_date(e.get("published") or e.get("updated"))
        if not dt or not in_window(dt, now, days):
            continue
        audio = next((l.get("href") for l in e.get("links", []) if (l.get("type") or "").startswith("audio")), None)
        out.append(Episode(
            id=canonical_id(e.get("id") or e.get("guid"), None, e.get("link")),
            source_id=src.id, source_name=src.name, tier=src.tier, style=src.style,
            title=e.get("title", "").strip(), url=page_url(e, audio, data["link"]),
            published_at=dt, transcript_urls=transcript_links(e), audio_url=audio,
            description=e.get("summary", "")[:2000], duration=parse_duration(e.get("itunes_duration")),
            image_url=e.get("image_url") or data.get("image_url"),
            show_image_url=data.get("image_url"),
        ))
    return out


def yt_json(args: list[str]) -> list[dict]:
    res = subprocess.run([sys.executable, "-m", "yt_dlp", "-j", "--skip-download", "--no-warnings", "--sleep-requests", "1", *args],
                         capture_output=True, text=True, timeout=300)
    if getattr(res, "returncode", 0):
        why = "not a bot: " if "not a bot" in res.stderr else ""  # the phrase sits before the tail kept here
        raise RuntimeError(f"yt-dlp failed: {why}{res.stderr.strip()[-300:]}")
    return [json.loads(l) for l in res.stdout.splitlines() if l.strip()]


UNWATCHABLE = ("live event will begin", "Premieres in", "members-only content", "Private video", "This video is private")


class Listing(list):
    """A channel listing that may be partial: `error` says what stopped it from being whole."""

    error: str | None = None


def from_youtube(src: Source, now: datetime, days: int, max_items: int = 8) -> list[Episode]:
    from .youtube_art import channel_image

    show_image = channel_image(src)
    out = Listing()
    start, failure = 1, None

    def partial(exc: Exception) -> None:
        out.error = f"ytdlp: partial listing: {type(exc).__name__}: {str(exc)[-200:]}"
        print(f"[youtube] {src.id}: {out.error}")

    while True:
        try:
            uploads = yt_json(["--flat-playlist", "-I", f"{start}:{start + max_items - 1}", src.youtube])
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            if not out:
                raise
            partial(exc)
            return out
        for v in uploads:
            try:
                info = yt_json([f"https://www.youtube.com/watch?v={v['id']}"])
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                if any(m in str(exc) for m in UNWATCHABLE):
                    print(f"[youtube] {src.id}: skip {v['id']}, not watchable: {str(exc)[-120:]}")
                    continue
                failure = exc
                partial(exc)
                if "not a bot" not in str(exc):
                    continue
                if not out:
                    raise
                return out
            if not info:
                continue
            info = info[0]
            ts = info.get("release_timestamp") or info.get("timestamp")
            if ts:
                dt = datetime.fromtimestamp(ts, timezone.utc)
            elif info.get("upload_date"):
                dt = datetime.strptime(info["upload_date"], "%Y%m%d").replace(tzinfo=timezone.utc)
            else:
                continue
            if not in_window(dt, now, days):
                if dt < now - timedelta(days=days):
                    if failure and not out:
                        raise failure  # nothing listed: let the next finder try
                    return out
                continue
            if (info.get("duration") or 0) < 300:
                continue
            out.append(Episode(
                id=canonical_id(None, v["id"], None), source_id=src.id, source_name=src.name, tier=src.tier, style=src.style,
                title=info.get("title", ""), url=f"https://www.youtube.com/watch?v={v['id']}",
                published_at=dt, youtube_id=v["id"], description=(info.get("description") or "")[:2000],
                duration=int(info["duration"]) if info.get("duration") else None,
                image_url=image_url(info.get("thumbnail")), show_image_url=show_image,
            ))
        if failure and not out:
            raise failure
        if len(uploads) < max_items or (out and not src.discover_youtube):
            return out
        start += max_items


def from_itunes(src: Source, now: datetime, days: int, get=None) -> list[Episode]:
    """Apple's copy of the show's episode list, for when the feed host is down. Apple keeps the feed's guid, so an
    episode gets the same id here as from the feed. Apple refreshes every few hours, so the newest may lag."""
    import requests

    r = (get or requests.get)("https://itunes.apple.com/lookup", timeout=30,
                              params={"id": src.itunes_id, "entity": "podcastEpisode", "limit": 20})
    r.raise_for_status()
    results = r.json().get("results", [])
    show_image = next((art for e in results if e.get("wrapperType") == "track" and e.get("kind") == "podcast"
                       and e.get("collectionId") == src.itunes_id
                       and (art := image_url(e.get("artworkUrl600") or e.get("artworkUrl100")))), None)
    rows = [e for e in results if e.get("wrapperType") == "podcastEpisode"]
    dates = [d for e in rows if (d := parse_date(e.get("releaseDate")))]
    if dates and max(dates) < now - timedelta(days=STALE_FEED_DAYS):
        raise ValueError(f"stale on Apple too: newest episode {max(dates).date()}")  # Apple mirrors the stale feed
    out = []
    for e in rows:
        dt = parse_date(e.get("releaseDate"))
        if e.get("wrapperType") != "podcastEpisode" or not dt or not in_window(dt, now, days):
            continue
        out.append(Episode(
            id=canonical_id(e.get("episodeGuid"), None, e.get("trackViewUrl")),
            source_id=src.id, source_name=src.name, tier=src.tier, style=src.style,
            title=e.get("trackName", "").strip(), url=e.get("trackViewUrl") or e.get("episodeUrl", ""),
            published_at=dt, audio_url=e.get("episodeUrl"), description=(e.get("description") or "")[:2000],
            duration=round(e["trackTimeMillis"] / 1000) if e.get("trackTimeMillis") else None,
            image_url=image_url(e.get("artworkUrl600") or e.get("artworkUrl160")),
            show_image_url=show_image,
        ))
    return out


FINDERS = {"rss": from_rss, "itunes": from_itunes, "ytdlp": from_youtube}


def video_id(ep) -> str | None:
    from .links import yt_id

    direct = (getattr(ep, "youtube_id", None) or (ep.id[3:] if ep.id.startswith("yt:") else None)
              or yt_id(getattr(ep, "url", "")))
    if direct:
        return direct
    description = getattr(ep, "description", "")
    linked = re.search(r"watch(?: the)? full (?:show|episode|interview)(?: on youtube)?\s*:\s*(https?://\S+)", description, re.I)
    return yt_id(linked[1]) if linked else None


PART = re.compile(r"\b(?:part|pt|ep|episode)\b\.?\s*(\w+)|#(\d+)", re.I)


def same_release(a: Episode, b: Episode) -> bool:
    """A podcast episode and its YouTube video, by their listings: within a tenth of the same length, and either titles that share
    most of their words, out within four days, or, for a retitled video, the same show and a person named in both, within 18 hours."""
    from .links import channel_matches_show, name_pairs, title_match

    if a.id.startswith("yt:") == b.id.startswith("yt:") or not a.duration or not b.duration:
        return False
    hours = abs((a.published_at - b.published_at).total_seconds()) / 3600
    if hours > 96 or min(a.duration, b.duration) < 0.9 * max(a.duration, b.duration):
        return False
    parts = [PART.findall(e.title.lower()) for e in (a, b)]
    if all(parts) and parts[0] != parts[1]:
        return False
    if title_match(a.title, b.title) >= 0.7:
        return True
    named = [name_pairs(e.title) | name_pairs((e.description or "")[:400]) for e in (a, b)]
    return hours <= 18 and channel_matches_show(a.source_name, b.source_name) and bool(named[0] & named[1])


def same_episode(a: Episode, b: Episode) -> bool:
    """Whether two listings are one episode, before either has a transcript. It leans to no: a wrong yes loses an episode for good,
    a wrong no costs one transcription and sigma.same joins the two afterwards."""
    from .links import durations_agree, strict_similar, title_match, title_numbers

    if a.id == b.id:
        return True
    if video_id(a) and video_id(b):
        return video_id(a) == video_id(b)
    if same_release(a, b):
        return True
    if title_numbers(a.title) != title_numbers(b.title):
        return False
    lengths = durations_agree(a.duration, b.duration)
    if lengths is False or abs((a.published_at - b.published_at).total_seconds()) > 2 * 86400:
        return False
    one_feed = a.source_name == b.source_name and a.id.startswith("yt:") == b.id.startswith("yt:")
    if one_feed and a.published_at.date() == b.published_at.date():
        return title_match(a.title, b.title) >= 0.8
    return bool(lengths) and strict_similar(a.title, b.title) >= 0.96 and len(a.title.split()) >= 4


def publisher_videos(episode) -> set[str]:
    import time
    import requests
    from html import unescape
    from . import feedcache

    url = episode.url
    if not url.startswith(("https://", "http://")):
        return set()
    directory = feedcache.cache_dir()
    cached = feedcache.read_cache(url, directory)
    if cached and "embedded_youtube_ids" in cached:
        return set(cached["embedded_youtube_ids"])
    response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
    response.raise_for_status()
    ids = set(re.findall(r'(?:youtube(?:-nocookie)?\.com/embed/)([A-Za-z0-9_-]{11})', unescape(response.text)))
    feedcache.write_cache(url, directory, {"v": feedcache.VERSION, "url": url, "saved": time.time(),
                                     "embedded_youtube_ids": sorted(ids)})
    return ids


def candidate_counterparts(episode, videos: list[Episode]) -> list[Episode]:
    from .links import durations_agree

    return [video for video in videos
            if abs((episode.published_at - video.published_at).total_seconds()) <= 2 * 86400
            and durations_agree(episode.duration, video.duration) is True]


def add_podcast_media(videos: list[Episode], src: Source, now: datetime, days: int) -> None:
    """Give each video that matches exactly one feed episode that episode's audio and transcripts, so nothing is downloaded
    from YouTube. The video keeps its id and link."""
    try:
        feed = FINDERS["rss"](src, now, days + 4)  # the audio may be out a few days before the video
    except Exception as exc:
        print(f"[ingest] {src.id}: podcast audio lookup ERROR {type(exc).__name__}: {str(exc)[:120]}")
        return
    pairs = [(video, [e for e in feed if same_episode(video, e)]) for video in videos]
    claimed = [matches[0].id for _, matches in pairs if len(matches) == 1]
    for video, matches in pairs:
        if len(matches) == 1 and claimed.count(matches[0].id) == 1:
            video.audio_url, video.transcript_urls = matches[0].audio_url, matches[0].transcript_urls
            video.duration = matches[0].duration or video.duration


def find(src: Source, now: datetime, days: int, health: dict | None = None) -> tuple[list[Episode], str]:
    errors, tried = [], set()
    found, via = None, None
    order = src.order + (["ytdlp"] if src.discover_youtube and "ytdlp" not in src.order else [])
    for how in order:
        tried.add(how)
        try:
            eps = FINDERS[how](src, now, days)
        except Exception as exc:
            errors.append(f"{how}: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        if health is not None and getattr(eps, "error", None):
            health["error"] = eps.error
        if how == "ytdlp" and src.rss and eps and "rss" not in tried:  # a feed that just failed is not asked twice
            add_podcast_media(eps, src, now, days)
        for e in eps:
            e.via, e.methods = e.via or how, src.transcripts or None
        found, via = eps, how
        break
    if found is None:
        if errors and all("stale" in e for e in errors):
            return [], "stale"
        raise LookupError("; ".join(errors) or "no usable source")
    if src.discover_youtube and "ytdlp" not in tried:
        try:
            videos = FINDERS["ytdlp"](src, now, days)
        except Exception as exc:
            error = f"ytdlp: {type(exc).__name__}: {str(exc)[:200]}"
            if health is not None:
                health["error"] = error
            print(f"[ingest] {src.id}: supplemental ERROR {error}")
        else:
            if health is not None and getattr(videos, "error", None):
                health["error"] = videos.error
            pending = []
            for episode in found:
                if video_id(episode) or not candidate_counterparts(episode, videos):
                    continue
                direct = [video for video in videos if same_episode(episode, video)]
                if len(direct) == 1:
                    episode.youtube_id = direct[0].youtube_id
                    continue
                try:
                    embedded = publisher_videos(episode)
                except Exception as exc:
                    print(f"[ingest] {src.id}: publisher video lookup ERROR {type(exc).__name__}: {str(exc)[:120]}")
                    embedded = set()
                matches = [video for video in candidate_counterparts(episode, videos) if video.youtube_id in embedded]
                if len(matches) == 1:
                    episode.youtube_id = matches[0].youtube_id
            for video in videos:
                match = next((e for e in found if same_episode(e, video)), None)
                if match:
                    match.youtube_id = video.youtube_id
                else:
                    ambiguous = [episode for episode in found if not episode.id.startswith("yt:")
                                 and not video_id(episode) and candidate_counterparts(episode, [video])]
                    if ambiguous:
                        pending.append({"episode_id": video.id, "title": video.title, "url": video.url,
                                        "rss_candidates": [episode.id for episode in ambiguous]})
                        continue
                    video.via, video.methods = "ytdlp", src.transcripts or None
                    found.append(video)
            if pending:
                if health is not None:
                    health.update(error=f"{len(pending)} YouTube counterpart(s) need verification", youtube_pending=pending)
                print(f"[ingest] {src.id}: {len(pending)} YouTube counterpart(s) need verification; not queued")
            via += "+ytdlp"
    return found, via


def discover(sources: list[Source], now: datetime, days: int, t3_cap: int, per_source: int = 3,
             health: dict | None = None) -> list[Episode]:
    """health, if given, gets {source id: {via, found (in window, before caps), kept, error, capped (title + date of each
    episode dropped by the per-source or tier-3 cap, so a cap never loses one silently)}}."""
    eps: list[Episode] = []
    t3 = 0
    health = {} if health is None else health

    def look(src):
        try:
            coverage = {}
            result = find(src, now, days, health=coverage) if src.youtube else find(src, now, days)
            return result, None, coverage
        except Exception as exc:
            return None, exc, {}

    # Feeds are independent network calls: fetch them side by side, then apply the per-source and tier-3 caps in source order
    # so the result is the same as a sequential run.
    with ThreadPoolExecutor(min(8, max(1, len(sources)))) as pool:
        looked = list(pool.map(look, sources))
    for src, (res, exc, coverage) in zip(sources, looked):
        if exc is not None:
            print(f"[ingest] {src.id}: ERROR {exc}")
            health[src.id] = {"via": None, "found": 0, "kept": 0, "error": str(exc)}
            continue
        found, how = res
        n = len(found)
        found.sort(key=lambda e: e.published_at, reverse=True)
        kept = found[:per_source]
        if src.tier == 3:
            kept = kept[: max(0, t3_cap - t3)]
            t3 += len(kept)
        capped = [{"title": e.title[:120], "published": e.published_at.isoformat()} for e in found[len(kept):]]  # in the window, over a cap
        found = kept
        print(f"[ingest] {src.id} via {how}: {len(found)} in window" + (f" ({len(capped)} over the cap)" if capped else ""))
        health[src.id] = {"via": how, "found": n, "kept": len(found), "error": None, **coverage, **({"capped": capped} if capped else {})}
        eps.extend(found)
    return eps
