"""Per-podcast links (site, YouTube, Apple, Spotify) kept in show_links.yaml, keyed by the id in sources.yaml.

`fill` only writes blank fields, so a value you edit by hand is never overwritten. Everything it finds comes from
free, public sources: the iTunes lookup, the feed's own channel link, and links on the show's own site.
"""
from __future__ import annotations

import re
from html import unescape
from pathlib import Path

import yaml

from .links import get_json, bad_url, similar

FIELDS = ("site", "youtube", "apple", "spotify")
HEADER = ("# Per-podcast links, keyed by the id in sources.yaml. Edit any value to correct it: `sigma show-links`\n"
          "# only fills blank fields and never overwrites one that is set. Empty string = not found yet.\n")
YT_CHANNEL = re.compile(r"https?://(?:www\.)?youtube\.com/(?:@[\w.-]+|channel/UC[\w-]{22}|c/[\w.-]+)")
SPOTIFY_SHOW = re.compile(r"https?://open\.spotify\.com/show/[A-Za-z0-9]{22}")
# any way a page or feed names a Spotify show: link, embed player, or spotify:show: uri
SPOTIFY_ID = re.compile(r"(?:open\.spotify\.com/(?:embed/)?show/|spotify:show:)([A-Za-z0-9]{22})")
SKIP_PREFIX = ("calls-",)
# Hosting platforms: their pages link to the platform's own YouTube channel, not the show's, so never scrape them for YouTube.
HOSTS = ("spotify.com", "buzzsprout.com", "acast.com", "rss.com", "art19.com", "simplecast.com", "libsyn.com", "anchor.fm",
         "megaphone.fm", "transistor.fm", "omny.fm", "podbean.com", "flightcast.com", "substack.com")


def _page(url: str, timeout: float = 15) -> str:
    import urllib.request
    # a bare "Mozilla/5.0" gets Spotify's server-rendered page; a browser-like UA gets the JS shell with no show title
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def load(path: Path) -> dict:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text()) or {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def save(path: Path, data: dict) -> None:
    path.write_text(HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=200))


def by_name(path: Path) -> dict:
    """Lower-cased show name -> links, for rendering from an episode's `source`."""
    return {v.get("name", "").lower(): v for v in load(path).values() if v.get("name")}


def _first(pattern: re.Pattern, text: str) -> str:
    m = pattern.search(text)
    return m.group(0) if m else ""


def apple_show(src: dict, get=get_json) -> str:
    """Apple Podcasts show page: by itunes_id if the source has one, else a search that must match the feed URL."""
    feed = (src.get("rss") or "").rstrip("/")
    if src.get("itunes_id"):
        hits = get(f"https://itunes.apple.com/lookup?id={src['itunes_id']}").get("results", [])
    else:
        import urllib.parse
        q = urllib.parse.urlencode({"term": src["name"], "media": "podcast", "entity": "podcast", "limit": 10})
        hits = get(f"https://itunes.apple.com/search?{q}").get("results", [])
        hits = [h for h in hits if h.get("feedUrl", "").rstrip("/") == feed or similar(src["name"], h.get("collectionName", "")) >= 0.9]
        hits.sort(key=lambda h: h.get("feedUrl", "").rstrip("/") != feed)
    url = (hits[0].get("collectionViewUrl") or "") if hits else ""
    return url.split("?")[0]


def feed_site(src: dict, parse=None) -> str:
    """The channel-level <link> of the feed, if it is a real page (not a tracking or hosting URL)."""
    if parse is None:
        import feedparser
        parse = feedparser.parse
    link = (parse(src["rss"]).feed.get("link") or "").strip()
    return "" if bad_url(link) else link


def is_host(url: str) -> bool:
    return any(h in url.lower() for h in HOSTS)


def youtube_ok(url: str, name: str, fetch=_page) -> bool:
    """A channel scraped from a site must be titled like the show (youtube.com/@x -> <title>)."""
    m = re.search(r"<title>([^<]*)", fetch(url))
    title = re.sub(r"\s*-\s*YouTube\s*$", "", unescape(m.group(1))) if m else ""
    return similar(name, title) >= 0.5


def spotify_ok(url: str, name: str, fetch=_page, min_sim: float = 0.5) -> bool:
    """The show page's <title> is "<show> | Listen to the Podcast on Spotify" (oEmbed gives the latest episode, not the show)."""
    m = re.search(r"<title>([^<|]*)", fetch(url))
    return similar(name, unescape(m.group(1)).strip()) >= min_sim if m else False


def spotify_candidates(*texts: str) -> list[str]:
    """Spotify show URLs named in the given texts (site html, raw feed xml), most-mentioned first. A feed's item notes
    also advertise other shows, so every candidate still has to pass spotify_ok before it is used."""
    counts: dict[str, int] = {}
    for t in texts:
        for sid in SPOTIFY_ID.findall(t or ""):
            counts[sid] = counts.get(sid, 0) + 1
    return [f"https://open.spotify.com/show/{sid}" for sid, _ in sorted(counts.items(), key=lambda kv: -kv[1])]


_DDG = {"blocked": False}


