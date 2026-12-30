"""Build static pages from checked publication data."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from . import board, clock, creators, speakers as spk, stance
from . import entities as ents
from .creators import norm_show
from .tickers import normalize as norm_ticker
from . import signals_sentiment, signals_site
from .publication_policy import MIN_SCORE
from . import article, guide, passages, trading, voices as voice_mod
from . import research as public_research
from .collection import add_passages, collect, hosted_transcripts, newest_first, subject_episodes
from .paths import data_root
from .site_config import load as load_site_identity
from .catalog import (LINK_FIELDS, claim_date, claim_ts, episode_path, evidence_of, is_private, person_path, person_slug, slug,
                      social_listed, ticker_path)
from .library import moment_link, opens_at_a_time
from .links import yt_id
from .markup import MONTHS, doc, esc, file_of, fmt_ts, human_date, md_of, ml, mlink, mt, plural, safe_url, write

ROOT = Path(__file__).resolve().parent.parent
X_PROFILE = ""
X_LOGO = ('<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path fill="currentColor" d="M18.244 2.25h3.308l-7.227 8.26 8.502 '
          '11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>')
MAKER = ""
BASE_URL = ""
SITE = "Sigma"
PICKS_LABEL = "User picks"
OPERATOR = ""
ANALYTICS_ON = False
WEB = ROOT / "web"
TOKENS = WEB / "tokens.css"  # the shared visual base (see web/WEB_DESIGN.md); the build puts it in front of site.css in style.css
STYLE = WEB / "site.css"
ASSETS = ROOT / "site-assets"  # favicon.svg, favicon.ico, apple-touch-icon.png, icon-192.png: copied to the site root
ICONS = ('<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="icon" href="/favicon.ico" sizes="48x48">'
         '<link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta name="theme-color" content="#080a11">')


def script(name: str) -> str:
    """An inline script whose code is web/js/<name>; the file's final newline is not part of it."""
    return "<script>" + (WEB / "js" / name).read_text(encoding="utf-8").removesuffix("\n") + "</script>"


FONTS = ("https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500;600"
         "&display=swap")


def ext_link(u, text: str, cls: str = "") -> str:
    u = safe_url(u)
    if not u:
        return ""
    c = f' class="{cls}"' if cls else ""
    return f'<a{c} href="{esc(u)}" rel="noopener noreferrer">{esc(text)}</a>'


def scan_title(r: dict) -> str:
    """'Scan Nov 29 – Dec 5, 2026': the whole window the scan covered, the year once when both ends share it."""
    start, end = date.fromisoformat(r["date"]), date.fromisoformat(r["until"])
    if end <= start:
        return f"Scan {human_date(r['date'])}"
    first = f"{MONTHS[start.month - 1]} {start.day}" + ("" if start.year == end.year else f", {start.year}")
    return f"Scan {first} – {human_date(r['until'])}"


def issue_title(r: dict) -> str:
    if r["title"]:
        return r["title"]
    if r["kind"] == "weekly":
        return f"Week of {human_date(r['date'])}"
    if r["kind"] == "scan":
        return scan_title(r)
    return human_date(r["date"], weekday=r["kind"] == "daily")


THEME_BOOT = "try{var t=localStorage.getItem('sigma-theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t}catch(e){}"
_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
MODE_BUTTON = ('<details class="theme-switch"><summary aria-label="Theme" title="Theme">'
               f'<span data-theme-icon="system">{_ICON}<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg></span>'
               f'<span data-theme-icon="light" hidden>{_ICON}<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4"/></svg></span>'
               f'<span data-theme-icon="dark" hidden>{_ICON}<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/></svg></span></summary>'
               '<div class="theme-switch-popover" role="group" aria-label="Theme">'
               f'<button type="button" data-theme-choice="system" aria-pressed="true" aria-label="System theme">{_ICON}<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg><span>System</span></button>'
               f'<button type="button" data-theme-choice="light" aria-pressed="false" aria-label="Light theme">{_ICON}<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4"/></svg><span>Light</span></button>'
               f'<button type="button" data-theme-choice="dark" aria-pressed="false" aria-label="Dark theme">{_ICON}<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/></svg><span>Dark</span></button></div></details>'
               + script("theme-switch.js"))


# Display names and routes of the sections. /tickers/ is the ticker board; /tags/ lists every ticker, person and company.
PODCASTS_NAME, X_NAME = "Podcasts", "X"
FEED_NAME = "Podcasts & YouTube"
SOCIAL_NAME, SOCIAL_PATH, VIDEOS_NAME = "Social", "/social/", "YouTube"  # Social has two sides: YouTube creators at /social/ and X at /x/ (its own pages, unchanged)
SENTIMENT_NAME, SENTIMENT_PATH = "Sentiment", "/sentiment/"  # the ticker board
TICKERS_NAME = "Tickers"  # the list of every ticker with a page, a section of the Tags page; each ticker keeps /tickers/<SYM>.html
TAGS_NAME, TAGS_PATH = "Tags", "/tags/"
OLD_BOARD_PATHS = ("/board/", "/tickers/")  # the board's earlier routes: now redirects (noindex) to SENTIMENT_PATH
NAV_PRIMARY = (("/", "Podcasts & video", "podcasts"), ("/research/", "Research", "research"), ("/find/", "Find", "find"))

SUBJECTS: list[dict] = []  # the unrated topic groups with a published episode; set by _build(), each has a page and a place in the navigation

SITE_YEAR = 0  # the year of the newest data; set by build(). A date in that year is shown without it.


def subject_path(group: dict) -> str:
    return f'/{group["id"]}/'


def subject_note(e: dict) -> str:
    return e["_subject"]["note"] or NOTE if e.get("_subject") else NOTE


def updated_text(v: str) -> str:
    """'Updated Oct 27, 9:12 PM PT' for a timestamp, 'Updated Oct 27' for a date alone, '' when it is neither. Pacific time, as the issues are dated."""
    v = str(v or "")
    if len(v) > 10:
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            dt = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(clock.PACIFIC)
            yr = "" if dt.year == SITE_YEAR else f", {dt.year}"
            return f"Updated {MONTHS[dt.month - 1]} {dt.day}{yr}, {dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'} PT"
        except ValueError:
            pass
    try:
        d = date.fromisoformat(v[:10])
    except ValueError:
        return ""
    return f"Updated {MONTHS[d.month - 1]} {d.day}{'' if d.year == SITE_YEAR else f', {d.year}'}"


def newest_of(*dates) -> str:
    """The latest of the date strings that exist, or '' when none does."""
    return max((str(d)[:10] for d in dates if d), default="")


def deprecated_banner(last: str) -> str:
    """The notice on a retired page that still builds so old links land: it says plainly that the page is an archived
    snapshot and names the newest data behind it, instead of looking fresh."""
    when = f"last data: {esc(human_date(last))}" if last else "no data published yet"
    return f'<p class="deprecated">Deprecated — archived snapshot ({when})</p>'


# Vercel Web Analytics: page views only (the Hobby plan has no custom events, so a search is not recorded: its results load without a
# navigation). The queue stub and the script Vercel serves at this path; no cookies, no package. In the HTML pages only, never in
# Markdown, llms.txt or JSON. Emitted only when site.json sets analytics: true, which needs Web Analytics enabled for the project in the Vercel dashboard: without it the script request is a 404.
ANALYTICS = ('<script>window.va=window.va||function(){(window.vaq=window.vaq||[]).push(arguments)}</script>'
             '<script defer src="/_vercel/insights/script.js"></script>')


def page(title: str, body: str, depth_nav: str = "", desc: str = "", md: str = "", updated: str = "", data_json: str = "") -> str:
    """`updated` is the newest date or timestamp behind the page (the newest run for the home page and issue pages, the episode's date,
    the newest claim for a ticker or person, the newest item the board counts, an X edition's scan-window end); it prints as one muted
    line at the top of the footer. Never the build clock, so a rebuild with no new data changes nothing."""
    shown = SITE if title == SITE else title
    cur = ' aria-current="page"'
    link = lambda h, n, k: f'<a href="{h}"{cur if k == depth_nav else ""}>{n}</a>'
    subjects = [(subject_path(g), esc(g["name"]), g["id"]) for g in SUBJECTS]
    links = "".join(link(*r) for r in (NAV_PRIMARY[0], *subjects, *NAV_PRIMARY[1:]))
    when = updated_text(updated)
    upd = f'<p class="upd">{esc(when)}</p>' if when else ""
    d = f'<meta name="description" content="{esc(desc)}">' if desc else ""
    if md:
        d += f'<link rel="alternate" type="text/markdown" href="{esc(md)}">'
    if data_json:
        d += f'<link rel="alternate" type="application/json" href="{esc(data_json)}">'
    d += '<link rel="describedby" type="text/plain" href="/llms.txt">'
    as_markdown = f'<a class="skip" href="{esc(md)}">Read this page as Markdown</a>' if md else ""
    maker = f'<a class="maker" href="{esc(X_PROFILE)}" rel="me noopener noreferrer">{X_LOGO}{esc(MAKER)}</a>' if MAKER and X_PROFILE else ""
    x_link = f'<a href="{esc(X_PROFILE)}" rel="me noopener noreferrer">X profile</a> · ' if X_PROFILE else ""
    operated = f'Operated by {esc(OPERATOR)} · ' if OPERATOR else ""
    analytics = ANALYTICS if ANALYTICS_ON else ""
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(shown)}</title>{d}<link rel="alternate" type="application/json" href="/runs.json">'
            f'<link rel="preconnect" href="https://fonts.googleapis.com">'
            f'<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
            f'{ICONS}<script>{THEME_BOOT}</script>{analytics}<link rel="stylesheet" href="{FONTS}"><link rel="stylesheet" href="/style.css"></head><body>'
            f'<a class="skip" href="#main">Skip to content</a>{as_markdown}'
            f'<header class="site"><div class="wrap"><div class="id"><a class="brand" href="/">{esc(SITE)}</a>{maker}</div><div class="bar"><nav aria-label="Main">{links}</nav>{MODE_BUTTON}</div></div></header>'
            f'<main id="main"><div class="wrap">{body}</div></main>'
            f'<footer><div class="wrap">{upd}'
            f'<span>{operated}{x_link}<a href="{NOTICE_PATH}">Notice</a> · <a href="/llms.txt">llms.txt</a></span></div></footer></body></html>\n')


def signals_shell() -> signals_site.Shell:
    return signals_site.Shell(SITE, BASE_URL, page)


# ---------------------------------------------------------------- rendering

def ticker_chip(t: str) -> str:
    if is_private(t):
        return f'<span class="chip">{esc(t[8:])}</span>'
    return f'<a class="chip" href="/tickers/{esc(quote(slug(t)))}.html">{esc(t)}</a>'


def in_audio(at: str) -> str:
    return f"{at} in the audio"


def untimed_label(link: str) -> str:
    return "Video" if yt_id(link) else "Episode"


def claim_li(c: dict, show_ep: bool = False) -> str:
    ts = fmt_ts(c.get("timestamp"))
    link = safe_url(c.get("link"))
    stamp = ""
    if ts:
        stamp = (f'<a class="ts" href="{esc(link)}" rel="noopener noreferrer" aria-label="Open at {esc(ts)}">{esc(ts)}</a>'
                 if opens_at_a_time(link) else f'<span class="ts">{esc(in_audio(ts))}</span>{ext_link(link, untimed_label(link))}')
    tk = "".join(ticker_chip(t) for t in c.get("tickers") or [] if isinstance(t, str))
    who = f'<b>{esc(c.get("speaker"))}</b>' if c.get("speaker") else ""
    ep = ""
    if show_ep:
        when = human_date(c.get("date") or c.get("published") or "")
        ttl = esc(c.get("title")) if c.get("title") else ""
        if ttl and c.get("_ep_path"):
            ttl = f'<a href="{esc(c["_ep_path"])}">{ttl}</a>'
        bits = " · ".join(x for x in [show_name(c), ttl, esc(when) if when else ""] if x)
        issue = f' · <a href="{esc(c["_issue_path"])}">Issue</a>' if c.get("_issue_path") else ""
        ep = f'<div class="meta">{bits}{issue}</div>'
    return f'<li><p>{esc(c.get("text"))}</p><div class="by">{who}{stamp}{tk}</div>{ep}</li>'


LISTEN = (  # (field, css class, label, inline icon); shown in this order, only the ones an episode has
    ("youtube_url", "yt", "Watch on YouTube",
     '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2C0 8.1 0 12 0 12s0 3.9.5 5.8a3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1c.5-1.9.5-5.8.5-5.8s0-3.9-.5-5.8zM9.6 15.6V8.4l6.2 3.6-6.2 3.6z"/></svg>'),
    ("apple_url", "ap", "Listen on Apple Podcasts",
     '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="9.6" r="2.5"/><path d="M12 13c1.7 0 2.6 1.1 2.4 2.7l-.5 3.7c-.1.9-.8 1.5-1.9 1.5s-1.8-.6-1.9-1.5l-.5-3.7C9.4 14.1 10.3 13 12 13z"/><path class="ln" d="M7.6 14.3a5.6 5.6 0 1 1 8.8 0"/><path class="ln" d="M5.2 16.4a8.8 8.8 0 1 1 13.6 0"/></svg>'),
    ("spotify_url", "sp", "Listen on Spotify",
     '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="11"/><path class="cut" d="M5.9 9c4.2-1.2 8.6-.8 12.3 1.3"/><path class="cut" d="M6.7 12.4c3.5-.9 7-.5 10 1.2"/><path class="cut" d="M7.6 15.6c2.7-.6 5.2-.3 7.5.9"/></svg>'),
)


def listen_icons(e: dict) -> str:
    """Small icon links to the episode on YouTube, Apple Podcasts and Spotify, in that order; none for a link that is missing.
    A Spotify link that is only the show's page (spotify_kind "show") says so in its name."""
    out = []
    for field, cls, label, svg in LISTEN:
        u = safe_url(e.get(field))
        if not u:
            continue
        if field == "youtube_url" and e.get("influencer"):
            continue  # the red social mark already says YouTube on a creator row; a second identical icon is noise
        if field == "spotify_url" and e.get("spotify_kind") == "show":
            label = "Show on Spotify"
        out.append(f'<a class="lk {cls}" href="{esc(u)}" rel="noopener noreferrer" aria-label="{esc(label)}" title="{esc(label)}">{svg}</a>')
    tx = safe_url(e.get("hosted_transcript_url") or e.get("transcript_url"))
    if tx:
        out.append(f'<a class="lk tx" href="{esc(tx)}" rel="noopener noreferrer" aria-label="Open public transcript" title="Open public transcript">'
                   '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path class="ln" d="M6 3h8l4 4v14H6z"/>'
                   '<path class="ln" d="M9 11h6M9 14.5h6M9 18h4"/></svg><span>Public transcript</span></a>')
    return f'<span class="listen">{"".join(out)}</span>' if out else ""


def show_name(e: dict) -> str:
    """The show's name, linked to its page when it has one."""
    name = esc(e.get("show") or "")
    return f'<a href="{esc(e["_show_path"])}">{name}</a>' if name and e.get("_show_path") else name


def episode_entry(e: dict, i: int, n_claims: int | None = None) -> str:
    claims = e["claims"] if n_claims is None else e["claims"][:n_claims]
    meta = " · ".join(x for x in [show_name(e), esc(human_date(clock.publication_day(e["published"]))) if e.get("published") else ""] if x) + listen_icons(e)
    title = e.get("title") or e.get("id") or ""
    t = ext_link(e.get("url"), title) or esc(title)
    take = f'<p class="take">{esc(e["reason"])}</p>' if e.get("reason") and e["reason"] != title else ""
    cl = f'<ul class="claims">{"".join(claim_li(c) for c in claims)}</ul>'
    anchor = f' id="{esc(episode_anchor(e["id"]))}"' if e.get("id") else ""
    return (f'<article class="entry"{anchor}><div class="n">{i + 1}</div>'
            f'<div><h3>{t}</h3><div class="meta">{meta}</div>{take}{cl}</div></article>')


def shown(r: dict) -> list[dict]:
    return [e for e in r["episodes"] if e["claims"]]


def episode_anchor(eid: str) -> str:
    """id of an episode's entry on its issue page, which a theme's cited lines link to."""
    return "ep-" + slug(eid)


STANCES = {"consensus": "Consensus", "split": "Split", "emerging": "Emerging"}


def came_up_text(t: dict) -> str:
    c = t.get("came_up_in") if isinstance(t.get("came_up_in"), dict) else {}
    n, m = c.get("episodes"), c.get("of")
    if isinstance(n, int) and isinstance(m, int):
        return f"Came up in {n} of {m} episodes"
    return ""


def theme_anchor(i: int) -> str:
    """id of the i-th theme (0-based) on its issue page, which the home page and /themes/ link to."""
    return f"theme-{i + 1}"


def theme_meta(t: dict) -> str:
    stance = f'<span class="stance">{esc(STANCES[t["stance"]])}</span>' if t.get("stance") in STANCES else ""
    return " · ".join(x for x in [stance, esc(came_up_text(t))] if x)


def theme_html(t: dict, on_page: set, i: int = 0, base: str = "") -> str:
    """One theme in full. base is the issue page's path when rendered elsewhere, so cited lines still reach their episode."""
    meta = theme_meta(t)
    chips = "".join(ticker_chip(x) for x in t.get("tickers") or [] if isinstance(x, str) and x)
    lines = []
    for ev in evidence_of(t):
        label = ", ".join(str(x) for x in [ev.get("speaker"), ev.get("show")] if x)
        if not label:
            continue
        tip = f' title="{esc(ev["claim"])}"' if ev.get("claim") else ""
        eid = ev.get("episode_id")
        lines.append(f'<li><a href="{esc(base)}#{esc(episode_anchor(eid))}"{tip}>{esc(label)}</a></li>' if eid in on_page else f"<li>{esc(label)}</li>")
    title = f'<a href="{esc(base)}#{theme_anchor(i)}">{esc(t["title"])}</a>' if base else esc(t["title"])
    return (f'<article class="theme" id="{theme_anchor(i)}"><h3>{title}</h3>'
            + (f'<div class="meta">{meta}</div>' if meta else "")
            + (f'<p class="read">{esc(t["summary"])}</p>' if t.get("summary") else "")
            + (f'<div class="by">{chips}</div>' if chips else "")
            + (f'<ul class="cites">{"".join(lines)}</ul>' if lines else "") + "</article>")


def themes_html(r: dict) -> str:
    th = r.get("themes")
    if not th:
        return ""
    on_page = {e["id"] for e in shown(r)}
    lede = f'<p class="lede">{esc(th["headline"])}</p>' if th.get("headline") else ""
    return lede + "<h2>Themes</h2>" + "".join(theme_html(t, on_page, i) for i, t in enumerate(th["themes"])) + "<h2>Episodes</h2>"


def run_page(r: dict) -> str:
    title = issue_title(r)
    eps = "".join(episode_entry(e, i) for i, e in enumerate(shown(r)))
    return page(f"{title} · {SITE}", f'<h1>{esc(title)}</h1>{themes_html(r)}{eps}',
                "podcasts", f"What executives and investors said: {title}", md=run_md_path(r["name"]), updated=r["date"])


def run_href(r: dict) -> str:
    return f'/runs/{quote(r["name"])}/'


def run_list(runs: list[dict]) -> str:
    """Issues as a list; a week with themes shows its headline under the title."""
    items = []
    for r in runs:
        th = r.get("themes") or {}
        sub = f'<div class="meta">{esc(th["headline"])}</div>' if th.get("headline") else ""
        items.append(f'<li><a href="{esc(run_href(r))}">{esc(issue_title(r))}</a>{sub}</li>')
    return f'<ul class="issues">{"".join(items)}</ul>'


def latest_themes(runs: list[dict]) -> dict | None:
    return next((r for r in runs if r.get("themes")), None)


def themes_brief(r: dict) -> str:
    """A week's themes as linked titles with stance and reach, for the home page."""
    href = run_href(r)
    items = "".join(f'<li><a href="{esc(href)}#{theme_anchor(i)}">{esc(t["title"])}</a>'
                    + (f'<div class="meta">{theme_meta(t)}</div>' if theme_meta(t) else "") + "</li>"
                    for i, t in enumerate(r["themes"]["themes"]))
    lede = f'<p class="lede">{esc(r["themes"]["headline"])}</p>' if r["themes"].get("headline") else ""
    return (f'<h2 style="margin-top:0"><a href="{esc(href)}" style="text-decoration:none">Themes · {esc(issue_title(r))}</a></h2>'
            f'{lede}<ul class="issues">{items}</ul><p class="theme-more"><a href="/themes/">All themes &rarr;</a></p>')


SOCIAL_TIP = "YouTube: creators who pick stocks, rated on their calls apart from the interviews"
YT_LOGO = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path fill="currentColor" d="M9 7.5v9l7.5-4.5z"/></svg>'


