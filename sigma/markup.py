"""Text primitives every page writer shares: HTML escaping, Markdown escaping and links, dates and timestamps as readers see
them, and where a page path lands on disk. No site state lives here."""
from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path
from urllib.parse import unquote


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
COMMON = set("""the myself almost would’ve about actually after again all also always and another any anybody anything are aren around back because been before being best better
both but came can cannot come comes coming could couldn day days did didn different does doesn doing don done down each else even ever every everybody
everyone everything exactly feel few find first for from gave get gets getting give given goes going gonna good got gotta great had hand hard has have haven having he
hear her here hers him his how however i’m into isn it’s its just keep kind kinda knew know knows last least less let like little long look looking looks lot lots made make
makes making many may maybe mean means might more most much must need needs never new next nice nobody not nothing now of off okay old one ones only onto or other others our
out over own part people person place point pretty probably put question quite really right said same saw say saying says see seen she should show shouldn side since some somebody someone
something sometimes sort speaker start still stuff such sure take takes taking talk talked talking tell than thank thanks that that's their them themselves then there these they thing things think
thinking this those though thought three through time times today together told too took totally toward trying try turn two under until use used using very wanna want wanted wants was wasn way ways
week weeks well went were weren what whatever when where whether which while who whole whose why will with within without won wonder work works would wouldn wow year years yeah yep yes yet you your
yours yourself you’re you’ll you’ve don’t that’s we’re i’ve they’re there’s let’s can’t didn’t doesn’t isn’t won’t wasn’t i’ll i’d what’s he’s she’s we’ve we’ll couldn’t wouldn’t aren’t""".replace("’", "'").split())


def esc(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def safe_url(u) -> str:
    u = str(u or "").strip()
    return u if re.match(r"^https?://", u, re.I) else ""


def fmt_ts(sec) -> str:
    if not isinstance(sec, int) or sec < 0:
        return ""
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def human_date(iso: str, weekday: bool = False) -> str:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso or "")
    out = f"{MONTHS[d.month - 1]} {d.day}, {d.year}"
    return f"{DAYS[d.weekday()]}, {out}" if weekday else out


def md_of(path: str) -> str:
    """Markdown twin of an HTML page path."""
    if path == "/":
        return "/index.md"
    if path.endswith("/"):
        return path[:-1] + ".md"
    return re.sub(r"\.html$", ".md", path)


def file_of(path: str) -> str:
    p = unquote(path.lstrip("/"))
    return p + "index.html" if (not p or p.endswith("/")) else p


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def mt(s) -> str:
    return re.sub(r"<(?=[A-Za-z/!?])", "\\\\<", " ".join(str(s if s is not None else "").split()))  # inert even if rendered


def ml(s) -> str:
    return mt(s).replace("[", "\\[").replace("]", "\\]")


def murl(u) -> str:
    return safe_url(u).replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def mlink(label, url) -> str:
    u = murl(url)
    return f"[{ml(label)}]({u})" if u else ml(label)


def doc(lines: list[str]) -> str:
    return "\n".join(lines).rstrip() + "\n"


def write(p: Path, s: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(s, encoding="utf-8")