def spotify_search(name: str, fetch=None) -> list[str]:
    """Opt-in: Spotify show urls from a free DuckDuckGo HTML search. After one rate-limit page ("anomaly") no more searches
    are made in this process. Candidates still have to pass the Spotify title check."""
    import urllib.parse

    from .links import get_text

    if _DDG["blocked"]:
        return []
    q = urllib.parse.urlencode({"q": f"site:open.spotify.com/show {name} podcast"}).encode()
    page = (fetch or get_text)("https://html.duckduckgo.com/html/", data=q)
    if "anomaly" in page.lower():
        _DDG["blocked"] = True
        return []
    return spotify_candidates(urllib.parse.unquote(page))


def yt_channel_search(name: str, run=None) -> str:
    """Opt-in, Mac/residential IP: yt-dlp's channel-filtered YouTube search; only a channel titled like the show is accepted."""
    import subprocess
    import sys
    import urllib.parse

    run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=True).stdout)
    q = urllib.parse.quote_plus(f"{name} podcast")
    out = run([sys.executable, "-m", "yt_dlp", "--flat-playlist", "--playlist-end", "5", "--print", "%(channel_url)s\t%(channel)s",
               f"https://www.youtube.com/results?search_query={q}&sp=EgIQAg%253D%253D"])
    for line in out.splitlines():
        url, _, chan = line.partition("\t")
        # name_like, not similar(): "Big Technology Podcast" scored 0.6+ against "Bloomberg Podcasts" on the shared word alone
        if url.startswith("https://www.youtube.com/") and name_like(name, chan):
            return url
    return ""


def discover(src: dict, get=get_json, fetch=_page, parse=None, ytsearch: bool = False, search=None) -> dict:
    found = {f: "" for f in FIELDS}
    if src.get("youtube_channel_id"):
        found["youtube"] = f"https://www.youtube.com/channel/{src['youtube_channel_id']}"
    elif src.get("youtube"):
        found["youtube"] = re.sub(r"/(videos|streams)/?$", "", src["youtube"])
    for key, fn in (("apple", lambda: apple_show(src, get)), ("site", lambda: feed_site(src, parse))):
        try:
            found[key] = fn()
        except Exception:
            pass
    if "youtube.com/" in found["site"]:  # some feeds list the channel as the show's link
        found["youtube"] = found["youtube"] or found["site"]
        found["site"] = ""
    html = ""
    if found["site"]:
        try:
            html = fetch(found["site"])
        except Exception:
            pass
        if not found["youtube"] and not is_host(found["site"]) and (url := _first(YT_CHANNEL, html)):
            try:
                found["youtube"] = url if youtube_ok(url, src["name"], fetch) else ""
            except Exception:
                pass
    if not found["spotify"]:  # the site's links, then the feed itself (show-notes boilerplate often links the show)
        try:
            raw = fetch(src["rss"]) if src.get("rss") else ""
        except Exception:
            raw = ""
        cands = spotify_candidates(html, raw)
        if not cands and search:  # nothing on the site or in the feed: web search, opt-in
            try:
                cands = search(src["name"])
            except Exception:
                cands = []
        for url in cands[:6]:
            try:
                if spotify_ok(url, src["name"], fetch, min_sim=0.8):  # stricter than 0.5: "Lenny's Reads" is not "Lenny's Podcast"
                    found["spotify"] = url
                    break
            except Exception:
                pass
    if ytsearch and not found["youtube"]:
        try:
            found["youtube"] = yt_channel_search(src["name"])
        except Exception:
            pass
    return found


def fill(sources: Path, links_path: Path, only: set[str] | None = None, discover_fn=discover, ytsearch: bool = False,
         websearch: bool = False) -> dict:
    """Add a row per source and fill blank fields. Returns {id: [fields newly filled]}."""
    srcs = (yaml.safe_load(sources.read_text()) or {}).get("sources", [])
    data, changed = load(links_path), {}
    for src in srcs:
        sid = src.get("id")
        if not sid or sid.startswith(SKIP_PREFIX) or (only and sid not in only):
            continue
        row = data.setdefault(sid, {})
        row.setdefault("name", src["name"])
        for f in FIELDS:
            row.setdefault(f, "")
        todo = [f for f in FIELDS if not row[f]]
        if not todo:
            continue
        opts = {**({"ytsearch": True} if ytsearch else {}), **({"search": spotify_search} if websearch else {})}
        found = discover_fn(src, **opts)
        got = [f for f in todo if found.get(f)]
        for f in got:
            row[f] = found[f]
        changed[sid] = got
    save(links_path, data)
    return changed


# --- verify -----------------------------------------------------------------------------------------------------------

def name_like(show: str, channel: str) -> bool:
    """Channel name and show name share every word of one of them ("Apple" / "Apple Events", "Sourcery with Molly O'Shea" /
    "Sourcery"). Stricter than similar(): "Supply Chain Now" is not "Supply Chained"."""
    def words(t: str) -> set[str]:
        return {w for w in re.sub(r"[^a-z0-9]+", " ", t.lower()).split() if w not in {"the", "show", "podcast", "podcasts", "with", "from"}}
    a, b = words(show), words(channel)
    return bool(a and b) and (a <= b or b <= a)