def social_mark(tip: bool = True) -> str:
    """The YouTube tile, like a lens tile: it marks a creator episode and the YouTube side of Social."""
    t = f' data-tip="{SOCIAL_TIP}" aria-label="{SOCIAL_TIP}" role="img"' if tip else ' aria-hidden="true"'
    return f'<span class="mark social"{t}>{YT_LOGO}</span>'


def social_switch(cur: str, has_x: bool = True) -> str:
    """YouTube | X, the two sides of Social, at the top of every page of both. Plain links; the page you are on is current."""
    on = ' aria-current="page"'
    x = f'<a href="/x/"{on if cur == "x" else ""}>{x_mark()}{X_NAME}</a>' if has_x else ""
    return (f'<nav class="seg" aria-label="{SOCIAL_NAME}">'
            f'<a href="{SOCIAL_PATH}"{on if cur == "videos" else ""}>{social_mark(False)}{VIDEOS_NAME}</a>{x}</nav>')


SORTS = (("rating", "Rating"), ("newest", "Newest"))
# One list can be read two ways. The server writes it in its default order, so a page works without a script; the reader's other pick
# reorders it here. Every row carries data-s (rating) and data-d (date); a tie keeps the row's place in the default order (data-i).
SORT_JS = script("sort.js")


def sort_bar(list_id: str, default: str, key: str = "") -> str:
    """Rating | Newest for the list `list_id`, which is written in the `default` order. Hidden until the script runs, since it does nothing without it.
    The home page opens on Rating: flagship reviewed episodes lead, newest first within a score, and Newest is one click away. The reader's
    pick is kept per list in the browser (`sigma-sort-<list id>`)."""
    btns = "".join(f'<button type="button" data-s="{k}" aria-pressed="{"true" if k == default else "false"}">{n}</button>' for k, n in SORTS)
    key_attr = f' data-key="{key}"' if key else ""
    return f'<div class="seg sort" role="group" aria-label="Sort" data-list="{list_id}" data-default="{default}"{key_attr} hidden>{btns}</div>'


WINDOWS = (("7", "Week"), ("30", "Month"), ("90", "3 months"), ("0", "All"))
TOP_JS = script("top.js")
FEED_COLUMNS = '<div class="feed-columns" aria-hidden="true"><span>Date</span><span>Episode</span><span>Rating</span></div>'


# The newest day's rows (at most eight) are fetched one at a time when the browser is idle, any other row when a
# pointer, finger or the keyboard reaches it, so opening one is usually instant; if it is not in yet a loading line shows. Without a script the
# title stays a link to the episode's page; the script turns it into a disclosure button (aria-expanded) and the whole card toggles on a click
# that is not on a link or a control. A failed fragment says so, links the page, and is tried again on the next open, not on every hover.
EPC_JS = script("episode-fold.js")


def rating_hint(n) -> str:
    return f"Rated {n} out of 10."


def rating_bar(e: dict, hint: str = "") -> str:
    """The rating as a bar, with the explanation on hover and focus; nothing for an episode that was not scored."""
    if not isinstance(e.get("score"), int):
        return ""
    h = esc(hint or rating_hint(e["score"]))
    return f'<span class="meter" style="--n:{int(e["score"])}" role="img" aria-label="{h}" data-tip="{h}"><b>{e["score"]}</b><span>/10</span></span>'


def top_episodes(reg: dict) -> list[dict]:
    """Every scored episode at or above the bar, best first, then better tier, then newest (as rank-merge orders)."""
    eps = [e for e in reg.values() if isinstance(e.get("score"), int) and e["score"] >= MIN_SCORE]
    return sorted(eps, key=lambda e: (-e["score"], e.get("tier") or 3, "".join(chr(255 - ord(c)) for c in e["date"]), e["id"]))


def claims_path(eid: str) -> str:
    """The small fragment of one episode's timestamped summaries (bare HTML, fetched when a home-page row is opened).
    The URL has no .html: vercel.json sets cleanUrls, which redirects .html URLs, so the fragment is fetched at the
    clean address and the build writes the .claims.html file that address serves."""
    return f"/episodes/{quote(slug(eid))}.claims"


def episode_image(e: dict, large: bool = False) -> str:
    source = e.get("_show_art_url", "")
    if large:
        video = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})(?:[&?/#]|$)", e.get("youtube_url") or "")
        source = f"https://i.ytimg.com/vi/{video[1]}/hqdefault.jpg" if video else safe_url(e.get("image_url"))
    target = safe_url(e.get("youtube_url")) or safe_url(e.get("url"))
    if not source and large:
        return ""
    placeholder = not source
    source = source or "/podcast-placeholder.svg"
    alt = "Show artwork unavailable" if placeholder else e.get("show") or e.get("title") or "Episode"
    width = 160 if large else 90
    hide_unavailable = ' onerror="this.hidden=true"' if large else ""
    image = f'<img class="episode-image" src="{esc(source)}" alt="{esc(alt)}" loading="lazy" decoding="async" width="{width}" height="90"{hide_unavailable}>'
    return f'<a class="episode-image-link{" hero" if large else ""}" href="{esc(target)}" rel="noopener noreferrer">{image}</a>' if target else image


def editor_timestamp_url(e: dict, start: int) -> str:
    clock_ = e.get("_editor_clock")
    return moment_link(clock_, f'https://www.youtube.com/watch?v={clock_["video"]}', start) if clock_ else ""


def moment_of(e: dict, start: int) -> int:
    """`start` on the clock of the recording editor_timestamp_url opens."""
    return max(0, start - e["_editor_clock"]["offset"]) if e.get("_editor_clock") else start


def editor_stamp(e: dict, item: dict) -> str:
    label = f'{fmt_ts(moment_of(e, item["start"]))}–{fmt_ts(moment_of(e, item["end"]))}'
    url = editor_timestamp_url(e, item["start"])
    return f'<a class="ts" href="{esc(url)}" rel="noopener noreferrer">{esc(label)}</a>' if url else f'<span class="ts">{esc(in_audio(label))}</span>'


def key_insights_html(e: dict, anchor: bool = False) -> str:
    items = []
    for n, insight in enumerate(e.get("key_insights") or [], 1):
        why = f'<p>{esc(insight["why_it_matters"])}</p>' if insight.get("why_it_matters") else ""
        inference = f'<p><b>Editorial inference:</b> {esc(insight["inference"])}</p>' if insight.get("inference") else ""
        items.append(f'<li{f' id="insight-{n}"' if anchor else ""}><details class="insight"><summary>{esc(insight["title"])}</summary>'
                     f'<div><p>{esc(insight["text"])}</p>{why}{inference}'
                     f'<div class="meta">{esc(insight["speaker"])} · {editor_stamp(e, insight)}</div></div></details></li>')
    section_id = ' id="key-insights"' if anchor else ""
    return f'<section class="key-insights"{section_id}><h2>Key insights</h2><ol>' + "".join(items) + '</ol></section>'


def dense_summary_html(e: dict) -> str:
    sections = []
    for i, section in enumerate(e.get("dense_summary") or []):
        paragraphs = "".join(f'<p>{esc(text)}</p>' for text in section["text"].split("\n\n") if text.strip())
        sections.append(f'<section id="summary-{i + 1}"><h3>{editor_stamp(e, section)} {esc(section["title"])}</h3>{paragraphs}</section>')
    return '<section class="dense-summary" id="dense-summary"><h2>Episode timeline</h2>' + "".join(sections) + '</section>' if sections else ""


REFERENCE_LABELS = {"related": "Related reading", "inferred": "Identification inferred"}


def references_html(e: dict) -> str:
    items = []
    for reference in e.get("references") or []:
        title = ext_link(reference["url"], reference["title"])
        meta = [esc(reference.get("source")), REFERENCE_LABELS.get(reference["relationship"], "")]
        if "start" in reference:
            start = reference["start"]
            at = fmt_ts(moment_of(e, start))
            meta.append(ext_link(editor_timestamp_url(e, start), at, "ts") or in_audio(at))
        meta.extend(ext_link(link["url"], link["title"]) for link in reference.get("supporting_urls", []))
        details = " · ".join(filter(None, meta))
        foot = f'<div class="meta">{details}</div>' if details else ""
        items.append(f'<li><h3>{title}</h3><p>{esc(reference["context"])}</p>{foot}</li>')
    return '<section class="episode-references" id="episode-references"><h2>References</h2><ul class="claims">' + "".join(items) + '</ul></section>' if items else ""


def claims_fragment(e: dict) -> str:
    """What an opened home-page row shows: the episode's summaries with their timestamps, then the way to its own page."""
    cls = "claims influencer" if e.get("influencer") else "claims"
    content = key_insights_html(e) if e.get("key_insights") else f'<ul class="{cls}">{"".join(claim_li(c) for c in e["claims"])}</ul>'
    return content + f'<p class="meta"><a href="{esc(e["page"])}">Open the episode page</a></p>\n'


def pick_badge(e: dict) -> str:
    return f'<a class="chip" href="/find/?picks=1">{esc(PICKS_LABEL)}</a> ' if e.get("user_pick") else ""


def top_entry(e: dict, newest_day: str = "", why: str = "", anchor: str = "", expand: bool = False, below_top: bool = False) -> str:
    """One episode row: lens marks, show, date, rating and the one-line take. `why` says how a company page found it;
    `also` is the same guest's other episodes folded under this row. `expand` makes the row open to the episode's timestamped
    summaries, loaded from claims_path on the first open (the home page). Without a script the title is still a link to the episode's page."""
    title = e.get("title") or e["id"]
    t = f'<a href="{esc(e["page"])}">{esc(title)}</a>' if e.get("page") else (ext_link(e.get("url"), title) or esc(title))
    fold = bool(expand)
    day = clock.publication_day(e["published"]) if e.get("published") else ""
    when = esc(human_date(day)) if day else ""
    meta = " · ".join(x for x in [show_name(e), "" if fold else when, esc(why)] if x) + listen_icons(e)
    if fold and not e.get("_show_art_url") and not any(e.get(field) for field, *_ in LISTEN):
        source = episode_source_link(e)
        if source:
            meta += f" {source}"
    take = f'<p class="take">{esc(e["reason"])}</p>' if e.get("reason") and not e.get("key_insights") else ""
    rated = rating_bar(e, influencer_hint(e["score"]) if e.get("influencer") and isinstance(e.get("score"), int) else "")
    picks = f'<ul class="claims influencer">{"".join(claim_li(c) for c in e["claims"][:5])}</ul>' if e.get("influencer") and e["claims"] else ""
    score = e["score"] if isinstance(e.get("score"), int) else ""
    anchor_attr = f' id="{anchor}"' if anchor else ""
    fresh = " data-new" if newest_day and e["date"][:10] == newest_day else ""
    published = esc(publication_sort_value(e))
    li = f'<li class="entry{" fold" if fold else ""}" data-d="{esc(e["date"])}" data-published="{published}" data-s="{score}"{fresh}{anchor_attr}{" hidden" if below_top else ""}>'
    panel_id = f'epb-{quote(str(e["id"]), safe="")}'
    toggle = f'<button type="button" class="epc-t" aria-label="Toggle details for {esc(title)}" aria-controls="{panel_id}" aria-expanded="false"></button>' if fold else ""
    heading = f'<h3>{t}{toggle}</h3><div class="meta">{"" if fold else rated}{e.get("_marks", "")}{meta} {pick_badge(e)}</div>'
    image = episode_image(e)
    identity = " show-identity"
    head = (f'<div class="episode-head{identity}">{image}<div>{heading}</div></div>' if image else heading) + ("" if fold else take + picks)
    if fold:
        if e.get("page") and (e.get("claims") or e.get("key_insights")):
            details = f'<div class="epb" id="{panel_id}" data-src="{esc(claims_path(e["id"]))}" data-page="{esc(e["page"])}" hidden>{take}<p class="meta eps" role="status"></p></div>'
        else:
            static_details = take or '<p class="meta">No transcript claims are available.</p>'
            details = f'<div class="epb" id="{panel_id}" hidden>{static_details}</div>'
    else:
        details = ""
    body = details
    date = f'<time class="entry-date" datetime="{esc(day)}">{when}</time>' if fold and when else ""
    rating = f'<div class="entry-rating">{rated}</div>' if fold and rated else ""
    return f'{li}{date}<div class="entry-content">{head}{body}</div>{rating}</li>'


SOCIAL_MAX = 100  # newest influencer videos listed on /social/; the list grows every day


def influencer_hint(n) -> str:
    return f"Rated {n} out of 10 as social commentary."


def social_episodes(ireg: dict) -> list[dict]:
    """The newest SOCIAL_MAX listed influencer episodes, newest first."""
    return sorted(filter(social_listed, ireg.values()), key=lambda e: (e["date"], e["id"]), reverse=True)[:SOCIAL_MAX]


def run_redirect(r: dict, home_days: set[str]) -> str:
    """Where the address of a daily issue, or of an issue with no episode of its own to show, sends a reader: its day on the
    home page (/#d-DATE), or "" when the home page has no row
    that day (nothing that came out that day met the feed rating floor; the picks may be from the day before). The issue then
    keeps its own page, so its address never lands on an anchor that is not there. A run of an unrated subject goes to its page."""
    if r.get("_subject"):
        return subject_path(r["_subject"])
    day = r["date"][:10]
    return f"/#d-{day}" if (r["kind"] == "daily" or not shown(r)) and day in home_days else ""


def publication_sort_value(episode: dict) -> str:
    for value in (episode.get("published"), episode.get("date")):
        if not value:
            continue
        raw = str(value)
        try:
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if len(raw) <= 10:
            return moment.date().isoformat()
        moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return ""


def feed_rows(reg: dict, ireg: dict | None = None) -> list[dict]:
    selected = {}
    for episode in [*top_episodes(reg), *social_episodes(ireg or {})]:
        selected.setdefault(str(episode["id"]), episode)
    rows = sorted(selected.values(), key=lambda episode: str(episode["id"]))
    return sorted(rows, key=publication_sort_value, reverse=True)


def top_html(reg: dict, runs: list[dict] | None = None, ent: ents.Entities | None = None, ireg: dict | None = None) -> str:
    rows = feed_rows(reg, ireg)  # newest first; the stable re-sort by score keeps that order inside each rating
    rows.sort(key=lambda e: -(e["score"] if isinstance(e.get("score"), int) else -1))
    picks = f'<a class="chip" href="/find/?picks=1">{esc(PICKS_LABEL)}</a>' if any(e.get("user_pick") for e in [*reg.values(), *(ireg or {}).values()]) else ""
    search_label = "Search titles, guests and summaries"
    browse = (f'<div class="top-head"><h1>{FEED_NAME}</h1>'
              f'<form class="browse-search" action="/find/" role="search">'
              f'<input type="search" name="q" aria-label="{search_label}" placeholder="Search episodes">'
              '<button type="submit">Find</button></form>'
              f'<div class="browse-links">{picks}<nav aria-label="Episode directories">'
              '<a href="/shows/">Shows</a><a href="/tags/#people">People</a><a href="/tags/#companies">Companies</a>'
              '</nav></div></div>')
    if not rows:
        return f'<section class="browse-feed">{browse}</section>'
    tabs = "".join(f'<button type="button" data-w="{w}" aria-pressed="false">{n}</button>' for w, n in WINDOWS)
    newest_day = max((e["date"][:10] for e in rows), default="")
    seen = set()
    items = []
    for episode in rows:
        day = episode["date"][:10]
        anchor = f"d-{day}" if day and day not in seen else ""
        if day:
            seen.add(day)
        items.append(top_entry(episode, newest_day, anchor=anchor, expand=True,
                               below_top=not (isinstance(episode.get("score"), int) and episode["score"] >= 7)))
    return (f'<section class="browse-feed">{browse}<div class="feed-controls">'
            f'<div class="windows" role="group" aria-label="Time window">{tabs}</div>'
            f'<div class="seg topfilter" role="group" aria-label="Rating filter"><button type="button" data-f="top" aria-pressed="true">Top 7+</button><button type="button" data-f="all" aria-pressed="false">All</button></div>'
            f'{sort_bar("top", "rating", key="podcasts-youtube-v1")}</div>'
            f'{FEED_COLUMNS}<ol class="top" id="top">{"".join(items)}</ol>'
            f'<p class="meta" id="top-none" hidden>No episodes match this view. Try All or a longer window.</p></section>{SORT_JS}{TOP_JS}{EPC_JS}')


def index_page(runs: list[dict], reg: dict | None = None, ent: ents.Entities | None = None, md: str = "/index.md", side: str = "", ireg: dict | None = None) -> str:
    """`side` is the Signals panel: with it the page is two columns on a wide screen (podcasts, then the panel), stacked on a phone."""
    if not runs:
        body = top_html(reg or {}, runs, ent, ireg)
        return page(SITE, body or "<h1>Podcasts &amp; YouTube</h1>", "podcasts", SUMMARY, md=md)
    body = top_html(reg or {}, runs, ent, ireg)
    rest = ""
    if tr := latest_themes(runs):
        rest += f'<div style="margin-top:{"3.2em" if body else "0"}">{themes_brief(tr)}</div>'
    anchor = " id=issues"
    for kind, heading in (("weekly", "Weekly issues"), ("scan", "Scans"), ("custom", "Special issues")):  # a daily issue is its day in the Newest list above
        if same := [x for x in runs if x["kind"] == kind and shown(x) and not x.get("_subject")]:
            rest += f'<h2{anchor}>{heading}</h2>{run_list(same)}'
            anchor = ""
    main = body + rest
    if side:
        main = f'<div class="duo"><div class="duo-side">{side}</div><div class="duo-main">{main}</div></div>'
    return page(SITE, main, "podcasts", SUMMARY, md=md,
                updated=runs[0]["date"])  # a run holds a date, not a time


def themes_page(runs: list[dict]) -> str:
    """Every week's themes, newest week first, each linking back to its issue."""
    body = "<h1>Themes</h1>"
    for r in runs:
        th = r.get("themes")
        if not th:
            continue
        href = run_href(r)
        on_page = {e["id"] for e in shown(r)}
        body += (f'<h2><a href="{esc(href)}" style="text-decoration:none">{esc(issue_title(r))}</a></h2>'
                 + (f'<p class="lede">{esc(th["headline"])}</p>' if th.get("headline") else "")
                 + "".join(theme_html(t, on_page, i, href) for i, t in enumerate(th["themes"])))
    if not latest_themes(runs):
        body += "<p>No themes yet.</p>"
    return page(f"Themes · {SITE}", body, "themes", "The themes that crossed episodes, week by week.", md="/themes.md",
                updated=newest_of(*(r["date"] for r in runs if r.get("themes"))))


# ---------------------------------------------------------------- ticker board (the Tickers page)


BOARD_JS = script("board.js")


def short_date(iso: str) -> str:
    """A short month and day."""
    return human_date(iso).rsplit(",", 1)[0]


def board_row(r: dict, page_sym: str = "") -> str:
    label = r["label"]
    cls = signals_sentiment.CLASS[r["label"]]
    name = r.get("market_label") or r["ticker"]
    title = esc(name)
    items = "".join(
        f'<li><b>{esc(item["speaker"])}</b> · <span class="st {"pos" if item["vote"] > 0 else "neg" if item["vote"] < 0 else "zero"}">{esc(signals_sentiment.label_for(item["vote"]))}</span>'
        + "".join(f'<p>{esc(short_date(source["date"]))}'
                  + (f' · {esc(source["where"])}' if source["where"] and source["where"] != item["speaker"] else "")
                  + (f' · {ext_link(source["link"], "Source", "ts")}' if safe_url(source["link"]) else "")
                  + f' · {esc(signals_sentiment.label_for(source["stance"]))}: {esc(source["reason"])}</p>'
                  for source in item["evidence"]) + '</li>' for item in r["items"])
    votes = f'{r["bull"]} bullish · {r["bear"]} bearish' + (f' · {r["neutral"]} neutral' if r["neutral"] else "")
    page_link = f' · <a href="{esc(ticker_path(page_sym))}">{esc(name)} page</a>' if page_sym else ""
    return (f'<li data-net="{r["net"]}" data-voices="{r["sources"]}"><details><summary><span class="bt">{title}</span>'
            f'<span class="bn">{esc(r["name"])}</span><span class="bs {cls}">{esc(label)}</span>'
            f'<span class="bmeta"><span class="bm">{r["sources"]} {"voice" if r["sources"] == 1 else "voices"}</span><span class="bl">{esc(short_date(r["last"]))}</span></span>'
            f'</summary><p class="sent-votes">{votes}{page_link}</p><ul class="bi">{items}</ul></details></li>')


def board_html(sc: dict, pub: dict | None = None) -> str:
    market = sc.get("market") or []
    market_html = ('<h2>Market</h2><ol class="board">' + "".join(board_row(row) for row in market) + '</ol>') if market else ""
    columns = '<div class="board-cols" aria-hidden="true"><span>Ticker</span><span>Company</span><span>Sentiment</span><span>Voices</span><span>Last</span></div>'
    controls = ('<div class="seg" role="group" aria-label="Sentiment order"><button type="button" data-o="voices" aria-pressed="true">Most voices</button>'
                '<button type="button" data-o="bull" aria-pressed="false">Bullish</button><button type="button" data-o="bear" aria-pressed="false">Bearish</button></div>')
    rows = sc["rows"]
    last = newest_of(*(row["last"] for row in rows + market)) or sc["as_of"]
    body = (f'{deprecated_banner(last)}<h1>{SENTIMENT_NAME}</h1><p class="meta">Past {sc["days"]} days · {esc(human_date(sc["as_of"]))}</p>{market_html}'
            f'<div class="board-head"><h2>Tickers</h2>{controls}</div>'
            + (columns + '<ol class="board" id="board">' + "".join(board_row(row, page_sym=(pub or {}).get(row["ticker"], "")) for row in rows) + '</ol>' + BOARD_JS
               if rows else '<p>No directional views in this window.</p>'))
    return page(f"{SENTIMENT_NAME} · {SITE}", body, "sentiment", md=md_of(SENTIMENT_PATH),
                )


def board_md(sc: dict) -> str:
    out = [f"# {SENTIMENT_NAME}", "", f"Past {sc['days']} days, as of {human_date(sc['as_of'])}.", ""]
    for row in [*(sc.get("market") or []), *sc["rows"]]:
        out += [f"## {row.get('market_label') or row['ticker']}: {row['label']}", "",
                f"{row['bull']} bullish, {row['bear']} bearish, {row['neutral']} neutral; {plural(row['sources'], 'voice')}.", ""]
        for item in row["items"]:
            out += [f"- {mt(item['speaker'])}: {signals_sentiment.label_for(item['vote'])}"]
            out += [f"  - {mlink(source['date'], source['link']) if safe_url(source['link']) else source['date']}: {signals_sentiment.label_for(source['stance'])} · {mt(source['reason'])}"
                    for source in item["evidence"]]
        out += [""]
    return doc(out)


def board_pages(published: Path, reg: dict, ireg: dict, pages: dict) -> tuple[str, str]:
    episodes = {**{key: ("deep", episode["score"]) for key, episode in reg.items()},
                **{key: ("social", episode["score"]) for key, episode in ireg.items()}}
    scores = board.build(published, episodes)
    return board_html(scores, pages), board_md(scores)


# ---------------------------------------------------------------- paths and URLs

def absu(path: str) -> str:
    return BASE_URL.rstrip("/") + path


def run_path(name: str) -> str:
    return f"/runs/{quote(name)}/"


def run_md_path(name: str) -> str:
    return f"/runs/{quote(name)}.md"


def company_path(cid: str, ext: str = "html") -> str:
    return f"/companies/{quote(cid)}.{ext}"


def show_path(name: str, ext: str = "html") -> str:
    return f"/shows/{quote(person_slug(name))}.{ext}"


def creator_path(cid: str, ext: str = "html") -> str:
    return f"/creators/{quote(cid)}.{ext}"


def lens_tip(l: dict) -> str:
    return f'{l.get("name")}: {l.get("about")}'


def lens_mark(ent: ents.Entities, lid: str, tip: bool = True) -> str:
    """The small tile that says which lens an episode is in; hovering or focusing it says what the lens means."""
    l = ent.lenses.get(lid) or {}
    t = f' data-tip="{esc(lens_tip(l))}" aria-label="{esc(lens_tip(l))}" role="img"' if tip else ' aria-hidden="true"'
    return f'<span class="mark {esc(lid)}"{t}>{esc(l.get("mark") or lid)}</span>'


# ---------------------------------------------------------------- HTML pages: tickers, people, episodes

def tickers_chips(pub: dict) -> str:
    chips = "".join(
        f'<li><a class="chip" href="{esc(ticker_path(t))}">{esc(t)}</a><span class="ct">{len(v)}</span></li>'
        for t, v in sorted(pub.items(), key=lambda kv: (-len(kv[1]), kv[0])))
    return f'<ul class="tickers">{chips}</ul>'


def ticker_page(sym: str, claims: list[dict], social: list[dict] = ()) -> str:
    """Interview claims first; claims from influencer episodes follow under their own heading, in a dashed rule."""
    claims = sorted(claims, key=lambda c: (claim_date(c), c.get("score") or 0), reverse=True)
    li = "".join(claim_li(c, show_ep=True) for c in claims)
    body = f'<h1>{esc(sym)}</h1>' + (f'<ul class="claims">{li}</ul>' if claims else "")
    if social:
        body += f'<h2>Social</h2><ul class="claims influencer">{"".join(claim_li(c, show_ep=True) for c in newest_first(list(social)))}</ul>'
    return page(f"{sym} · {SITE}", body, "tags", md=md_of(ticker_path(sym)), updated=newest_of(*(claim_date(c) for c in [*claims, *social])))


def people_chips(people: dict) -> str:
    chips = "".join(
        f'<li><a class="chip" href="{esc(person_path(p["slug"]))}">{esc(p["name"])}</a><span class="ct">{len(p["claims"])}</span></li>'
        for p in sorted(people.values(), key=lambda p: (-len(p["claims"]), p["name"])))
    return f'<ul class="tickers">{chips}</ul>'


def roles_of(p: dict) -> list[str]:
    return [r for r, _ in p["roles"].most_common()]


def speaker_profiles(reg: dict) -> dict[str, dict]:
    """person slug -> {row, episodes}: the profile row from the newest episode that lists the person as a speaker, and every
    episode page that does, newest first."""
    out: dict[str, dict] = {}
    for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        for s in (e.get("speakers") or []) if e["page"] else []:
            if isinstance(s, dict) and s.get("name"):
                out.setdefault(person_slug(s["name"]), {"row": s, "episodes": []})["episodes"].append(e)
    return out


def speaker_label(s: dict) -> str:
    return " · ".join(esc(x) for x in (s.get("role"), s.get("kind")) if x)


def profile_links(row: dict) -> list[tuple[str, str]]:
    """(label, url) for the person's own links, then the SEC EDGAR filer page built from the fund's CIK."""
    out = [(str(l.get("label")), safe_url(l.get("url"))) for l in row.get("links") or [] if isinstance(l, dict)]
    fund = row.get("fund") or {}
    if fund.get("cik"):
        out.append(("SEC EDGAR filings", spk.edgar_url(fund["cik"])))
    return [(label, url) for label, url in out if url]


def profile_facts(row: dict) -> list[str]:
    """Plain-text facts about a person: role, kind, and a fund whose CIK no filing has confirmed."""
    fund = row.get("fund") or {}
    return [x for x in (row.get("role"), row.get("kind")) if x] + \
        ([f"{fund['name']}: CIK not confirmed"] if fund.get("name") and not fund.get("cik") else [])


def profile_html(prof: dict | None, seen: list[str] = ()) -> str:
    if not prof:
        return ""
    row = prof["row"]
    facts = [f for f in profile_facts(row) if f not in seen]
    out = f'<p class="meta">{esc(" · ".join(facts))}</p>' if facts else ""
    links = " · ".join(ext_link(url, label) for label, url in profile_links(row))
    out += f'<p class="meta">{links}</p>' if links else ""
    eps = "".join(f'<li><a href="{esc(e["page"])}">{esc(e.get("title") or e["id"])}</a> · {show_name(e)} · {esc(human_date(e["date"]))}</li>'
                  for e in prof["episodes"])
    return out + (f'<h2 style="margin-top:1.6em">Speaks in</h2><ul>{eps}</ul>' if eps else "")


def person_page(p: dict, aff: tuple | None = None, cos: dict | None = None, prof: dict | None = None) -> str:
    roles = roles_of(p)
    co = (cos or {}).get(aff[0]) if aff else None
    where = (f'<a href="{esc(company_path(co["id"]))}">{esc(co["name"])}</a>' + (f' · {esc(aff[1])}' if aff[1] else "")) if co else ""
    sub = f'<p class="meta">{where}</p>' if where else ""
    sub += f'<p class="meta">{esc(" · ".join(roles))}</p>' if roles else ""
    sub += profile_html(prof, roles)
    li = "".join(claim_li(c, show_ep=True) for c in newest_first(p["claims"]))
    return page(f"{p['name']} · {SITE}", f'<h1>{esc(p["name"])}</h1>{sub}<ul class="claims" style="margin-top:2em">{li}</ul>',
                "tags", md=md_of(person_path(p["slug"])), updated=newest_of(*(claim_date(c) for c in p["claims"])))


def by_claims(shows: dict) -> list[tuple]:
    return sorted(shows.items(), key=lambda kv: (-sum(len(e["claims"]) for e in kv[1]), kv[0]))


def show_topics(ent: ents.Entities, name: str) -> list[str]:
    return ent.show_topics.get(person_slug(name or ""), [])


def tag_groups(shows: dict, ent: ents.Entities) -> list[tuple]:
    """[(topic, label, [(show, episodes), ...]), ...] in the order of entities.json (group by group); untagged shows last, under Other."""
    ranked = by_claims(shows)
    order = [t for g in ent.groups for t in g["topics"]]
    order += [t for t in ent.topic_names if t not in order]
    groups = [(t, ent.topic_names[t], [kv for kv in ranked if t in show_topics(ent, kv[0])]) for t in order]
    groups.append(("other", "Other", [kv for kv in ranked if not show_topics(ent, kv[0])]))
    return [g for g in groups if g[2]]


def tag_links(name: str, ent: ents.Entities) -> str:
    return " · ".join(f'<a href="/shows/?topic={esc(t)}#{esc(t)}">{esc(ent.topic_names[t])}</a>' for t in show_topics(ent, name))


SHOWS_JS = script("shows.js")


def shows_index(shows: dict, ent: ents.Entities) -> str:
    """Every show under each of its topics, with topic buttons that narrow the page (several topics add up)."""
    groups = tag_groups(shows, ent)
    have = {t for t, _, _ in groups}
    btns = ""
    for g in ent.groups + [{"name": "", "topics": ["other"]}]:
        ts = [t for t in g["topics"] if t in have]
        if ts:
            btns += (f'<li class="grp">{esc(g["name"])}</li>' if g["name"] else "") + "".join(
                f'<li><button type="button" data-t="{esc(t)}" aria-pressed="false">{esc(dict(ent.topic_names, other="Other")[t])}</button></li>' for t in ts)
    body = f'<h1>Shows</h1><ul class="topics" aria-label="Topics">{btns}</ul>'
    for t, label, rows in groups:
        chips = "".join(f'<li>'
                        f'<a class="chip" href="{esc(show_path(s))}">{esc(s)}</a>'
                        f'<span class="ct">{sum(len(e["claims"]) for e in eps)}</span></li>' for s, eps in rows)
        body += f'<section data-sec data-t="{esc(t)}"><h2 id="{esc(t)}">{esc(label)}</h2><ul class="tickers">{chips}</ul></section>'
    return page(f"Shows · {SITE}", body + SHOWS_JS, "shows", md="/shows.md", updated=newest_of(*(eps[0]["date"] for eps in shows.values())))


def show_page(name: str, eps: list[dict], ent: ents.Entities) -> str:
    links = tag_links(name, ent)
    sub = f'<p class="meta">{links}</p>' if links else ""
    body = "".join(episode_entry(e, i) for i, e in enumerate(eps))
    return page(f"{name} · {SITE}", f'<h1>{esc(name)}</h1>{sub}{body}', "shows", md=md_of(show_path(name)), updated=eps[0]["date"])


# ---------------------------------------------------------------- companies and Find

CREATOR_MAX = 200  # newest items listed on a creator's page


def x_views(published: Path) -> dict[str, list[dict]]:
    """X handle (lower case) -> its labelled posts that hold a view (a stance other than 0): id, handle, date and the tickers,
    newest first. Posts are the board's items (a thread is its first post), so a page and the Sentiment page list the same ones."""
    labels = stance.labelled(published)
    in_thread = {i for ids in stance.threads_recorded(published).values() for i in ids}
    out: dict[str, list[dict]] = {}
    seen = set()
    for _, rows in sorted(stance.post_rows(published).items(), reverse=True):
        for r in rows:
            handle, post_id = str(r["handle"]), str(r["id"])
            labs = [lab["ticker"] for lab in labels.get(r["key"], []) if lab.get("stance")]
            if r["key"] in seen or post_id in in_thread or not labs or not board.HANDLE.fullmatch(handle) or not post_id.isdigit():
                continue
            seen.add(r["key"])
            out.setdefault(handle.lower(), []).append({"id": post_id, "handle": handle, "date": str(r["date"])[:10], "tickers": labs})
    for rows in out.values():
        rows.sort(key=lambda p: (p["date"], p["id"]), reverse=True)
    return out


def creator_items(c: creators.Creator, ireg: dict, views: dict, show_owner: dict) -> tuple[list[dict], list[dict]]:
    """(videos, posts) of one creator: Social episodes of its sources' shows, and the posts of its handles that hold a view."""
    eps = [e for e in ireg.values() if isinstance(e.get("score"), int) and e["score"] >= MIN_SCORE
           and show_owner.get(norm_show(e.get("show"))) == c.id]
    posts = [p for h in c.x for p in views.get(h.lower(), [])]
    return eps, posts


def view_chips(syms: list[str], have: dict) -> str:
    """Chips for a post's tickers: the ticker page when it has one (`have`: normalized ticker -> the symbol its page is under),
    else plain text; a market target by its name."""
    out = []
    for t in dict.fromkeys(syms):
        name = board.MARKET_LINES[t][0] if t in board.MARKET_LINES else t
        out.append(f'<a class="chip" href="{esc(ticker_path(have[t]))}">{esc(t)}</a>' if t in have else f'<span class="chip">{esc(name)}</span>')
    return "".join(out)


def view_entry(p: dict, have: dict) -> str:
    """One X post with a view, as a row like a video's: a link to the post, the date and the tickers."""
    return (f'<li class="entry" data-d="{esc(p["date"])}"><div><h3><a href="https://x.com/{esc(p["handle"])}/status/{esc(p["id"])}" '
            f'rel="noopener noreferrer">@{esc(p["handle"])} on X</a></h3>'
            f'<div class="meta">{x_mark()}{esc(human_date(p["date"]))} · <span class="cos">{view_chips(p["tickers"], have)}</span></div></div></li>')


def creator_page(c: creators.Creator, eps: list[dict], posts: list[dict], have: dict) -> str:
    """A creator's videos and X posts with a view, newest first. No rating of the creator: the rows carry only what was said."""
    rows = sorted([(e["date"], e["id"], top_entry({**e, "_show_path": ""})) for e in eps]
                  + [(p["date"], p["id"], view_entry(p, have)) for p in posts], reverse=True)[:CREATOR_MAX]
    return page(f"{c.name} · {SITE}", f'<h1>{esc(c.name)}</h1><ol class="top">{"".join(r[2] for r in rows)}</ol>', "social",
                f"Videos and X posts from {c.name}.", md=md_of(creator_path(c.id)), updated=rows[0][0] if rows else "")


def creator_md(c: creators.Creator, eps: list[dict], posts: list[dict]) -> str:
    items = sorted([(e["date"], e["id"], f"- {mlink(e.get('title') or e['id'], e.get('youtube_url') or e.get('url'))} — {mt(e['show'])}, {e['date']}")
                    for e in eps]
                   + [(p["date"], p["id"], f"- {mlink('@' + p['handle'] + ' on X', 'https://x.com/%s/status/%s' % (p['handle'], p['id']))}"
                       f" — {p['date']}, {mt(', '.join(dict.fromkeys(p['tickers'])))}") for p in posts], reverse=True)[:CREATOR_MAX]
    return doc([f"# {mt(c.name)}", "", f"{plural(len(eps), 'video')} and {plural(len(posts), 'X post')} with a view, newest first. "
                f"[HTML]({absu(creator_path(c.id))}) · [{FEED_NAME}]({absu(md_of('/index.md'))})", "", NOTE, "", *(i[2] for i in items)])


def companies_chips(cos: dict, ent: ents.Entities) -> str:
    chips = "".join(
        f'<li><a class="chip" href="{esc(company_path(c["id"]))}">{esc(c["name"])}</a>'
        f'<span class="ct">{len(c["episodes"])}</span></li>'
        for c in sorted(cos.values(), key=lambda c: (-len(c["episodes"]), c["name"].lower())))
    return f'<ul class="tickers" style="margin-top:18px">{chips}</ul>'


def why_of(ed: dict) -> str:
    bits = (["named in the title"] if ed["title"] else []) + (["their people spoke"] if ed["guest"] else []) \
        + ([plural(ed["claims"], "claim")] if ed["claims"] else [])
    return ", ".join(bits)


def company_page(c: dict, ent: ents.Entities, pub: dict) -> str:
    marks = "".join(lens_mark(ent, lid) for lid in c["lenses"])
    tk = c.get("ticker")
    tlink = f' · <a href="{esc(ticker_path(tk))}">{esc(tk)} claims</a>' if tk and tk in pub else ""
    sub = f'<p class="meta">{marks}{esc(c["kind"].capitalize())}{tlink}</p>'
    ppl = " · ".join(f'<a href="{esc(person_path(p["slug"]))}">{esc(p["name"])}</a>' + (f' ({esc(p["role"])})' if p["role"] else "")
                     for p in c["people"].values())
    people = f'<p class="meta">People: {ppl}</p>' if ppl else ""
    eps = "".join(top_entry(e, why=why_of(ed)) for e, ed in c["episodes"])
    claims = "".join(claim_li(x, show_ep=True) for x in c["claims"])
    body = (f'<h1>{esc(c["name"])}</h1>{sub}{people}'
            f'<h2>Episodes</h2><ol class="top" style="margin-top:0">{eps}</ol>'
            + (f'<h2>Claims</h2><ul class="claims">{claims}</ul>' if claims else ""))
    return page(f"{c['name']} · {SITE}", body, "tags", md=md_of(company_path(c["id"])), updated=c["episodes"][0][0]["date"])


def tags_page(pub: dict, people: dict, cos: dict, ent: ents.Entities) -> str:
    """Every ticker, person and company with a page, as three sections under a row of jump links. Each list is the one its own page used to show."""
    secs = ((TICKERS_NAME, "tickers", tickers_chips(pub)), ("People", "people", people_chips(people)),
            ("Companies", "companies", companies_chips(cos, ent)))
    jump = " · ".join(f'<a href="#{k}">{esc(n)}</a>' for n, k, _ in secs)
    body = f'<h1>{TAGS_NAME}</h1><p class="meta">{jump}</p>' + "".join(f'<section id="{k}"><h2>{esc(n)}</h2>{h}</section>' for n, k, h in secs)
    dates = [claim_date(c) for v in pub.values() for c in v] + [claim_date(c) for p in people.values() for c in p["claims"]] \
        + [c["episodes"][0][0]["date"] for c in cos.values()]
    return page(f"{TAGS_NAME} · {SITE}", body, "tags", md=md_of(TAGS_PATH), updated=newest_of(*dates))


def redirect_page(to: str, label: str, md: str) -> str:
    """A stand-in for a page that moved: refreshes to `to`, names it in a link, and asks search engines to forget the old address."""
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(label)} · {SITE}</title><meta name="robots" content="noindex">'
            f'<meta http-equiv="refresh" content="0; url={esc(to)}"><link rel="canonical" href="{esc(absu(to.split("#")[0]))}">'
            f'<link rel="alternate" type="text/markdown" href="{esc(md)}"></head><body><p><a href="{esc(to)}">{esc(label)}</a></p></body></html>\n')


def picked_at(e: dict) -> dict:
    return {"picked_at": e["picked_at"]} if e.get("user_pick") else {}


def find_index(reg: dict, ent: ents.Entities, cos: dict) -> dict:
    """The browser filters one row per episode, newest first, with complete editorial search words and name tables."""
    eps, people = [], {}
    for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        if not e["page"]:
            continue
        for p in e["people"]:
            people[p["slug"]] = p["name"]
        eps.append({"i": e["page"], "t": e.get("title") or e["id"], "s": e.get("show") or "", "d": e["date"], "r": e.get("score"),
                    "user_pick": bool(e.get("user_pick")), **picked_at(e), "c": list(e["edges"]), "p": [p["slug"] for p in e["people"]], "o": e["topics"], "l": e["lenses"],
                    "x": " ".join(dict.fromkeys(" ".join(
                        [c.get("text") or "" for c in e["claims"]] + [e.get("context") or "", e.get("overview") or ""] +
                        [item.get(field) or "" for key in ("key_insights", "dense_summary", "references")
                         for item in e.get(key) or [] for field in ("title", "text", "why_it_matters", "inference", "source", "context")]
                    ).lower().split()))})
    used = {c for x in eps for c in x["c"]}
    return {"picks_label": PICKS_LABEL, "topics": {t: n for t, n in ent.topic_names.items()},
            "lenses": {k: {"name": v.get("name") or k, "mark": v.get("mark") or k, "about": v.get("about") or ""} for k, v in ent.lenses.items()},
            "companies": {k: cos[k]["name"] for k in sorted(used) if k in cos}, "people": people, "eps": eps}


FIND_JS = script("find.js")

NOTICE_PATH = "/notice/"
NOTICE = [  # the site's legal notice, one paragraph each; linked from every footer
    "Sigma summarizes public material and publishes opinions and articles. It does not provide personalized advice.",
    "Summaries and calculations can be wrong. Check the linked source before relying on them.",
    "Sources retain rights to their work. Sigma links to source material and displays only the excerpts needed to identify a claim.",
    "This site may use privacy-preserving page-view analytics when enabled by its operator.",
]


def notice() -> list[str]:
    return ([f"Sigma is operated by {OPERATOR.rstrip('.')}."] if OPERATOR else []) + NOTICE


def notice_page() -> str:
    body = "<h1>Notice</h1>" + "".join(f"<p>{esc(t)}</p>" for t in notice())
    return page(f"Notice · {SITE}", body, "", "Opinions, not investment advice.", md=md_of(NOTICE_PATH))


def notice_md() -> str:
    return doc(["# Notice", "", *(x for t in notice() for x in (t, ""))])


def find_page(ent: ents.Entities, updated: str = "") -> str:
    def select(id: str, label: str, options: str) -> str:
        return f'<div class="find-field"><label for="{id}">{label}</label><select id="{id}">{options}</select></div>'

    def single(id: str, label: str, empty: str) -> str:
        return select(id, label, f'<option value="">{empty}</option>')

    picks = select("f-picks", "Picks", f'<option value="">All episodes</option><option value="1">{esc(PICKS_LABEL)}</option>')
    filters = (single("f-topic", "Topic", "Any topic") + single("f-company", "Company", "Any company")
               + single("f-person", "Person", "Any person") + single("f-show", "Show", "Any show")
               + select("f-days", "Time window", '<option value="0">All time</option><option value="7">Past week</option>'
                        '<option value="30">Past month</option><option value="90">Past 3 months</option>')
               + select("f-min", "Rating", f'<option value="0">Any rating</option><option value="{MIN_SCORE}">Rated {MIN_SCORE}+</option>'
                        '<option value="8">Rated 8+</option>'))
    body = ('<section class="episode-finder"><h1>Find episodes</h1><div class="facets">'
            '<input id="f-q" type="search" placeholder="Titles, guests or summaries" '
            'aria-label="Search titles, guests and summaries" autocomplete="off"></div>'
            f'<div class="finder-layout"><div class="finder-filters">{picks}'
            f'<details id="f-filters" open><summary>Filters</summary><div class="finder-fields">{filters}</div></details></div>'
            f'<div class="finder-results"><p class="meta" id="f-count" aria-live="polite"></p>{FEED_COLUMNS}<ol class="top" id="f-out"></ol>'
            '<p id="f-empty" hidden>Try a shorter search or remove a filter.</p>'
            '<button type="button" class="more-btn" id="f-more" hidden>Show more</button></div></div></section>'
            '<noscript><p>Search needs JavaScript. Browse <a href="/shows/">shows</a>, <a href="/tags/#companies">companies</a> or '
            '<a href="/tags/#people">people</a> instead. Reading with a tool? Start at <a href="/llms.txt">llms.txt</a>'
            + "".join(f' or <a href="{esc(md_of(subject_path(g)))}">{esc(g["name"])}</a>' for g in SUBJECTS) + '.</p></noscript>' + FIND_JS)
    return page(f"Find · {SITE}", body, "find", "Search every episode by topic, company, person, show and lens.", md="/find.md", updated=updated)


def find_md(ent: ents.Entities) -> str:
    lenses = "; ".join(f"{mt(l.get('name') or k)} ({mt(l.get('about'))})" for k, l in ent.lenses.items())
    return doc(["# Find", "", "A page that filters every episode in the browser by text, topic, company, person, show, time window, "
                "rating and lens. It needs JavaScript; agents should read the data it filters instead.", "",
                f"- To go from a question to the exact words, follow [llms.txt]({absu('/llms.txt')}).",
                f"- [find-index.json]({absu('/find-index.json')}): one row per episode with a page, newest first. Keys: `i` page path, `t` title, "
                "`s` show, `d` date, `r` rating out of 10 (null when the episode is not rated), `user_pick` explicit user selection, `picked_at` when a user pick was picked (absent otherwise; the picks filter sorts by it), `c` company ids, `p` person slugs, `o` topic ids, `l` lens ids, `x` unique search words from complete claims, insights and chronological summaries. The tables `topics`, `lenses`, `companies` and `people` map ids to names.",
                f"- [companies.json]({absu('/companies.json')}), [people.json]({absu('/people.json')}), [shows.json]({absu('/shows.json')}): the same ids with page links.",
                f"- Lenses: {lenses or 'none'}."])


def speakers_html(e: dict, people: dict | None) -> str:
    rows = []
    for s in e.get("speakers") or []:
        if isinstance(s, dict) and s.get("name"):
            slug = person_slug(s["name"])
            name = f'<a href="{esc(person_path(slug))}">{esc(s["name"])}</a>' if slug in (people or {}) else esc(s["name"])
            rows.append(name + (f' ({speaker_label(s)})' if speaker_label(s) else ""))
    return f'<p class="meta">Speakers: {"; ".join(rows)}</p>' if rows else ""


COPY_EPISODE = script("copy-episode.js")


def episode_copy_control(e: dict) -> str:
    attrs = {"id": e["id"], "title": e.get("title") or e["id"], "show": e.get("show"), "date": e.get("published"),
             "source": safe_url(e.get("url")), "youtube": safe_url(e.get("youtube_url")), "page": absu(e["page"]),
             "transcript": safe_url(e.get("hosted_transcript_url") or e.get("transcript_url"))}
    data = " ".join(f'data-{name}="{esc(value)}"' for name, value in attrs.items() if value)
    return (f'<button class="copy-llm" id="copy-llm" type="button" {data} hidden>Copy for LLM</button>'
            f'<span class="copy-status" id="copy-status" role="status" aria-live="polite"></span>{COPY_EPISODE}')


def episode_source_link(e: dict) -> str:
    """Give the episode page one visible link to the best available recording."""
    for field, _, label, _ in LISTEN:
        if field == "spotify_url" and e.get("spotify_kind") == "show":
            continue
        if link := ext_link(e.get(field), label):
            return link
    source = safe_url(e.get("url"))
    label = "Watch on X" if e.get("id", "").startswith("xvideo:") else "Open original episode"
    return ext_link(source, label)


def episode_page(e: dict, ent: ents.Entities | None = None, cos: dict | None = None, people: dict | None = None) -> str:
    title = e.get("title") or e["id"]
    t = ext_link(e.get("url"), title) or esc(title)
    meta = (rating_bar(e, influencer_hint(e["score"]) if e.get("influencer") else "") + e.get("_marks", "") + " · ".join(
        x for x in [show_name(e), esc(human_date(clock.publication_day(e["published"]))) if e.get("published") else ""] if x) + listen_icons(e))
    kind = '<p class="meta">Rated as social commentary</p>' if e.get("influencer") else ""
    subject = e.get("_subject")
    summary = e.get("overview") if subject else e.get("reason")
    take = f'<p class="take" data-episode-take>{esc(summary)}</p>' if summary and summary != title else ""
    back = f'<p class="subject-back"><a href="{esc(subject_path(subject))}">{esc(subject["name"])}</a></p>' if subject else ""
    chips = [f'<a class="chip" href="{esc(company_path(cid))}">{esc(cos[cid]["name"])}</a>' for cid in e.get("edges", {}) if cos and cid in cos]
    pages = {tp: subject_path(g) for g in SUBJECTS for tp in g["topics"]}
    chips += [f'<a class="chip" href="{esc(pages.get(tp) or "/find/?topic=" + quote(tp, safe=""))}">{esc(ent.topic_names[tp])}</a>' for tp in e.get("topics", []) if ent]
    about = f'<div class="meta">{" ".join(chips)}</div>' if chips else ""
    context = f'<p data-episode-context>{esc(e["context"])}</p>' if e.get("context") else ""
    source = episode_source_link(e)
    content = (key_insights_html(e, anchor=True) + dense_summary_html(e)) if e.get("key_insights") else f'<ul class="claims{" influencer" if e.get("influencer") else ""}" style="margin-top:1.6em">{"".join(claim_li(c) for c in e["claims"])}</ul>'
    header = (f'<div class="episode-lead"><div>{back}<div class="meta">{meta} {pick_badge(e)}</div><h1>{t}</h1>'
              f'{kind}{speakers_html(e, people)}{take}{about}'
              f'<div class="episode-actions">{source}{episode_copy_control(e)}</div></div>'
              f'{episode_image(e, large=True)}</div>')
    references = references_html(e)
    jumps = []
    if e.get("key_insights"):
        jumps.append('<a href="#key-insights">Key insights</a>')
    if e.get("key_insights") and e.get("dense_summary"):
        jumps.append('<a href="#dense-summary">Episode timeline</a>')
    if references:
        jumps.append('<a href="#episode-references">References</a>')
    toc = f'<nav class="episode-jumps" aria-label="On this episode page"><span>On this page</span>{"".join(jumps)}</nav>' if jumps else ""
    more = (f'<p class="subject-more"><a href="{esc(subject_path(subject))}">More on {esc(subject["name"].lower())}</a></p>' if subject else "")
    reading = f'<div class="episode-reading">{toc}<div class="episode-prose">{context}{content}{references}{more}</div></div>'
    return page(f"{title} · {SITE}", f'<article class="episode-detail">{header}{reading}</article>',
                subject["id"] if subject else "podcasts", md=md_of(e["page"]), updated=e["date"])


# ---------------------------------------------------------------- a subject outside investing (entities.json: "rated": false)


def credit(e: dict, source: dict) -> tuple[str, str]:
    """(label, link) for the moment a tip opens at; no link when no video carries the episode."""
    start = source.get("start", source["spans"][0][0])
    at, url = fmt_ts(moment_of(e, start)), editor_timestamp_url(e, start)
    return (f"Watch from {at}" if url else in_audio(at)), url


def spoken_names(step: dict, tips: dict) -> str:
    return ", ".join(dict.fromkeys(tips[i]["sources"][0]["speaker"] for i in step["tips"]))


def tip_parts(tip: dict) -> list[tuple[str, str | list[str]]]:
    parts = [("Do this", tip["do"]), ("Say", tip.get("say")), *(("If that fails", x) for x in guide.fallbacks(tip)),
             (f'{tip["sources"][0]["speaker"]}’s example', tip.get("example")),
             ("Our example", tip.get("our_example")), *((n["label"], n["text"]) for n in tip.get("notes", []))]
    return [(label, body) for label, body in parts if body]


COPY_PAGE = script("copy-page.js")


def part_path(e: dict, part: passages.Part, ext: str = "html") -> str:
    return f"{e['page'].removesuffix('.html')}/{part.key}.{ext}"


def cited_parts(e: dict, spans: list[list[int]]) -> list[tuple[passages.Part, int, int]]:
    """The parts that hold a tip's cited seconds, each with the first and last second cited in it."""
    held: dict[str, tuple[passages.Part, int, int]] = {}
    for start, end in sorted(spans):
        for part in e.get("_parts") or []:
            if part.start <= end and (start < part.end or part is e["_parts"][-1]):
                a, b = max(start, part.start), min(end, part.end)
                old = held.get(part.key)
                held[part.key] = (part, min(a, old[1]) if old else a, max(b, old[2]) if old else b)
    return list(held.values())


def line_at(part: passages.Part, second: int) -> int:
    return max((t.at for t in part.turns if t.at <= second), default=part.start)


def tip_html(tip: dict, reg: dict, guests: dict) -> str:
    def part(label: str, body: str | list[str]) -> str:
        if isinstance(body, str):
            return f"<h5>{esc(label)}</h5><p>{esc(body)}</p>"
        kind = ("ul", ' class="say"') if label == "Say" else ("ol", "")
        return f'<h5>{esc(label)}</h5><{kind[0]}{kind[1]}>{"".join(f"<li>{esc(x)}</li>" for x in body)}</{kind[0]}>'

    def by(source: dict) -> str:
        e = reg[source["episode_id"]]
        label, url = credit(e, source)
        moment = (f'<a class="moment" href="{esc(url)}" rel="noopener noreferrer" aria-label="{esc(label)}: {esc(source["speaker"])}">{esc(label)}</a>'
                  if url else f"<span>{esc(label)}</span>")
        moment += "".join(f' <a href="{esc(part_path(e, part).removesuffix(".html"))}#t{line_at(part, a)}">Exact words, {fmt_ts(a)}–{fmt_ts(b)}</a>'
                          for part, a, b in cited_parts(e, source["spans"]))
        return (f'<li><span><b>{esc(source["speaker"])}</b>, {esc(guests[source["speaker"]])}</span> '
                f'<span><a href="{esc(e["page"])}">{esc(e["show"])}</a>, {esc(human_date(clock.publication_day(e["published"])))}</span> {moment}</li>')

    return (f'<article class="tip"><h4>{esc(tip["title"])}</h4>{"".join(part(*p) for p in tip_parts(tip))}'
            f'<h5>Who said it</h5><ul class="tip-by">{"".join(map(by, tip["sources"]))}</ul></article>')


def passage_page(e: dict, n: int) -> str:
    """One stretch of a recording in its own words, for the reader a tip sends here."""
    parts, names, voice_map, subject = e["_parts"], e["_voices"], e.get("_voice_map"), e.get("_subject")
    part = parts[n]
    said: list[list] = []
    any_named = False
    for t in part.turns:
        if voice_map:
            resolved, _ = voice_mod.resolve(t.speaker, t.at, voice_map)
            raw = t.speaker
            if resolved and resolved != raw:
                any_named = True
            key = (resolved or raw, raw)
        else:
            resolved = names[t.speaker][0] if t.speaker in names else None
            raw = t.speaker
            if resolved:
                any_named = True
            key = (resolved or raw, raw)
        if not said or said[-1][0] != key or len(said[-1][1]) >= 6:
            said.append([key, [], t.at])
        said[-1][1].append(f'<span id="t{t.at}">{esc(t.said)}</span>')
    before, words = None, []
    for key, lines, at in said:
        shown, raw = key
        if shown and key != before:
            if raw and shown != raw:
                heading = f'<h2 data-raw-speaker="{esc(raw)}">{esc(shown)} <small>({esc(raw)})</small></h2>'
            else:
                heading = f"<h2>{esc(shown)}</h2>"
        else:
            heading = ""
        words.append(heading + f"<p><small>{fmt_ts(at)}</small> {' '.join(lines)}</p>")
        before = key
    link = lambda p, label: f'<a href="{esc(part_path(e, p).removesuffix(".html"))}">{label}: {esc(p.name)}</a>'
    near = ([link(parts[n - 1], "Before")] if n else []) + ([link(parts[n + 1], "After")] if n + 1 < len(parts) else [])
    back = f'<p class="subject-back"><a href="{esc(subject_path(subject))}">{esc(subject["name"])}</a></p>' if subject else ""
    note = passages.clock_note(e.get("_heard_in"), e.get("_clock")) + " A machine wrote down the words, so some can be wrong."
    if any_named:
        note += (" Speaker names are verified against transcript evidence; raw speaker labels are shown in parentheses."
                 if voice_map else " Names are matched from the checked write-up.")
    body = (f'<article class="subject passage">{back}<h1>{esc(part.name)}</h1>'
            f'<p class="subject-updated">{part.span} in <a href="{esc(e["page"])}">{esc(e.get("title") or e["id"])}</a>, '
            f'{esc(e["show"])}, {esc(human_date(clock.publication_day(e["published"])))}</p>{"".join(words)}'
            f'<nav aria-label="Nearby">{"".join(near)}</nav><p class="subject-note">{esc(note)}</p></article>')
    return page(f"{part.name} · {SITE}", body, subject["id"] if subject else "podcasts", md=md_of(part_path(e, part)), updated=e["date"])


TIER_LABELS = {"core": "Core", "second_shelf": "Second shelf", "in_sigma": "In Sigma"}


def authors_text(value) -> str:
    return ", ".join(guide.as_lines(value))


def episode_link_html(episode_id: str, reg: dict) -> str:
    e = reg.get(episode_id) or {}
    return f'<a href="{esc(e["page"])}">{esc(e.get("title") or episode_id)}</a>' if e.get("page") else esc(episode_id)


def side_cite_html(side: dict, reg: dict) -> str:
    bits = []
    episode_id, at = guide.side_episode(side), guide.side_timestamp(side)
    stamp = fmt_ts(at) if isinstance(at, int) and not isinstance(at, bool) else ""
    if episode_id:
        bits.append(episode_link_html(episode_id, reg) + (f' <span class="ts">{esc(stamp)}</span>' if stamp else ""))
    if url := safe_url(side.get("source_url")):
        bits.append(ext_link(url, side.get("source_label") or "Source"))
    return f'<span class="side-cite">{" · ".join(bits)}</span>' if bits else ""


def disagreements_html(advice: dict, reg: dict) -> str:
    items = []
    for d in guide.disagreements(advice):
        sides = "".join(f'<li><b>{esc(s.get("school", ""))}</b>'
                        + (f' <span class="side-authors">({esc(authors_text(s.get("authors")))})</span>' if authors_text(s.get("authors")) else "")
                        + f': {esc(s.get("position", ""))} {side_cite_html(s, reg)}</li>' for s in d.get("sides") or [])
        items.append(f'<article class="disagreement"><h3>{esc(d.get("topic", ""))}</h3>'
                     + (f'<p>{esc(d["summary"])}</p>' if d.get("summary") else "") + f"<ul>{sides}</ul></article>")
    return ('<section class="disagreements" id="disagreements" aria-labelledby="disagreements-h">'
            f'<h2 id="disagreements-h">Where schools disagree</h2>{"".join(items)}</section>' if items else "")


def book_shelf_html(advice: dict, reg: dict) -> str:
    refs = guide.references(advice)
    if not refs:
        return ""
    groups = []
    for school, rows in guide.grouped_references(refs):
        items = []
        for r in rows:
            meta = " · ".join(x for x in [f'Ages {r["age_range"]}' if r.get("age_range") else "", TIER_LABELS.get(r.get("tier") or "", "")] if x)
            episodes = ""
            if r.get("episode_ids"):
                episodes = ('<span class="reference-episodes">Sigma episodes: '
                            + ", ".join(episode_link_html(eid, reg) for eid in r["episode_ids"]) + "</span>")
            items.append(f'<li>{ext_link(r.get("url"), r.get("title") or "")}'
                         + (f' <span class="reference-by">by {esc(authors_text(r.get("authors")))}</span>' if authors_text(r.get("authors")) else "")
                         + (f'<span class="reference-use">{esc("; ".join(guide.as_lines(r.get("use_for"))))}</span>' if guide.as_lines(r.get("use_for")) else "")
                         + (f'<span class="reference-meta">{esc(meta)}</span>' if meta else "") + episodes + "</li>")
        groups.append(f"<h3>{esc(school)}</h3><ul class=\"reference-list\">{''.join(items)}</ul>")
    return ('<section class="references" id="references" aria-labelledby="references-h">'
            f'<h2 id="references-h">References &amp; Books</h2>{"".join(groups)}</section>')


def subject_page(group: dict, eps: list[dict], advice: dict | None, reg: dict) -> str:
    tips = {t["id"]: t for t in advice["tips"]} if advice else {}
    asked = advice["problems"] if advice else []
    agent = guide.agent_guide(advice) if advice else {"how_to_use": [], "when_to_call_doctor": []}

    def step(s: dict) -> str:
        more = f'<span class="step-more">{esc(s["more"])}</span>' if s.get("more") else ""
        say = "".join(f'<span class="say">“{esc(x[0].upper() + x[1:])}”</span>' for x in s.get("say", []))
        ours = f'<span class="say"><b>Our example:</b> {esc(s["ours"])}</span>' if s.get("ours") else ""
        fails = "".join(f'<span class="step-ifnot">If that fails: {esc(x)}</span>' for x in guide.fallbacks(s))
        full = "".join(tip_html(tips[i], reg, advice["guests"]) for i in s["tips"])
        return (f'<li><details><summary><span class="step-do">{esc(s["do"])}</span>{more}{say}{ours}{fails}'
                f'<span class="step-by">{esc(spoken_names(s, tips))}</span></summary>{full}</details></li>')

    intro = ""
    if agent["how_to_use"] or agent["when_to_call_doctor"]:
        how = "".join(f"<p>{esc(x)}</p>" for x in agent["how_to_use"])
        safety = (f'<h3>When to call a doctor</h3><ul class="agent-safety">'
                  + "".join(f"<li>{esc(x)}</li>" for x in agent["when_to_call_doctor"]) + "</ul>") if agent["when_to_call_doctor"] else ""
        intro = f'<section class="agent-guide" aria-labelledby="agent-guide-h"><h2 id="agent-guide-h">How to use this guide</h2>{how}{safety}</section>'
    picker = "".join(f'<li><a href="#{esc(p["id"])}">{esc(p["name"])}</a></li>' for p in asked)
    sections = "".join(f'<section class="problem" id="{esc(p["id"])}" aria-labelledby="{esc(p["id"])}-h"><h2 id="{esc(p["id"])}-h">{esc(p["name"])}</h2><div>'
                       + "".join(f'<h3>{esc(g["when"])}</h3><ol class="steps">{"".join(map(step, g["steps"]))}</ol>' for g in p["groups"])
                       + f'</div><p class="problem-more"><a href="{esc(problem_path(group, p))}">Read more: {esc(p["name"])} — full tips</a></p></section>' for p in asked)
    listed = "".join(f'<li><a href="{esc(e["page"])}">{esc(e.get("title") or e["id"])}</a>'
                     f'<span>{esc(e["show"])}, {esc(human_date(clock.publication_day(e["published"])))}</span></li>' for e in eps)
    changed = guide.updated(advice) if advice else eps[0]["date"]
    note = f'<p class="subject-note">{esc(group["note"])}</p>' if group["note"] else ""
    body = (f'<div class="subject"><h1 id="problems">{esc(group["name"])}</h1>'
            f'<p class="subject-updated">Updated {esc(human_date(changed))} · {plural(len(eps), "episode")}</p>'
            + (f'<div class="copy-page"><a href="{esc(md_of(subject_path(group)))}">Copy as Markdown</a><span role="status"></span></div>'
               f'<nav class="problem-picker" aria-label="Problems"><ul>{picker}</ul></nav>' if picker else "")
            + intro + sections + (f'<p class="to-problems"><a href="#problems">All problems</a></p>' if picker else "")
            + (disagreements_html(advice, reg) if advice else "")
            + f'<section class="subject-episodes" id="episodes" aria-labelledby="episodes-h"><h2 id="episodes-h">{"Episode" if len(eps) == 1 else "Episodes"}</h2>'
              f'<ul>{listed}</ul>{note}</section>' + (book_shelf_html(advice, reg) if advice else "") + '</div>' + (COPY_PAGE if picker else ""))
    return page(f'{group["name"]} · {SITE}', body, group["id"], group["about"], md=md_of(subject_path(group)), updated=changed,
                data_json=subject_json_path(group) if advice else "")


# ---------------------------------------------------------------- Markdown


def moment_md(at: str, link: str) -> str:
    return mlink(at, link) if opens_at_a_time(link) else in_audio(at) + (f" ({mlink(untimed_label(link).lower(), link)})" if link else "")


def claim_md(c: dict) -> str:
    tail = []
    if c.get("speaker"):
        tail.append("**" + mt(c["speaker"]).replace("*", "") + "**")
    ts = fmt_ts(c.get("timestamp"))
    if ts:
        tail.append(moment_md(ts, safe_url(c.get("link"))))
    tk = []
    for t in c.get("tickers") or []:
        if isinstance(t, str) and t:
            tk.append(f"{ml(t[8:])} (private)" if is_private(t) else mlink(t, absu(ticker_path(t, "md"))))
    if tk:
        tail.append(" ".join(tk))
    return f"- {mt(c.get('text'))} — " + ", ".join(tail) if tail else f"- {mt(c.get('text'))}"


def episode_head_md(e: dict, level: int, self_page: bool = False) -> list[str]:
    title = mt(e.get("title") or e.get("id"))
    if e.get("page") and not self_page:
        heading = "#" * level + " " + mlink(title, absu(md_of(e["page"])))
    else:
        heading = "#" * level + " " + title
    meta = " · ".join(x for x in [mt(e.get("show")), human_date(clock.publication_day(e["published"])) if e.get("published") else ""] if x)
    spotify = "Spotify (show)" if e.get("spotify_kind") == "show" else "Spotify"
    platforms = [(n, safe_url(u)) for n, u in [("YouTube", e.get("youtube_url")), ("Apple Podcasts", e.get("apple_url")), (spotify, e.get("spotify_url"))]]
    taken = {u for _, u in platforms if u}  # the episode and transcript links are dropped when they repeat one of these
    page_url, transcript = safe_url(e.get("url")), safe_url(e.get("transcript_url"))
    links = [mlink("Episode", page_url)] if page_url and page_url not in taken else []
    links += [mlink(n, u) for n, u in platforms if u]
    if hosted := safe_url(e.get("hosted_transcript_url")):
        links.append(mlink("Sigma transcript", hosted))
    if transcript and transcript not in taken and transcript != page_url:
        links.append(mlink("Publisher transcript", transcript))
    out = [heading, ""]
    line = " · ".join(x for x in [meta] + links if x)
    if line:
        out += [line, ""]
    return out


def episode_block_md(e: dict, reg: dict, level: int, claims: list[dict] | None = None, take: str = "") -> list[str]:
    info = reg.get(e.get("id")) or {"id": e.get("id"), "title": e.get("title"), "show": e.get("show"), "published": e.get("published"),
                                    "url": e.get("url"), "transcript_url": e.get("transcript_url"), "page": "",
                                    **{k: e.get(k) for k in LINK_FIELDS}}
    out = episode_head_md(info, level)
    if take:
        out += [f"_{mt(take)}_", ""]
    out += [claim_md(c) for c in (e["claims"] if claims is None else claims)]
    return out + [""]


PAGE_CHARS = 40000


def long_page_index(claims: list[dict], reg: dict, body: list[str]) -> list[str]:
    """What a page over PAGE_CHARS holds, first: many fetch tools return only that much of a page."""
    if sum(len(line) + 1 for line in body) <= PAGE_CHARS:
        return []
    counts = Counter(c.get("episode_id") for c in claims)
    rows = [f'- {e["date"]} {mt(e["show"])}: {mlink(e["title"] or eid, absu(md_of(e["page"])))}, {plural(n, "claim")}'
            for eid, n in counts.items() if (e := reg.get(eid)) and e["page"]]
    return ["## Episodes on this page", "", "This page is long, and some tools return only its beginning. Each episode below has its own page, "
            "with these claims and the exact words behind them.", "", *sorted(rows, reverse=True), ""]


def grouped_md(claims: list[dict], reg: dict, level: int) -> list[str]:
    """Claims grouped under their episode, newest episode first."""
    groups: dict[str, list[dict]] = {}
    for c in newest_first(claims):
        groups.setdefault(c.get("episode_id") or "", []).append(c)
    out: list[str] = []
    for eid, cl in groups.items():
        info = reg.get(eid) or {"id": eid, "title": cl[0].get("title"), "show": cl[0].get("show"), "published": cl[0].get("published"),
                                "url": cl[0].get("url"), "page": "",
                                **{k: cl[0].get(k) for k in LINK_FIELDS}}
        out += episode_head_md(info, level)
        out += [claim_md(c) for c in sorted(cl, key=claim_ts)] + [""]
    return out


NOTE = ("Claims are what a speaker said on a podcast, paraphrased and checked against the episode; they are not verified "
        "facts and not investment advice. Cite speaker, show, date and the timestamp link.")


def themes_json_md(r: dict) -> str:
    return f" · [Themes as JSON]({absu('/runs/' + quote(r['name']) + '/themes.json')})" if r.get("themes") else ""


def themes_md(r: dict, reg: dict, level: int) -> list[str]:
    """The week's themes as Markdown: the headline, then each theme with its summary and the claims that show it."""
    th = r.get("themes")
    if not th:
        return []
    out = ["#" * level + " Themes", ""]
    if th.get("headline"):
        out += [mt(th["headline"]), ""]
    for t in th["themes"]:
        out += ["#" * (level + 1) + " " + mt(t["title"]), ""]
        tickers = [x for x in t.get("tickers") or [] if isinstance(x, str) and x]
        tk = [f"{ml(x[8:])} (private)" if is_private(x) else mlink(x, absu(ticker_path(x, "md"))) for x in tickers]
        bits = [STANCES.get(t.get("stance"), ""), came_up_text(t), "Tickers: " + ", ".join(tk) if tk else ""]
        out += [" · ".join(b for b in bits if b), ""]
        if t.get("summary"):
            out += [mt(t["summary"]), ""]
        for ev in evidence_of(t):
            ep_page = (reg.get(ev.get("episode_id")) or {}).get("page")
            ts = fmt_ts(ev.get("timestamp"))
            who = "**" + mt(ev["speaker"]).replace("*", "") + "**" if ev.get("speaker") else ""
            title_md = mlink(ev["episode_title"], absu(md_of(ep_page)) if ep_page else "") if ev.get("episode_title") else ""
            where = ", ".join(x for x in [who, mt(ev.get("show")) if ev.get("show") else "",
                                          moment_md(ts, safe_url(ev.get("link"))) if ts else "", title_md] if x)
            out.append(f"- {mt(ev.get('claim'))} — {where}" if where else f"- {mt(ev.get('claim'))}")
        out.append("")
    return out


def themes_index_md(runs: list[dict], reg: dict) -> str:
    out = ["# Themes", ""]
    for r in runs:
        if r.get("themes"):
            out += [f"## {mlink(issue_title(r), absu(run_md_path(r['name'])))}", ""] + themes_md(r, reg, 3)
    return doc(out)


def run_md(r: dict, reg: dict) -> str:
    title = issue_title(r)
    eps = shown(r)
    out = [f"# {title}", ""]
    jl = absu("/runs/" + quote(r["name"]) + "/claims.jsonl")
    out += [f"{ {'weekly': 'Weekly', 'scan': 'Scan'}.get(r['kind'], 'Daily')} issue: {plural(len(eps), 'episode')}, {plural(len(r['claims']), 'claim')}. "
            f"[This issue as JSONL]({jl}){themes_json_md(r)} · [Site index]({absu('/llms.txt')})", "", subject_note(r), ""]
    out += themes_md(r, reg, 2)
    for e in eps:
        take = e["reason"] if e.get("reason") and e["reason"] != e.get("title") else ""
        out += episode_block_md(e, reg, 2, take=take)
    return doc(out)


def ticker_md(sym: str, claims: list[dict], reg: dict, social: list[dict] = ()) -> str:
    claims = sorted(claims, key=lambda c: (claim_date(c), c.get("score") or 0), reverse=True)

    def count(cl):
        return f"{plural(len(cl), 'claim')} across {plural(len({c.get('episode_id') for c in cl}), 'episode')}, latest {max(claim_date(c) for c in cl)}"

    bits = ([count(claims)] if claims else []) + ([f"Social (influencer episodes): {count(list(social))}"] if social else [])
    out = [f"# {sym}", "", ". ".join(bits) + f". [HTML]({absu(ticker_path(sym))}) · [All tickers]({absu(md_of(TAGS_PATH))})", "", NOTE, ""]
    body = grouped_md(claims, reg, 2) + (["## Social", ""] + grouped_md(list(social), reg, 3) if social else [])
    return doc(out + long_page_index([*claims, *social], reg, body) + body)


def person_md(p: dict, reg: dict, prof: dict | None = None) -> str:
    roles = roles_of(p)
    n_ep = len({c.get("episode_id") for c in p["claims"]})
    latest = max(claim_date(c) for c in p["claims"])
    out = [f"# {p['name']}", ""]
    if roles:
        out += [f"Role: {'; '.join(mt(r) for r in roles)}", ""]
    if prof:
        row = prof["row"]
        out += ([mt(" · ".join(profile_facts(row))), ""] if profile_facts(row) else []) + ([" · ".join(mlink(l, u) for l, u in profile_links(row)), ""] if profile_links(row) else [])
        out += ["Speaks in: " + "; ".join(mlink(mt(e.get("title") or e["id"]), absu(md_of(e["page"]))) for e in prof["episodes"]), ""]
    out += [f"{plural(len(p['claims']), 'claim')} across {plural(n_ep, 'episode')}, latest {latest}. [HTML]({absu(person_path(p['slug']))}) · "
            f"[All people]({absu('/people.md')})", "", NOTE, ""]
    body = grouped_md(p["claims"], reg, 2)
    return doc(out + long_page_index(p["claims"], reg, body) + body)


def subject_json_path(group: dict) -> str:
    return f"/{group['id']}.json"


def data_through(eps: list[dict]) -> str:
    return max(clock.publication_day(e["published"]) for e in eps)[:10]


def problem_path(group: dict, problem: dict) -> str:
    return f"{subject_path(group)}{problem['id']}.md"


def passages_path(group: dict) -> str:
    return f"{subject_path(group)}passages.md"


def short_steps_md(p: dict, tips: dict) -> list[str]:
    out = []
    for g in p["groups"]:
        out += [f'**{mt(g["when"])}**', ""]
        for n, s in enumerate(g["steps"], 1):
            say = [f"Say: “{x[0].upper() + x[1:]}”" for x in s.get("say", [])] + ([f'Our example: {s["ours"]}'] if s.get("ours") else [])
            fails = [f"If that fails: {x}" for x in guide.fallbacks(s)]
            out.append(mt(" ".join([f'{n}. **{s["do"]}**', s.get("more", ""), *say, *fails, f"({spoken_names(s, tips)})"])))
        out.append("")
    return out


def problem_md(group: dict, p: dict, advice: dict, reg: dict, level: int = 2) -> list[str]:
    tips, h = {t["id"]: t for t in advice["tips"]}, "#" * level
    out = [f'{h} {mt(p["name"])}', "", f'{absu(subject_path(group))}#{p["id"]}', "", f"{h}# In short", ""]
    out += short_steps_md(p, tips)
    out += [f"{h}# Full tips", ""]
    for i in dict.fromkeys(i for s in guide.steps(p) for i in s["tips"]):
        out += [f'{h}## {mt(tips[i]["title"])}', ""]
        for label, body in tip_parts(tips[i]):
            out += [f"**{mt(label)}**", "", *([mt(body)] if isinstance(body, str) else
                    [f"- {mt(x)}" if label == "Say" else f"{n}. {mt(x)}" for n, x in enumerate(body, 1)]), ""]
        for source in tips[i]["sources"]:
            e = reg[source["episode_id"]]
            label, link = credit(e, source)
            words = [mlink(f"Exact words, {fmt_ts(a)}–{fmt_ts(b)}", absu(part_path(e, part, "md"))) for part, a, b in cited_parts(e, source["spans"])]
            out.append(f'- {mt(source["speaker"])}, {mt(advice["guests"][source["speaker"]])}: {mlink(e.get("title") or e["id"], absu(md_of(e["page"])))}, '
                       f'{mt(e["show"])}, {human_date(clock.publication_day(e["published"]))} · ' + " · ".join([mlink(label, link) if link else label, *words]))
        out.append("")
    return out


def side_cite_md(side: dict, reg: dict) -> str:
    bits = []
    episode_id, at = guide.side_episode(side), guide.side_timestamp(side)
    stamp = fmt_ts(at) if isinstance(at, int) and not isinstance(at, bool) else ""
    if episode_id:
        e = reg.get(episode_id) or {}
        cited = mlink(e.get("title") or episode_id, absu(md_of(e["page"]))) if e.get("page") else mt(episode_id)
        bits.append(cited + (f" at {stamp}" if stamp else ""))
    if url := safe_url(side.get("source_url")):
        bits.append(mlink(side.get("source_label") or "Source", url))
    return " · ".join(bits)


def episode_links_md(episode_ids: list, reg: dict) -> str:
    links = []
    for episode_id in episode_ids:
        e = reg.get(episode_id) or {}
        links.append(mlink(e.get("title") or episode_id, absu(md_of(e["page"]))) if e.get("page") else mt(episode_id))
    return ", ".join(links)


def playbook_md(group: dict, advice: dict, reg: dict) -> list[str]:
    tips = {t["id"]: t for t in advice["tips"]}
    agent = guide.agent_guide(advice)
    how = agent["how_to_use"] or ["This is the short playbook: the steps to try first, in order. Each problem links to its full page, "
                                   "with every tip, the exact words and the episode timestamps. Where schools disagree and the books behind "
                                   "them follow below. When you pass advice on, cite the speaker, show and timestamp from the full page."]
    out = ["## How to use this guide", ""]
    out += [f"- {mt(x)}" for x in how] if len(how) > 1 else [mt(how[0])]
    out.append("")
    if agent["when_to_call_doctor"]:
        out += ["### When to call a doctor", "", *[f"- {mt(x)}" for x in agent["when_to_call_doctor"]], ""]
    out += ["## Playbook", "", "The short steps, problem by problem. Each heading links to that problem's full page.", ""]
    refs = guide.references(advice)
    for p in advice["problems"]:
        out += [f'### {mt(p["name"])} — {mlink("full page", absu(problem_path(group, p)))}', ""]
        out += short_steps_md(p, tips)
        owned = [r for r in refs if p["id"] in (r.get("problem_ids") or [])]
        if owned:
            out += ["Books for this problem: " + "; ".join(mlink(r.get("title") or "", r.get("url") or "") for r in owned), ""]
    disagreements = guide.disagreements(advice)
    if disagreements:
        out += ["## Where schools disagree", ""]
        for d in disagreements:
            out += [f'### {mt(d.get("topic", ""))}', ""]
            if d.get("summary"):
                out += [mt(d["summary"]), ""]
            for s in d.get("sides") or []:
                cite = side_cite_md(s, reg)
                authors = authors_text(s.get("authors"))
                out.append(mt(f'- **{s.get("school", "")}**' + (f' ({authors})' if authors else "") + f': {s.get("position", "")}')
                           + (f' — {cite}' if cite else ""))
            out.append("")
    if refs:
        out += ["## References & Books", "", "Grouped by school. A title link goes to the book; an episode link goes to its Sigma page.", ""]
        for school, rows in guide.grouped_references(refs):
            out += [f"### {mt(school)}", ""]
            for r in rows:
                authors = authors_text(r.get("authors"))
                bits = ["; ".join(guide.as_lines(r.get("use_for")))] if guide.as_lines(r.get("use_for")) else []
                bits += [f'Ages {r["age_range"]}' if r.get("age_range") else "", TIER_LABELS.get(r.get("tier") or "", "")]
                line = f'- **{mlink(r.get("title") or "", r.get("url") or "")}**' + (f' by {mt(authors)}' if authors else "")
                if bits := [b for b in bits if b]:
                    line += f' — {mt(". ".join(bits))}.'
                if r.get("episode_ids"):
                    line += f' Sigma episodes: {episode_links_md(r["episode_ids"], reg)}.'
                out.append(line)
            out.append("")
    return out


def subject_json(group: dict, eps: list[dict], advice: dict, reg: dict) -> str:
    tips = {t["id"]: t for t in advice["tips"]}

    def episode_urls(ids: list) -> list[str]:
        return [absu(md_of(reg[i]["page"])) for i in ids if (reg.get(i) or {}).get("page")]

    def step(s: dict) -> dict:
        return {"do": s["do"], "more": s.get("more", ""), "say": s.get("say", []), "our_example": s.get("ours", ""),
                "if_not": guide.fallbacks(s), "speakers": spoken_names(s, tips)}

    def side(s: dict) -> dict:
        at = guide.side_timestamp(s)
        cited = episode_urls([guide.side_episode(s)])
        return {"school": s.get("school", ""), "authors": authors_text(s.get("authors")), "position": s.get("position", ""),
                "episode_md_url": cited[0] if cited else "", "timestamp": at if cited and isinstance(at, int) else None,
                "source_url": safe_url(s.get("source_url")), "source_label": s.get("source_label", "")}

    return dump({
        "subject": group["id"], "title": group["name"], "data_through": data_through(eps), "episode_count": len(eps),
        "urls": {"html": absu(subject_path(group)), "markdown": absu(md_of(subject_path(group))),
                 "json": absu(subject_json_path(group)), "llms_txt": absu("/llms.txt")},
        "agent_guide": guide.agent_guide(advice),
        "problems": [{"id": p["id"], "name": p["name"], "deep_md_url": absu(problem_path(group, p)),
                      "groups": [{"when": g["when"], "steps": [step(s) for s in g["steps"]]} for g in p["groups"]]}
                     for p in advice["problems"]],
        "disagreements": [{"topic": d.get("topic", ""), "summary": d.get("summary", ""), "sides": [side(s) for s in d.get("sides") or []]}
                          for d in guide.disagreements(advice)],
        "references": [{"title": r.get("title", ""), "authors": authors_text(r.get("authors")), "school": r.get("school", ""),
                        "url": safe_url(r.get("url")), "use_for": guide.as_lines(r.get("use_for")), "age_range": r.get("age_range", ""),
                        "tier": r.get("tier", ""), "problem_ids": r.get("problem_ids") or [],
                        "episode_md_urls": episode_urls(r.get("episode_ids") or [])} for r in guide.references(advice)],
        "episodes": [{"id": e["id"], "title": e.get("title") or e["id"], "show": e["show"],
                      "date": clock.publication_day(e["published"])[:10], "md_url": absu(md_of(e["page"]))} for e in eps]})


def subject_md(group: dict, eps: list[dict], advice: dict | None, reg: dict) -> str:
    url = absu(subject_path(group))
    out = [f'# {mt(group["name"])}', "", *([mt(group["about"]), ""] if group["about"] else []),
           *([f"For agents: structured JSON at {mlink(subject_json_path(group), absu(subject_json_path(group)))}. "
              f"Full site map: {mlink('/llms.txt', absu('/llms.txt'))}.", ""] if advice else []),
           "## Data window & citing", "",
           f"- Data through {data_through(eps)}, {plural(len(eps), 'published episode')}; quotes are machine-transcribed.",
           "- Cite as: `<Episode title>, <Speaker> (<MM:SS>), <episode url>`", "",
           f"- Page: {url}", f'- Updated: {human_date(guide.updated(advice) if advice else eps[0]["date"])}', *([f'- {mt(group["note"])}'] if group["note"] else []), ""]
    if advice:
        out += playbook_md(group, advice, reg)
    out += ["## Episodes", ""]
    if any(e.get("_parts") for e in eps):
        out += [f"To find something no tip covers, search {mlink('every passage of these episodes', absu(passages_path(group)))}. "
                "An episode’s page maps its recording and opens any part of it alone.", ""]
    out += [f'- {mlink(e.get("title") or e["id"], absu(md_of(e["page"])))}, {mt(e["show"])}, {human_date(clock.publication_day(e["published"]))}' for e in eps]
    return doc(out)


def passages_md(group: dict, eps: list[dict]) -> str:
    """Every stretch of a subject's episodes on one line each: where to look when no tip or outline answers the question."""
    out = [f'# {mt(group["name"])}: every passage', "", f'One line for each part of each recording: its time, topic and the words used most in it. '
           f'“Not summarized” marks a stretch no summary covers. Open a line for the exact words. Tips and problems: {absu(md_of(subject_path(group)))}', ""]
    for e in eps:
        if parts := e.get("_parts"):
            out += [f'## {mlink(e.get("title") or e["id"], absu(md_of(e["page"])))}', "",
                    f'{mt(e["show"])}, {human_date(clock.publication_day(e["published"]))}', ""]
            out += [f'- [{p.span}]({absu(part_path(e, p, "md"))}) {mt(p.name)}' + (f': {", ".join(p.words)}' if p.words else "") for p in parts] + [""]
    return doc(out)


def show_md(name: str, eps: list[dict], reg: dict, ent: ents.Entities) -> str:
    n = sum(len(e["claims"]) for e in eps)
    out = [f"# {mt(name)}", ""]
    if show_topics(ent, name):
        out += [f"Topics: {', '.join(ent.topic_names[t] for t in show_topics(ent, name))}", ""]
    out += [f"{plural(n, 'claim')} across {plural(len(eps), 'episode')}, latest {eps[0]['date']}. "
            f"[HTML]({absu(show_path(name))}) · [All shows]({absu('/shows.md')})", "", NOTE, ""]
    body = [line for e in eps for line in episode_block_md(e, reg, 2)]
    return doc(out + long_page_index([c for e in eps for c in e["claims"]], reg, body) + body)


def shows_md(shows: dict, ent: ents.Entities) -> str:
    out = ["# Shows", "", f"Shows with at least one claim, grouped by topic (a show can have several), most claims first. "
           f"[JSON]({absu('/shows.json')}).", ""]
    for _, label, rows in tag_groups(shows, ent):
        out += [f"## {label}", ""]
        out += [f"- {mlink(s, absu(show_path(s, 'md')))}: {plural(len(eps), 'episode')}, "
                f"{plural(sum(len(e['claims']) for e in eps), 'claim')}, latest {eps[0]['date']}" for s, eps in rows]
        out.append("")
    return doc(out)


def company_md(c: dict, reg: dict, ent: ents.Entities) -> str:
    out = [f"# {mt(c['name'])}", "", f"{c['kind'].capitalize()}" + (f", ticker {mt(c['ticker'])}" if c.get("ticker") else "")
           + (f". Lenses: {', '.join(ent.lenses[l]['name'] for l in c['lenses'] if l in ent.lenses)}" if c["lenses"] else "") + ".", ""]
    if c["people"]:
        out += ["People: " + "; ".join(mlink(p["name"], absu(person_path(p["slug"], "md"))) + (f" ({mt(p['role'])})" if p["role"] else "")
                                       for p in c["people"].values()), ""]
    out += [f"{plural(len(c['episodes']), 'episode')}, {plural(len(c['claims']), 'claim')}, latest {c['episodes'][0][0]['date']}. "
            f"[HTML]({absu(company_path(c['id']))}) · [All companies]({absu('/companies.md')})", "", NOTE, "", "## Episodes", ""]
    for e, ed in c["episodes"]:
        t = mt(e.get("title") or e["id"])
        out.append(f"- {mlink(t, absu(md_of(e['page'])))} — {mt(e['show'])}, {e['date']} ({why_of(ed)})")
    body = grouped_md(c["claims"], reg, 3) if c["claims"] else []
    return doc(out + (["", *long_page_index(c["claims"], reg, body), "## Claims", "", *body] if body else []))


def companies_lines(cos: dict, h: int = 1) -> list[str]:
    out = [f"{'#' * h} Companies", "", "Companies the episodes are about: named in two or more claims or in the title, or the employer of a "
           f"speaker, most episodes first. [JSON]({absu('/companies.json')}).", ""]
    for c in sorted(cos.values(), key=lambda c: (-len(c["episodes"]), c["name"].lower())):
        out.append(f"- {mlink(c['name'], absu(company_path(c['id'], 'md')))}: {plural(len(c['episodes']), 'episode')}, latest {c['episodes'][0][0]['date']}")
    return out


def companies_md(cos: dict) -> str:
    return doc(companies_lines(cos))


def part_video(e: dict, part: passages.Part) -> str:
    return moment_link(e["_clock"], f'https://www.youtube.com/watch?v={e["_clock"]["video"]}', part.start) if e.get("_clock") else ""


def part_md(e: dict, n: int) -> str:
    """One part of a transcript, with enough around it to be read, quoted and placed without opening anything else."""
    parts, names, voice_map = e["_parts"], e["_voices"], e.get("_voice_map")
    part = parts[n]
    link = lambda p: mlink(f"{p.span} {p.name}", absu(part_path(e, p, "md")))
    video = part_video(e, part)
    guests = [s["name"] for s in e.get("speakers") or [] if isinstance(s, dict) and s.get("name")]
    if voice_map:
        voice_line = f"- Voices: {mt(voice_mod.describe_voices(part.turns, voice_map, include_evidence=False))}."
    else:
        voice_line = f"- Voices: {mt(passages.voices(part.turns, names))}." + (
            " Names come from this episode's checked notes, not the recording, and a label can also take in a clip or an ad."
            if any(t.speaker in names for t in part.turns) else "")
    out = [f"# {mt(part.name)}", "", f'{part.span}, part {n + 1} of {len(parts)} of {mlink(e.get("title") or e["id"], absu(md_of(e["page"])))}, '
           f'{mt(e["show"])}, {human_date(clock.publication_day(e["published"])) if e.get("published") else e["date"]}', "",
           voice_line,
           *([f"- On the episode: {mt(', '.join(guests))}"] if guests else []),
           f"- {passages.clock_note(e.get('_heard_in'), e.get('_clock'))}" + (f" {mlink('Watch from here', video)}" if video else ""),
           "- A machine wrote down the words, so names and numbers can be wrong."]
    if n:
        out.append(f"- Before: {link(parts[n - 1])}")
    if n + 1 < len(parts):
        out.append(f"- After: {link(parts[n + 1])}")
    out += ["", "## Exact words", ""]

    def turn_line(t: passages.Turn) -> str:
        stamp = f"[{t.at // 3600}:{t.at // 60 % 60:02d}:{t.at % 60:02d}]"
        if voice_map and t.speaker:
            shown = voice_mod.format_speaker(t.speaker, t.at, voice_map, keep_raw=True)
            return mt(f"{stamp} {shown}: {t.said}") + "  "
        if not voice_map and t.speaker and t.speaker in names:
            return mt(f"{stamp} {names[t.speaker][0]} ({t.speaker}): {t.said}") + "  "
        return mt(f"{stamp} {t.text}") + "  "

    return doc(out + [turn_line(t) for t in part.turns])


def map_md(e: dict) -> list[str]:
    parts = e["_parts"]
    under: dict[str, list[str]] = {}
    if not e.get("key_insights"):
        for c in e["_own_claims"]:
            if isinstance(c.get("timestamp"), int):
                under.setdefault(passages.part_at(parts, c["timestamp"]).key, []).append(claim_md(c))
    whole = f' Everything at once: {mlink("whole transcript", e["hosted_transcript_url"])}, {sum(p.chars for p in parts):,} characters.'
    return ["## Map of the recording", "", passages.map_intro(parts) + " Open only the parts you need." + whole, "",
            passages.clock_note(e.get("_heard_in"), e.get("_clock")), "",
            *passages.map_lines(parts, e["_voices"], lambda p: " · ".join(
                [mlink("Exact words", absu(part_path(e, p, "md"))), *([mlink("Watch", part_video(e, p))] if part_video(e, p) else [])]), under)]


def episode_md(e: dict) -> str:
    out = episode_head_md(e, 1, self_page=True)
    named = [f"{mt(s['name'])}" + (f" ({mt(' · '.join(x for x in (s.get('role'), s.get('kind')) if x))})" if s.get("role") or s.get("kind") else "")
             for s in e.get("speakers") or [] if isinstance(s, dict) and s.get("name")]
    out += [f"Speakers: {'; '.join(named)}", ""] if named else []
    issues = ", ".join(mlink(issue_name, absu(run_md_path(issue_name))) for issue_name in e["runs"])
    rated = f"Rated {e['score']}/10 as social commentary. " if e.get("influencer") else ""
    count = (f"{len(e['key_insights'])} key insights, {len(e.get('dense_summary') or [])} summary sections"
             if e.get("key_insights") else plural(len(e["claims"]), "claim"))
    out += [f"{rated}{count}. Issues: {issues}. [HTML]({absu(e['page'])})", "", subject_note(e), ""]
    if e.get("key_insights"):
        out += [mt(e.get("context") or ""), "", mt(e.get("overview") or ""), "", "## Key insights", ""]
        for item in e["key_insights"]:
            url = editor_timestamp_url(e, item["start"])
            out += [f'- **{mt(item["title"])}** — {mt(item["text"])} {mt(item.get("why_it_matters") or "")} — {mt(item["speaker"])} · {moment_md(fmt_ts(moment_of(e, item["start"])), url)}'
                    + "".join(f' · {mlink("exact words", absu(part_path(e, part, "md")))}' for part, _, _ in cited_parts(e, [[item["start"], item["end"]]]))]
            if item.get("inference"):
                out += [f'  Editorial inference: {mt(item["inference"])}']
    if e.get("_parts"):
        shown = {id(c) for c in e["_own_claims"] if isinstance(c.get("timestamp"), int)} if not e.get("key_insights") else {id(c) for c in e["claims"]}
        out += ["", *(claim_md(c) for c in e["claims"] if id(c) not in shown), "", *map_md(e)]
    elif e.get("key_insights"):
        out += ["", "## Dense summary", ""]
        for item in e.get("dense_summary") or []:
            url = editor_timestamp_url(e, item["start"])
            out += [f'### {moment_md(fmt_ts(moment_of(e, item["start"])), url)} {mt(item["title"])}', "", mt(item["text"]), ""]
    else:
        out += [claim_md(c) for c in e["claims"]]
    if references := e.get("references"):
        out += ["", "## References", ""]
        for reference in references:
            meta = [ml(reference.get("source")), REFERENCE_LABELS.get(reference["relationship"], "")]
            if "start" in reference:
                start = reference["start"]
                meta.append(moment_md(fmt_ts(moment_of(e, start)), editor_timestamp_url(e, start)))
            meta.extend(mlink(link["title"], link["url"]) for link in reference.get("supporting_urls", []))
            details = " · ".join(filter(None, meta))
            title = mlink(reference["title"], reference["url"])
            out.append(f'- {title} — {ml(reference["context"])}' + (f' ({details})' if details else ""))
    return doc(out)


def tickers_lines(pub: dict, h: int = 1) -> list[str]:
    out = [f"{'#' * h} {TICKERS_NAME}", "", "Public tickers mentioned in claims, most claims first. One Markdown page per ticker; "
           f"[JSON]({absu('/tickers.json')}).", ""]
    for t, v in sorted(pub.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        out.append(f"- {mlink(t, absu(ticker_path(t, 'md')))}: {plural(len(v), 'claim')}, latest {max(claim_date(c) for c in v)}")
    return out


def tags_md(pub: dict, people: dict, cos: dict) -> str:
    """The three lists the Tags page shows, one Markdown file."""
    return doc([f"# {TAGS_NAME}", "", f"The ranked board is at [{SENTIMENT_NAME}]({absu(md_of(SENTIMENT_PATH))}).", ""]
               + tickers_lines(pub, 2) + [""] + people_lines(people, 2) + [""] + companies_lines(cos, 2))


def people_lines(people: dict, h: int = 1) -> list[str]:
    out = [f"{'#' * h} People", "", "Speakers with a name, most claims first. Unnamed speakers (host, guest, unknown) are not listed; "
           f"their claims are in the episode pages. [JSON]({absu('/people.json')}).", ""]
    for p in sorted(people.values(), key=lambda p: (-len(p["claims"]), p["name"])):
        roles = roles_of(p)
        role = f" ({mt(roles[0])})" if roles else ""
        out.append(f"- {mlink(p['name'], absu(person_path(p['slug'], 'md')))}{role}: {plural(len(p['claims']), 'claim')}, "
                   f"latest {max(claim_date(c) for c in p['claims'])}")
    return out


def people_md(people: dict) -> str:
    return doc(people_lines(people))


def episodes_md(reg: dict) -> str:
    out = ["# Episodes", "", f"Every episode considered across issues; those with claims link to a page. [JSON]({absu('/episodes.json')}).", ""]
    for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        t = mt(e["title"] or e["id"])
        head = mlink(t, absu(md_of(e["page"]))) if e["page"] else ml(t)
        out.append(f"- {head} — {mt(e['show'])}, {e['date']}, {plural(len(e['claims']), 'claim')}")
    return doc(out)


def index_md(runs: list[dict], reg: dict, pub: dict, people: dict, ireg: dict | None = None, eds: list[dict] | None = None,
             signals: dict | None = None) -> str:
    out = ["# Sigma", "", "> " + SUMMARY, "", NOTE, "",
           f"Machine-readable index: [llms.txt]({absu('/llms.txt')}). Everything in one file: [llms-full.txt]({absu('/llms-full.txt')}).", ""]
    if signals:
        out += [f"Market signals, every day: [Signals]({absu('/signals.md')}) ([index.json]({absu('/signals/index.json')})).", ""]
    if runs:
        out += ["## Browse", "", *(f"- [{g['name']}]({absu(md_of(subject_path(g)))})" + (f": {mt(g['about'])}" if g["about"] else "") for g in SUBJECTS), f"- [Themes]({absu('/themes.md')})", f"- [Shows]({absu('/shows.md')})", f"- [Companies]({absu('/companies.md')})", f"- [{SENTIMENT_NAME}]({absu(md_of(SENTIMENT_PATH))}): the ranked board", f"- [{TAGS_NAME}]({absu(md_of(TAGS_PATH))}) ({len(pub)} tickers)", f"- [People]({absu('/people.md')}) ({len(people)})",
                f"- [Episodes]({absu('/episodes.md')}) ({len(reg)})"] \
            + [f"- [{FEED_NAME}]({absu('/index.md')}): selected podcast episodes and creator videos, newest first"] \
            + ([f"- [{X_NAME}]({absu('/x.md')}): the day's edition from the X accounts Sigma follows"] if eds else []) + ["", "## Issues", ""]
        out += [f"- {mlink(issue_title(r), absu(run_md_path(r['name'])))}: {plural(len(shown(r)), 'episode')}, {plural(len(r['claims']), 'claim')}"
                for r in runs if shown(r) and not r.get("_subject")]
        top = feed_rows(reg, ireg)
        if top:
            out += ["", f"## {FEED_NAME}", ""]
            for e in top:
                title = mlink(e["title"] or e["id"], absu(md_of(e["page"])) if e.get("page") else e.get("url"))
                platform = "YouTube" if e.get("influencer") else "Podcast"
                published = e.get("published") or e.get("date")
                out.append(f"- {platform}: {title}, {mt(e.get('show'))}, {mt(published)}" + (f": {mt(e['reason'])}" if e.get("reason") and not e.get("key_insights") else ""))
        if wk := [r for r in runs if r["kind"] == "weekly"][:1]:
            out += ["", f"## Latest weekly: {issue_title(wk[0])}", ""]
            out += themes_md(wk[0], reg, 3)
            for e in shown(wk[0]):
                take = e["reason"] if e.get("reason") and e["reason"] != e.get("title") else ""
                out += episode_block_md(e, reg, 3, take=take)
    return doc(out)


SUMMARY = "What the people who move markets are saying, every claim traced to its source."


def issues_md(runs: list[dict]) -> str:
    return doc(["# Issues", "", f"Every issue, newest first. [JSON]({absu('/runs.json')}).", "",
                *(f"- [{issue_title(r)}]({absu(run_md_path(r['name']))}): {r['kind']}, {plural(len(shown(r)), 'episode')}, {plural(len(r['claims']), 'claim')} "
                  f"([JSONL]({absu('/runs/' + quote(r['name']) + '/claims.jsonl')}){themes_json_md(r)})" for r in runs if shown(r))])


def llms_txt(runs: list[dict], reg: dict, pub: dict, people: dict, ireg: dict | None = None, eds: list[dict] | None = None,
             signals: dict | None = None) -> str:
    top_t = sorted(pub.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:15]
    top_p = sorted(people.values(), key=lambda p: (-len(p["claims"]), p["name"]))[:15]
    n_claims = sum(len(r["claims"]) for r in runs)
    out = ["# Sigma", "", "> " + SUMMARY, "",
           f"{plural(sum(bool(shown(r)) for r in runs), 'issue')}, {plural(len(reg), 'episode')}, {plural(n_claims, 'claim')} so far. A claim is one sentence paraphrased from an "
           "episode, with its speaker, time and tickers. It is what a speaker said, not a verified fact and not investment advice. Every HTML page has a Markdown twin at the "
           "same path ending in `.md`.", "",
           "## Start here: from a question to the exact words", ""]
    for g in SUBJECTS:
        subject = absu(md_of(subject_path(g)))
        out += [f"- {g['name']}: open [{subject.rsplit('/', 1)[1]}]({subject}) for the short playbook and the episodes; each problem's full tips are on its own page."
                + (f" If no tip answers the question, scan [every passage]({absu(passages_path(g))}), one line each." if any(e.get("_parts") for e in subject_episodes(g, reg)) else "")]
    if pub:
        sym = top_t[0][0]
        out += [f"- Markets: open a ticker ([{sym}]({absu(ticker_path(sym, 'md'))}), at /tickers/SYM.md), a [person]({absu('/people.md')}), a [company]({absu('/companies.md')}) or a "
                f"[show]({absu('/shows.md')}). Each lists claims under their episodes. Pick the episode whose claims come closest, even if none states the answer."]
    out += ["- An episode's page, /episodes/ID.md, maps the whole recording: topic, voices, time range and size of each part, and the words used most in it. "
            "Stretches no summary covers are listed too.",
            "- Each entry opens one part, /episodes/ID/tSECONDS.md: the exact words, about 7,000 characters. Its header names the episode, show, date, voices and clock, and links the parts before and after.",
            "- Need all of it? The episode's page links the whole transcript as one file.",
            "- When quoting, cite speaker, show, date and time. Use a name only where the part gives one; otherwise say the speaker is not named. Transcripts are machine-made.", "",
            "## Everything at once", "",
            f"- [claims.jsonl]({absu('/claims.jsonl')}): one claim per line, to filter by `date`, `tickers`, `person` or `show`. A moment in both a daily and a weekly issue appears twice",
            f"- [llms-full.txt]({absu('/llms-full.txt')}): every claim as Markdown, newest first ({plural(n_claims, 'claim')}, a very large page)",
            f"- [Home]({absu('/index.md')}): the newest selected podcast and YouTube episodes, followed by the latest weekly issue", ""]
    if signals:
        out += signals_site.llms_section(signals, signals_shell())
    out += ["## Indexes", "",
            *(f"- [{g['name']}]({absu(md_of(subject_path(g)))}): {mt(g['about'] or g['name'])}" for g in SUBJECTS),
            f"- [Issues]({absu('/issues.md')}): every daily, weekly and one-off issue ([JSON]({absu('/runs.json')})). A weekly opens with its cross-episode themes",
            f"- [{SENTIMENT_NAME}]({absu(md_of(SENTIMENT_PATH))}): the market, rates and credit, then US-listed tickers, ranked by how bullish or bearish the sources are "
            f"([JSON]({absu('/tickers.json')}): all {len(pub)} symbols)",
            f"- [{TAGS_NAME}]({absu(md_of(TAGS_PATH))}): every ticker, person and company with a page",
            f"- [People]({absu('/people.md')}): {len(people)} named speakers ([JSON]({absu('/people.json')}))",
            f"- [Episodes]({absu('/episodes.md')}): {len(reg)} episodes ([JSON]({absu('/episodes.json')}))",
            f"- [Shows]({absu('/shows.md')}): one page per show ([JSON]({absu('/shows.json')}))",
            f"- [Companies]({absu('/companies.md')}): one page per company, with its episodes, claims and people ([JSON]({absu('/companies.json')}))",
            f"- [find-index.json]({absu('/find-index.json')}): the data behind the browser-only [Find]({absu('/find/')}) page; [its keys]({absu('/find.md')})"]
    if eds:
        out.append(f"- [{SOCIAL_NAME} › {X_NAME}]({absu('/x.md')}): one edition a day from the X accounts Sigma follows "
                   f"([this week]({absu('/x/week.md')}), [archive]({absu('/x/archive.md')}), a day at /x/YYYY-MM-DD.md); the authors' claims, not verified")
    out.append("")
    if top_t:
        out += ["## Most-mentioned tickers", "", ", ".join(f"[{t}]({absu(ticker_path(t, 'md'))}) {len(v)}" for t, v in top_t), ""]
    if top_p:
        out += ["## Most-quoted people", "", ", ".join(f"[{mt(p['name'])}]({absu(person_path(p['slug'], 'md'))}) {len(p['claims'])}" for p in top_p), ""]
    out += ["## Optional", "", f"- [Sitemap]({absu('/sitemap.xml')})", ""]
    return doc(out)


def llms_full(runs: list[dict], reg: dict) -> str:
    out = ["# Sigma: all claims", "", "> " + SUMMARY, "", NOTE, "",
           f"Newest issue first; inside an issue, episodes in the issue's order, claims by speaker timestamp. Index: {absu('/llms.txt')}", ""]
    for r in filter(shown, runs):
        out += [f"## {issue_title(r)} ({r['name']})", ""]
        out += themes_md(r, reg, 3)
        for e in shown(r):
            out += episode_block_md(e, reg, 3)
    return doc(out)


# ---------------------------------------------------------------- JSON indexes

def dump(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False) + "\n"


def episode_json(e: dict) -> dict:
    return {"episode_id": e["id"], "title": e["title"], "show": e["show"], "published": e["published"], "url": e["url"],
            "youtube_url": e["youtube_url"], "apple_url": e["apple_url"], "spotify_url": e["spotify_url"],
            "spotify_kind": e["spotify_kind"], "transcript_url": e["transcript_url"],
            **({"hosted_transcript_url": e["hosted_transcript_url"]} if e.get("hosted_transcript_url") else {}), "claims": len(e["claims"]), "issues": e["runs"],
            "user_pick": bool(e.get("user_pick")), **picked_at(e), "score": e["score"], "reason": e["reason"], "topics": e.get("topics", []), "companies": list(e.get("edges", {})),
            "lenses": e.get("lenses", []), "image_url": e.get("image_url"), "show_image_url": e.get("show_image_url"),
            "key_insights": e.get("key_insights", []), "dense_summary": e.get("dense_summary", []),
            **({k: e[k] for k in ("references", "youtube_clock") if e.get(k)}),
            "context": e.get("context"), "overview": e.get("overview"), "transcript_source": e.get("transcript_source"), "editor_source": e.get("editor_source"),
            "page": absu(e["page"]) if e["page"] else None, "md": absu(md_of(e["page"])) if e["page"] else None}


def shows_json(reg: dict, ent: ents.Entities) -> list[dict]:
    by: dict[str, list[dict]] = {}
    for e in reg.values():
        by.setdefault(e["show"] or "Unknown", []).append(e)
    out = []
    for show, eps in by.items():
        eps = sorted(eps, key=lambda e: (e["date"], e["id"]), reverse=True)
        out.append({"show": show, "episodes": [{"episode_id": e["id"], "title": e["title"], "published": e["published"],
                                                "claims": len(e["claims"]), "page": absu(e["page"]) if e["page"] else None}
                                               for e in eps],
                    "episode_count": len(eps), "claims": sum(len(e["claims"]) for e in eps),
                    "latest_date": eps[0]["date"] or None, "tags": show_topics(ent, show),
                    "lenses": ents.lenses_of(ent, show_topics(ent, show), [], 0),
                    "page": absu(show_path(show)) if any(e["claims"] for e in eps) and show != "Unknown" else None,
                    "md": absu(show_path(show, "md")) if any(e["claims"] for e in eps) and show != "Unknown" else None})
    return sorted(out, key=lambda s: (-s["claims"], s["show"]))


# ---------------------------------------------------------------- X (a third kind of source: one edition a day, with the posts behind it)

def x_mark() -> str:
    """The X tile, like a lens tile: it marks the X side of the YouTube | X switch."""
    return f'<span class="mark x" role="img" aria-label="X">{X_LOGO}</span>'


def annotate_posts(posts: list[dict], ent: ents.Entities, cos: dict, pub: dict) -> None:
    """Chips from a post's cashtags: the company page, else the ticker page, else plain text for a private name."""
    for p in posts:
        ids = [ents.resolve_ticker(ent, t)[0] for t in p["tickers"]]
        p["_chips"] = "".join(
            f'<a class="chip" href="{esc(company_path(cid))}">{esc(ents.resolve_ticker(ent, t)[1])}</a>' if cid in cos
            else f'<a class="chip" href="{esc(ticker_path(t))}">{esc(t)}</a>' if t in pub
            else f'<span class="chip">{esc(t[8:] if is_private(t) else t)}</span>' for t, cid in zip(p["tickers"], ids))


def post_entry(p: dict, n: int) -> str:
    """One cited post: the number the sentences cite it by, its author and tickers, then an empty slot that the page fills with X's embed as it scrolls near."""
    chips = f' <span class="cos">{p["_chips"]}</span>' if p["_chips"] else ""
    who = (f'<a href="{esc(p["_creator_path"])}">@{esc(p["handle"])}</a>' if p.get("_creator_path")  # a creator's page, which has the profile's posts
           else f'<a href="https://x.com/{esc(p["handle"])}" rel="noopener noreferrer">@{esc(p["handle"])}</a>')
    return (f'<li class="post" id="p-{esc(p["id"])}">{f"<span class=n>{n}</span>" if n else ""}<div>'
            f'<div class="meta">{who}{chips}</div>'
            f'<div class="embed" data-href="https://twitter.com/{esc(p["handle"])}/status/{esc(p["id"])}"><a class="open" href="{esc(p["url"])}" rel="noopener noreferrer">Open on X</a></div>'
            f'</div></li>')


# Every X post is X's own embed (platform.twitter.com/widgets.js, do-not-track), loaded as it scrolls near the viewport: X shows the
# text, and a reader's browser contacts X only for posts it is about to show. The published edition carries no post text.
EMBED_JS = script("embed.js")


X_TABS = (("/x/", "Latest", "today"), ("/x/week/", "This week", "week"), ("/x/archive/", "Archive", "archive"))
EDITION_NOTE = "Authors' claims, not verified, not advice."


def x_tabs(cur: str) -> str:
    on = ' aria-current="page"'
    return (f'{social_switch("x")}<nav class="xtabs" aria-label="X editions">'
            + "".join(f'<a href="{h}"{on if k == cur else ""}>{n}</a>' for h, n, k in X_TABS) + "</nav>")


def load_editions(published: Path) -> list[dict]:
    """published/x/editions/<date>.json, newest first. A sentence or post with a bad id or handle is dropped."""
    out = []
    for f in sorted((published / "x" / "editions").glob("*.json"), reverse=True) if (published / "x" / "editions").is_dir() else []:
        try:
            e = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(e.get("date") or "")):
            continue
        ok = lambda p: re.fullmatch(r"[A-Za-z0-9_]{1,15}", str(p.get("handle") or "")) and str(p.get("id") or "").isdigit()
        posts = [p for p in e.get("posts") or [] if ok(p)]
        ids = {p["id"] for p in posts}
        blurb = lambda k: [{"theme": str(s.get("theme") or ""), "text": str(s["text"]), "cites": [c for c in s.get("cites") or [] if c in ids]}
                           for s in e.get(k) or [] if s.get("text")]
        card = lambda p: {"id": p["id"], "handle": p["handle"],
                          "tickers": [t.lstrip("$").upper() for t in p.get("cashtags") or [] if isinstance(t, str) and re.fullmatch(r"\$?[A-Za-z0-9.]{1,10}", t)],
                          "url": f"https://x.com/{p['handle']}/status/{p['id']}"}
        win = e.get("window")  # the scan window's end is the only time an edition file holds; a date alone when it is missing or unreadable
        end = str(win[-1]) if isinstance(win, list) and win and isinstance(win[-1], str) and len(win[-1]) > 10 else ""
        out.append({"date": e["date"], "at": end or e["date"], "headline": str(e.get("headline") or ""), "signals": blurb("signals"),
                    "accounts": e.get("accounts"), "posts_read": e.get("posts_read"),
                    "posts": [card(p) for p in posts], "more": [card(p) for p in e.get("more") or [] if ok(p) and p["id"] not in ids]})
    return out


def x_day_path(d: str) -> str:
    return f"/x/{d}/"


def themes_of(sentences: list[dict]) -> list[tuple[str, list[dict]]]:
    """Consecutive sentences grouped by their theme; an edition written before themes is one untitled group."""
    out: list[tuple[str, list[dict]]] = []
    for s in sentences:
        if out and out[-1][0] == s["theme"]:
            out[-1][1].append(s)
        else:
            out.append((s["theme"], [s]))
    return out


def blurb_html(ed: dict, ent: ents.Entities, base: str = "", h: int = 2, embeds: bool = False) -> str:
    """The sentences by lens, each ending in the numbers of its posts (anchors on this page, or on the day page when `base` is set).
    A themed edition reads as sections: the theme, its sentences as one paragraph, and with `embeds` the posts it cites, folded
    under "Show N posts" so a reader can move theme to theme; a check marks a theme read, folds it and moves to the next."""
    num = {p["id"]: i for i, p in enumerate(ed["posts"], 1)}
    post = {p["id"]: p for p in ed["posts"]}
    cite = lambda c: f'<a class="cite" href="{base}#p-{esc(c)}" aria-label="Post {num[c]} by @{esc(post[c]["handle"])}">{num[c]}</a>'
    out = ""
    for lens in ("signals",):
        if not ed[lens]:
            continue
        name = (ent.lenses.get(lens) or {}).get("name") or lens.upper()
        body = ""
        for k, (theme, ss) in enumerate(themes_of(ed[lens])):
            if not theme:
                body += '<ol class="blurb">' + "".join(f'<li>{esc(s["text"])}' + "".join(map(cite, s["cites"])) + "</li>" for s in ss) + "</ol>"
                continue
            shown = list(dict.fromkeys(c for s in ss for c in s["cites"]))
            done = (f'<button type="button" class="done" aria-pressed="false" aria-label="Mark read: {esc(theme)}">✓</button>'
                    if embeds else "")
            body += (f'<section class="theme" data-key="{esc(ed["date"])}:{lens}:{k}"><div class="thead"><h{h + 1}>{esc(theme)}</h{h + 1}>{done}</div>'
                     f'<p class="blurb">' + " ".join(esc(s["text"]) + "".join(map(cite, s["cites"])) for s in ss) + "</p>"
                     + (f'<details class="tposts"><summary>Show {len(shown)} post{"s" if len(shown) != 1 else ""}</summary>'
                        f'<ol class="posts">{"".join(post_entry(post[c], num[c]) for c in shown)}</ol></details>' if embeds else "")
                     + "</section>")
        out += (f'<div><h{h} class="lensname">{lens_mark(ent, lens, False) if lens in ent.lenses else ""}{esc(name)}</h{h}>'
                f'{body}</div>')
    return out + (THEME_JS if embeds and "data-key" in out else "")


# A theme's check folds it to its title and scrolls to the next unread one; the pick is kept per browser. A cite opens the
# folded posts it points into.
THEME_JS = script("themes.js")


def edition_meta(ed: dict) -> str:
    bits = [human_date(ed["date"], True)]
    if ed.get("accounts"):
        bits.append(f'{ed["accounts"]} accounts')
    if ed.get("posts_read"):
        bits.append(f'{ed["posts_read"]} posts read')
    return " · ".join(bits)


def edition_page(ed: dict, ent: ents.Entities, cur: str, lead: str = "") -> str:
    """`lead` is the day's Signals view (signals_site.lead), which these pages open with; the edition follows it under its own headline."""
    # a post a themed section already shows is not shown again under Posts
    inline = {c for s in ed["signals"] if s["theme"] for c in s["cites"]}
    posts = "".join(post_entry(p, i) for i, p in enumerate(ed["posts"], 1) if p["id"] not in inline)
    more = "".join(post_entry(p, 0) for p in ed["more"])
    h = "h2" if lead else "h1"
    body = (f'{x_tabs(cur)}{deprecated_banner(ed["date"])}{lead}<{h}>{esc(ed["headline"] or "Latest edition")}</{h}><p class="meta">{esc(edition_meta(ed))}</p>'
            f'{blurb_html(ed, ent, embeds=True)}<p class="meta note">{esc(EDITION_NOTE)}</p>'
            + (f'<div><h2>{"More posts" if inline else "Posts"}</h2><ol class="posts">{posts}</ol></div>' if posts else "")
            + (f'<div><h2>More from today</h2><ol class="posts wide">{more}</ol></div>' if more else "") + EMBED_JS)
    return page(f"X {human_date(ed['date'])} · {SITE}", body, "social", ed["headline"] or "What the X accounts Sigma follows said in the latest edition.",
                md="/x.md" if cur == "today" else md_of(x_day_path(ed["date"])))


def edition_md(ed: dict, ent: ents.Entities, lead: str = "") -> str:
    num = {p["id"]: i for i, p in enumerate(ed["posts"], 1)}
    out = [lead] if lead else []
    out += [f"{'##' if lead else '#'} {ed['headline'] or 'X today'}", "", edition_meta(ed), "", EDITION_NOTE, ""]
    line = lambda p: mlink('@' + p['handle'], p['url']) + (f", {', '.join(mt(t) for t in p['tickers'])}" if p["tickers"] else "")
    for lens in ("signals",):
        if ed[lens]:
            out += [f"## {(ent.lenses.get(lens) or {}).get('name') or lens.upper()}", ""]
            for theme, ss in themes_of(ed[lens]):
                out += ([f"### {ml(theme)}", ""] if theme else [])
                out += [f"- {ml(s['text'])} " + " ".join(f"[{num[c]}]" for c in s["cites"]) for s in ss] + [""]
    out += ["## Posts", ""] + [f"{num[p['id']]}. {line(p)}" for p in ed["posts"]]
    if ed["more"]:
        out += ["", "## More from today", ""] + [f"- {line(p)}" for p in ed["more"]]
    return doc(out)


def week_page(eds: list[dict], ent: ents.Entities) -> str:
    days = "".join(f'<section class="day"><p class="date">{esc(human_date(e["date"], True))}</p>'
                   f'<h2 class="day-title"><a href="{x_day_path(e["date"])}">{esc(e["headline"] or "X today")}</a></h2>'
                   f'{blurb_html(e, ent, x_day_path(e["date"]), 3)}</section>' for e in eds)
    return page(f"X this week · {SITE}", f'{x_tabs("week")}{deprecated_banner(eds[0]["date"] if eds else "")}{days or "<p>No editions this week.</p>"}', "social",
                "The week on X: each day's edition.", md="/x/week.md")


def week_md(eds: list[dict]) -> str:
    out = ["# X this week", ""]
    for e in eds:
        out += [f"## {mlink(e['headline'] or e['date'], x_day_path(e['date']))}", "", edition_meta(e), ""]
        out += [f"- {ml(s['text'])}" for s in e["signals"]] + [""]
    return doc(out)


def archive_page(eds: list[dict]) -> str:
    rows = "".join(f'<li><a class="d" href="{x_day_path(e["date"])}">{esc(human_date(e["date"], True))}</a>'
                   f'<a href="{x_day_path(e["date"])}">{esc(e["headline"] or "X today")}</a></li>' for e in eds)
    return page(f"X archive · {SITE}", f'{x_tabs("archive")}{deprecated_banner(eds[0]["date"] if eds else "")}<ul class="archive">{rows}</ul>', "social", "Every daily X edition.", md="/x/archive.md")


def archive_md(eds: list[dict]) -> str:
    return doc(["# X archive", ""] + [f"- {mlink(e['date'], x_day_path(e['date']))}: {ml(e['headline'])}" for e in eds])


# ---------------------------------------------------------------- build


def jsonl(claims: list[dict]) -> str:
    return "".join(json.dumps({k: v for k, v in c.items() if not k.startswith("_")}, ensure_ascii=False) + "\n" for c in claims)


AI_BOTS = ["GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "anthropic-ai",
           "PerplexityBot", "Perplexity-User", "Google-Extended", "Applebot-Extended", "CCBot", "cohere-ai", "Meta-ExternalAgent",
           "Amazonbot", "Bytespider"]


def robots_txt() -> str:
    blocks = ["User-agent: *\nAllow: /\n"] + [f"User-agent: {b}\nAllow: /\n" for b in AI_BOTS]
    return "\n".join(blocks) + f"\nSitemap: {absu('/sitemap.xml')}\n"


def sitemap_xml(entries: list[tuple]) -> str:
    rows = []
    for path, last in entries:
        lm = f"<lastmod>{esc(last)}</lastmod>" if last else ""
        rows.append(f"<url><loc>{esc(absu(path))}</loc>{lm}</url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(rows) + "\n</urlset>\n")


def trading_page(catalog: dict) -> tuple[str, str]:
    sections = catalog["sections"]
    body = [f"<h1>{trading.TITLE}</h1>", '<div class="article"><h2>Review digest</h2><ul class="al">']
    md = [f"# {trading.TITLE}", "", "## Review digest", ""]
    for section in sections:
        sources = [(c["label"], trading.watch(c["video"], c["seconds"])) for c in section["clips"]]
        links = " · ".join(f'<a href="{esc(url)}">{esc(label)}</a>' for label, url in sources)
        md_links = " · ".join(mlink(label, url) for label, url in sources)
        body.append(f'<li><b><a href="#technique-{section["id"]}">{esc(section["title"])}</a>.</b> '
                    f'{esc(section["digest"])} {links}</li>')
        md.append(f'- **{ml(section["title"])}.** {ml(section["digest"])} {md_links}.')
    body.append('</ul><h2 id="video-library">Video library</h2>')
    md.extend(["", "## Video library", ""])
    playlists = [(p["title"], trading.playlist_url(p["id"])) for p in catalog["playlists"]]
    body.append("<p>" + " · ".join(f'<a href="{esc(url)}">{esc(title)}</a>' for title, url in playlists) + "</p>")
    md.extend([" · ".join(mlink(title, url) for title, url in playlists), ""])
    for section in sections:
        body.append(f'<h3 id="technique-{section["id"]}">{esc(section["title"])}</h3><ul class="al">')
        md.extend([f'### {ml(section["title"])}', ""])
        for video in section["videos"]:
            url = trading.watch(video["id"])
            minutes = (video["duration"] + 30) // 60
            body.append(f'<li><a href="{esc(url)}">{esc(video["title"])}</a> <span class="mut">{minutes} min</span></li>')
            md.append(f'- {mlink(video["title"], url)} · {minutes} min')
        body.append("</ul>")
        md.append("")
    body.append("</div>")
    return page(f"{trading.TITLE} · {SITE}", "".join(body), "research", md=md_of(trading.PATH)), doc(md)


def research_index_page(posts: list[dict], trading_link: bool = False) -> tuple[str, str]:
    body, lines = "<h1>Research</h1>", ["# Research", ""]
    if trading_link:
        body += f'<p><a href="{trading.PATH}">{trading.TITLE}</a></p>'
        lines += [f"- {mlink(trading.TITLE, absu(md_of(trading.PATH)))}", ""]
    if not posts:
        body += "<p>No research is published yet.</p>"
        lines.append("No research is published yet.")
    reports = [p for p in posts if public_research.is_special_report(p)]
    articles = [p for p in posts if not public_research.is_special_report(p)]
    for section_id, heading, group in (("special-reports", "Special reports", reports), ("articles", "Articles", articles)):
        if not group:
            continue
        body += f'<section aria-labelledby="{section_id}"><h2 id="{section_id}">{heading}</h2>'
        rows = "".join(f'<li><span class="d">{esc(p["date"])}</span><a href="{public_research.post_path(p["slug"])}">{esc(p["title"])}</a>'
                       f'<p class="lede">{esc(p["summary"])}</p></li>' for p in group)
        body += f'<ul class="archive articles">{rows}</ul></section>'
        lines += [f"## {heading}", ""]
        lines += [f"- {p['date']}: [{ml(p['title'])}]({absu(public_research.post_path(p['slug']))}) — {ml(p['summary'])}" for p in group]
        lines.append("")
    md = doc(lines)
    return page(f"Research · {SITE}", body, "research", "Special reports and articles.", md=md_of("/research/")), md


def research_post_pages(posts: list[dict], emit, out: Path, sitemap: list[tuple]) -> None:
    public = []
    for post in posts:
        path = public_research.post_path(post["slug"])
        body = f'<h1>{esc(post["title"])}</h1><p class="date">{esc(post["date"])}</p><p class="lede">{esc(post["summary"])}</p>{article.render(post["body"])}'
        markdown = doc([f"# {post['title']}", "", post["date"], "", post["summary"], "", *post["body"].strip().splitlines()])
        if public_research.is_special_report(post):
            body += '<p class="meta"><a href="/research/#special-reports">All special reports</a></p>'
        emit(path, page(f"{post['title']} · {SITE}", body, "research", post["summary"], md=md_of(path), updated=post["date"]), markdown, post["date"])
        public.append({**post, "path": absu(path), "markdown": absu(md_of(path))})
        write(out / "research" / f"{post['slug']}.json", json.dumps(post, ensure_ascii=False, indent=1) + "\n")
        sitemap.append((f"/research/{post['slug']}.json", post["date"]))
    write(out / "research" / "index.json", json.dumps({"posts": public}, ensure_ascii=False, indent=1) + "\n")


def build(published: Path, out: Path, base_url: str | None = None, entities_file: Path | None = None) -> dict:
    global BASE_URL, SITE, MAKER, X_PROFILE, SITE_YEAR, PICKS_LABEL, OPERATOR, ANALYTICS_ON, SUBJECTS
    old = (BASE_URL, SITE, MAKER, X_PROFILE, SITE_YEAR, PICKS_LABEL, OPERATOR, ANALYTICS_ON, SUBJECTS)
    identity = load_site_identity(base_url=base_url)
    PICKS_LABEL, OPERATOR, ANALYTICS_ON = identity.picks_label, identity.operator, identity.analytics
    BASE_URL, SITE, MAKER, X_PROFILE = identity.base_url, identity.name, identity.maker, identity.x_profile
    try:
        research_posts = public_research.load()
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
        try:
            stage.chmod(0o755)
            result = _build(published, stage, entities_file or data_root() / "entities.json", research_posts)
            if out.exists():
                gone = stage.with_name(stage.name + ".old")
                out.rename(gone)
                stage.rename(out)
                shutil.rmtree(gone)
            else:
                stage.rename(out)
            return result
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    finally:
        BASE_URL, SITE, MAKER, X_PROFILE, SITE_YEAR, PICKS_LABEL, OPERATOR, ANALYTICS_ON, SUBJECTS = old


def _build(published: Path, out: Path, entities_file: Path, research_posts: list[dict] | None = None) -> dict:
    global SITE_YEAR, SUBJECTS
    trading_catalog = trading.load(published)
    ent = ents.load(entities_file)
    found = collect(published, ent, BASE_URL)
    runs, merged, social_merged, shown_under, people, reg, iruns = (
        found.runs, found.merged, found.social_merged, found.shown_under, found.people, found.reg, found.iruns)
    pub, ipub, shows, cos, ireg, allreg = found.pub, found.ipub, found.shows, found.cos, found.ireg, found.allreg
    SUBJECTS = found.subjects
    for e in reg.values():
        e["_marks"] = "".join(lens_mark(ent, lid) for lid in e["lenses"])
    for e in ireg.values():
        e["_marks"] = social_mark()
    research_posts = research_posts or []
    home_rows = feed_rows(reg, ireg)
    home_days = {e["date"][:10] for e in home_rows}
    issue_of = {r["name"]: "" if run_redirect(r, home_days) else run_path(r["name"]) for r in runs}  # a claim links its issue only where the issue has a page
    for c in [c for r in runs for c in r["claims"] + r["influencer"]["claims"]] + [c for e in allreg.values() for c in e["claims"]]:
        c["_issue_path"] = issue_of.get(c.get("run"), "")
        said_in = allreg.get(c.get("episode_id")) or {}
        if said_in.get("youtube_clock") and isinstance(c.get("timestamp"), int) and not opens_at_a_time(c.get("link")):
            c["link"] = editor_timestamp_url(said_in, c["timestamp"])
    hosted, texts = {}, {}
    for eid, (digest, text) in hosted_transcripts(published.parent, found).items():
        path = f"/transcripts/{digest}.txt"
        hosted[path] = texts[eid] = text
        allreg[eid]["hosted_transcript_url"] = absu(path)
    add_passages(published.parent, found, texts)
    for path, text in hosted.items():
        write(out / file_of(path), text)
    from .show_art import cache_root, copy_show_art, show_sources
    artwork = copy_show_art(show_sources(allreg.values()), cache=cache_root(), out=out)
    for e in allreg.values():
        e["_show_art_url"] = artwork.get(e.get("show_image_url"), "")
    try:
        source_of = creators.source_names(data_root() / "sources.yaml")
    except OSError:
        source_of = {}
    crs = creators.load(data_root() / "creators.json")
    show_owner = {norm_show(n): c.id for c in crs for s in c.sources for n in source_of.get(s, [])}
    views = x_views(published)
    cpages = {}  # creator id -> (creator, videos, posts): a creator with nothing to list has no page
    for c in crs:
        eps_, posts_ = creator_items(c, ireg, views, show_owner)
        if eps_ or posts_:
            cpages[c.id] = (c, eps_, posts_)
    handle_page = {h.lower(): creator_path(cid) for cid, (c, _, _) in cpages.items() for h in c.x}
    for e in ireg.values():  # a Social row's show name links the creator's page
        if (cid := show_owner.get(norm_show(e.get("show")))) in cpages:
            e["_show_path"] = creator_path(cid)
    for e in reg.values():
        e["_show_path"] = show_path(e["show"]) if e["show"] in shows else ""
    for r in runs:  # issue pages and claim lists link the show the episode registry settled on
        for x in r["episodes"] + r["claims"]:
            x["_show_path"] = (reg.get(x.get("episode_id") or x.get("id")) or {}).get("_show_path", "")
    newest = runs[0]["date"] if runs else ""
    SITE_YEAR = int(newest[:4]) if newest[:4].isdigit() else 0
    sm: list[tuple] = []
    adays = signals_site.load(published)[0]  # Signals data adds the Signals panel to the home page and the Signals view to /x/
    signals = bool(adays)

    def emit(path: str, html_s: str, md_s: str, last: str = "") -> None:
        """Write an HTML page and its Markdown twin, and list both in the sitemap."""
        write(out / file_of(path), html_s)
        write(out / file_of(md_of(path)), md_s)
        sm.extend([(path, last or newest), (md_of(path), last or newest)])

    write(out / "style.css", TOKENS.read_text(encoding="utf-8") + STYLE.read_text(encoding="utf-8") + article.CSS + (signals_site.CSS if signals else ""))
    if ASSETS.is_dir():
        for f in ASSETS.iterdir():
            shutil.copy(f, out / f.name)
    eds = load_editions(published)
    emit("/", index_page(runs, reg, ent, side=signals_site.panel(adays), ireg=ireg), index_md(runs, reg, pub, people, ireg, eds, adays))
    signals_site.build(published, out, emit, sm, newest, signals_shell())
    research_html, research_markdown = research_index_page(research_posts, trading_catalog is not None)
    emit("/research/", research_html, research_markdown, research_posts[0]["date"] if research_posts else newest)
    research_post_pages(research_posts, emit, out, sm)
    if trading_catalog is not None:
        emit(trading.PATH, *trading_page(trading_catalog))
    sm.append(("/research/index.json", research_posts[0]["date"] if research_posts else newest))
    write(out / file_of("/alpha/"), redirect_page("/signals/", "Signals", md_of("/alpha/")))
    write(out / file_of(md_of("/alpha/")), doc(["# Signals", "", f"Moved to [Signals]({absu('/signals.md')})."]))
    if signals:
        write(out / file_of("/podcasts/"), redirect_page("/", PODCASTS_NAME, "/index.md"))
        write(out / "podcasts.md", doc([f"# {PODCASTS_NAME}", "", f"Moved to [the home page]({absu('/index.md')})."]))
    for group in SUBJECTS:
        rows = subject_episodes(group, reg)
        advice = guide.load(published.parent, group["id"])
        emit(subject_path(group), subject_page(group, rows, advice, allreg), subject_md(group, rows, advice, allreg), guide.updated(advice) if advice else rows[0]["date"])
        if advice:
            write(out / file_of(subject_json_path(group)), subject_json(group, rows, advice, allreg))
            sm.append((subject_json_path(group), guide.updated(advice)))
        for problem in advice["problems"] if advice else []:
            write(out / file_of(problem_path(group, problem)), doc(problem_md(group, problem, advice, allreg, 1)))
        if any(e.get("_parts") for e in rows):
            write(out / file_of(passages_path(group)), passages_md(group, rows))
    emit("/themes/", themes_page(runs), themes_index_md(runs, reg))
    emit("/shows/", shows_index(shows, ent), shows_md(shows, ent))
    emit(TAGS_PATH, tags_page(pub, people, cos, ent), tags_md(pub, people, cos))
    for old, k in (("/companies/", "companies"), ("/people/", "people")):  # the two indexes live on the Tags page now; their Markdown lists stay for agents
        write(out / file_of(old), redirect_page(f"{TAGS_PATH}#{k}", k.capitalize(), md_of(old)))
    write(out / file_of(md_of("/companies/")), companies_md(cos))
    sm.append((md_of("/companies/"), newest))
    emit(NOTICE_PATH, notice_page(), notice_md())
    emit("/find/", find_page(ent, newest_of(*(e["date"] for e in allreg.values()))), find_md(ent))
    write(out / file_of(SOCIAL_PATH), redirect_page("/", FEED_NAME, md_of(SOCIAL_PATH)))
    write(out / file_of(md_of(SOCIAL_PATH)), doc([f"# {FEED_NAME}", "", "Moved to [the home page](/index.md)."]))
    for e in eds:
        annotate_posts(e["posts"] + e["more"], ent, cos, pub)
        for p in e["posts"] + e["more"]:
            p["_creator_path"] = handle_page.get(str(p["handle"]).lower(), "")
        lh, lm = signals_site.lead(adays, e["date"], signals_shell())
        emit(x_day_path(e["date"]), edition_page(e, ent, "day", lh), edition_md(e, ent, lm), e["date"])
    if not eds:
        emit("/x/", page(f"X · {SITE}", deprecated_banner("") + "<h1>X</h1><p>No editions are published yet.</p>", "social", md="/x.md"), doc(["# X", "", "No editions are published yet."]), newest)
    if eds:
        week = [e for e in eds if e["date"] >= (date.fromisoformat(eds[0]["date"]) - timedelta(days=6)).isoformat()]
        lh, lm = signals_site.lead(adays, eds[0]["date"], signals_shell())
        emit("/x/", edition_page(eds[0], ent, "today", lh), edition_md(eds[0], ent, lm), eds[0]["date"])
        emit("/x/week/", week_page(week, ent), week_md(week), eds[0]["date"])
        emit("/x/archive/", archive_page(eds), archive_md(eds), eds[0]["date"])
    bh, bm = board_pages(published, reg, ireg, {norm_ticker(t): t for t in (*ipub, *pub)})
    emit(SENTIMENT_PATH, bh, bm)
    for old in OLD_BOARD_PATHS:  # not in the sitemap: they only point on
        write(out / file_of(old), redirect_page(SENTIMENT_PATH, SENTIMENT_NAME, md_of(old)))
        write(out / file_of(md_of(old)), doc([f"# {SENTIMENT_NAME}", "", f"Moved to [{SENTIMENT_NAME}]({absu(md_of(SENTIMENT_PATH))})."]))
    write(out / "find-index.json", json.dumps(find_index(allreg, ent, cos), ensure_ascii=False, separators=(",", ":")) + "\n")
    write(out / file_of(md_of("/people/")), people_md(people))
    sm.append((md_of("/people/"), newest))
    index = []
    for r in runs:
        p = run_path(r["name"])
        if to := run_redirect(r, home_days):  # the address lands on that day in the home page's Newest list; the Markdown twin and claims stay
            write(out / file_of(p), redirect_page(to, issue_title(r), run_md_path(r["name"])))
            write(out / file_of(md_of(p)), run_md(r, reg))
            sm.append((md_of(p), r["date"]))
        else:
            emit(p, run_page(r), run_md(r, reg), r["date"])
        if r["claims"]:
            write(out / "runs" / r["name"] / "claims.jsonl", jsonl(r["claims"]))
        row = {"run": r["name"], "kind": r["kind"], "date": r["date"], "episodes": len(r["episodes"]),
               "claims": len(r["claims"]), "page": f"/runs/{r['name']}/", "claims_path": f"/runs/{r['name']}/claims.jsonl"}
        if r.get("themes"):
            write(out / "runs" / r["name"] / "themes.json", dump(r["themes"]))
            row["themes_path"] = f"/runs/{r['name']}/themes.json"
        index.append(row)
    all_claims = [c for r in runs for c in r["claims"]]
    write(out / "claims.jsonl", jsonl(all_claims))
    write(out / "runs.json", json.dumps({"runs": index, "claims_path": "/claims.jsonl"}, indent=1, ensure_ascii=False) + "\n")
    tj = []
    for sym, cl in sorted(pub.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        p = ticker_path(sym)
        last = max(claim_date(c) for c in cl)
        emit(p, ticker_page(sym, cl, ipub.get(sym, [])), ticker_md(sym, cl, allreg, ipub.get(sym, [])), last)
        tj.append({"symbol": sym, "claims": len(cl), "episodes": len({c.get("episode_id") for c in cl}), "latest_date": last,
                   "page": absu(p), "md": absu(md_of(p))})
    for sym, cl in sorted(ipub.items()):  # a ticker only influencers named still gets the page their chips link to; the ticker index leaves it out
        if sym not in pub:
            emit(ticker_path(sym), ticker_page(sym, [], cl), ticker_md(sym, [], allreg, cl), max(claim_date(c) for c in cl))
    profiles = speaker_profiles(reg)
    pj = []
    for p_ in sorted(people.values(), key=lambda p: (-len(p["claims"]), p["name"])):
        p = person_path(p_["slug"])
        last = max(claim_date(c) for c in p_["claims"])
        emit(p, person_page(p_, ents.affiliation(ent, p_["slug"]), cos, profiles.get(p_["slug"])), person_md(p_, reg, profiles.get(p_["slug"])), last)
        pj.append({"slug": p_["slug"], "name": p_["name"], "roles": roles_of(p_), "claims": len(p_["claims"]),
                   "episodes": len({c.get("episode_id") for c in p_["claims"]}), "latest_date": last,
                   "page": absu(p), "md": absu(md_of(p))})
    have = {norm_ticker(t): t for t in (*ipub, *pub)}  # every ticker that has a page
    for cid, (c, eps_, posts_) in cpages.items():
        emit(creator_path(cid), creator_page(c, eps_, posts_, have), creator_md(c, eps_, posts_),
             newest_of(*(e["date"] for e in eps_), *(p["date"] for p in posts_)))
    for name, eps in shows.items():
        emit(show_path(name), show_page(name, eps, ent), show_md(name, eps, reg, ent), eps[0]["date"])
    cj = []
    for c in sorted(cos.values(), key=lambda c: (-len(c["episodes"]), c["name"].lower())):
        p = company_path(c["id"])
        emit(p, company_page(c, ent, pub), company_md(c, reg, ent), c["episodes"][0][0]["date"])
        cj.append({"id": c["id"], "name": c["name"], "kind": c["kind"], "ticker": c.get("ticker"), "lenses": c["lenses"],
                   "episodes": len(c["episodes"]), "claims": len(c["claims"]), "latest_date": c["episodes"][0][0]["date"],
                   "page": absu(p), "md": absu(md_of(p))})
    for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        if e["page"]:
            emit(e["page"], episode_page(e, ent, cos, people), episode_md(e), e["date"])
    for e in sorted(ireg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        if e["page"]:
            emit(e["page"], episode_page(e, ent, cos, people), episode_md(e), e["date"])
    cited = {s["episode_id"] for group in SUBJECTS if (advice := guide.load(published.parent, group["id"])) for tip in advice["tips"] for s in tip["sources"]}
    for eid, e in allreg.items():
        for n, part in enumerate(e.get("_parts") or []):
            write(out / file_of(part_path(e, part, "md")), part_md(e, n))
            if eid in cited:
                write(out / file_of(part_path(e, part)), passage_page(e, n))
    write(out / "issues.md", issues_md(runs))
    sm.append(("/issues.md", newest))
    for e in home_rows:  # the summaries a home-page row opens to (top_entry expand)
        if e["page"] and (e["claims"] or e.get("key_insights")):
            write(out / file_of(claims_path(e["id"]) + ".html"), claims_fragment(e))
    write(out / "episodes.md", episodes_md(reg))
    moved_pages = {}  # a merged-away copy's page, and its show's when that was the show's only episode, stay where outsiders may hold them
    for old, keep in {**merged, **social_merged}.items():
        if target := allreg.get(keep, {}).get("page"):
            moved_pages[episode_path(old)] = (target, allreg[keep]["title"] or keep)
        if old in shown_under and keep in reg and reg[keep]["show"] and not (out / file_of(show_path(shown_under[old]))).exists():
            moved_pages[show_path(shown_under[old])] = (show_path(reg[keep]["show"]), reg[keep]["show"])
    for old, (target, label) in moved_pages.items():
        write(out / file_of(old), redirect_page(target, label, md_of(old)))
        write(out / file_of(md_of(old)), doc([f"# {mt(label)}", "", f"Moved to {mlink(label, absu(md_of(target)))}."]))
    sm.append(("/episodes.md", newest))
    ej = [episode_json(e) for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True)]
    write(out / "tickers.json", dump({"base_url": BASE_URL, "tickers": tj}))
    write(out / "people.json", dump({"base_url": BASE_URL, "people": pj}))
    write(out / "episodes.json", dump({"base_url": BASE_URL, "episodes": ej, "merged": merged}))
    social_json = [{**episode_json(e), "style": "influencer"}
                   for e in sorted(ireg.values(), key=lambda e: (e["date"], e["id"]), reverse=True) if social_listed(e)]
    write(out / "social" / "episodes.json", dump({"base_url": BASE_URL, "episodes": social_json, "merged": social_merged}))
    write(out / "shows.json", dump({"base_url": BASE_URL, "shows": shows_json(reg, ent)}))
    write(out / "companies.json", dump({"base_url": BASE_URL, "companies": cj}))
    write(out / "llms.txt", llms_txt(runs, reg, pub, people, ireg, eds, adays or None))
    write(out / "llms-full.txt", llms_full(runs, reg))
    write(out / "robots.txt", robots_txt())
    sm += [("/llms.txt", newest), ("/llms-full.txt", newest)]
    write(out / "sitemap.xml", sitemap_xml(sm))
    return {"runs": len(runs), "tickers": len(pub), "claims": len(all_claims), "people": len(people), "episodes": len(reg),
            "social": len(ireg)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="sigma site", description="build the static website from published/")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--published", default=str(data_root() / "published"))
    ap.add_argument("--base-url", default=os.environ.get("SIGMA_BASE_URL") or None,
                    help="public origin used in absolute URLs (env SIGMA_BASE_URL; default: base_url in site.json)")
    args = ap.parse_args(argv)
    s = build(Path(args.published), Path(args.out), args.base_url)
    print(f"[site] built {s['runs']} runs, {s['tickers']} tickers, {s['people']} people, {s['episodes']} episodes, "
          f"{s['claims']} claims into {args.out}")


if __name__ == "__main__":
    main()
