"""The published-data model: published/<run>/ read into runs, claims enriched with people and page addresses, the feed and
YouTube copies of one episode merged, and the episode registry the site, coverage, sources and entities all read. It renders
nothing; sigma.site turns it into pages."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import quote

from . import claimdedupe, clock
from .creators import norm_show
from .library import run_date
from .links import is_episode_link, yt_id
from .manifest import kind as run_kind
from .markup import safe_url
from .publication_policy import EDITOR_FIELDS, MIN_SCORE
from .transcripts import WHISPER_MINUTES


def slug(sym: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", sym)


def is_private(t: str) -> bool:
    return t.startswith("private:")


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_jsonl(p: Path) -> list[dict]:
    rows = []
    try:
        for line in p.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    rows.append(r)
    except OSError:
        pass
    return rows


LINK_FIELDS = ("youtube_url", "apple_url", "spotify_url", "spotify_kind")


def link_fields(meta: dict, claims: list[dict] | None = None) -> dict:
    """Listen links of an episode: episodes.json first, a YouTube link carried by its claims as the fallback."""
    out = {k: meta.get(k) for k in LINK_FIELDS if meta.get(k)}
    if not out.get("youtube_url"):
        out["youtube_url"] = next((c["youtube_url"] for c in claims or [] if c.get("youtube_url")), None)
    return {k: v for k, v in out.items() if v}


def load_themes(d: Path) -> dict | None:
    """published/<run>/themes.json (the resolved file themes.py writes), or None when absent or unusable."""
    t = read_json(d / "themes.json")
    items = [x for x in t.get("themes") or [] if isinstance(x, dict) and x.get("title")] if isinstance(t, dict) else []
    return {**t, "themes": items} if items else None


def scored_here(e: dict, run: str) -> bool:
    """A score this run made, not one it reused (scored_in names another run): a reused score is shown with the run that made it."""
    return e.get("scored_in") in (None, run)


def load_run(d: Path) -> dict | None:
    name = d.name
    ranked = read_json(d / "ranked.json")
    report = read_json(d / "report.json")
    scores = read_json(d / "scores.json")  # a daily run: every episode it scored, not only the picks
    if not isinstance(ranked, dict):
        ranked = None
    if not isinstance(report, dict):
        report = None
    meta = {m.get("episode_id"): m for m in (read_json(d / "episodes.json", []) or []) if isinstance(m, dict)}
    for eid, row in meta.items():
        if row.get("has_transcript"):
            row["_transcript_id"] = eid
    # Influencer episodes (creators who pick stocks) are scored apart, in scores-influencer.json. Everything about them is
    # split off here, so no interview ranking, show, company, person or count below can see one.
    iscores = read_json(d / "scores-influencer.json")
    iep = [e for e in (iscores.get("episodes") if isinstance(iscores, dict) else None) or [] if isinstance(e, dict) and e.get("episode_id")]
    iids = {e["episode_id"] for e in iep} | {k for k, m in meta.items() if m.get("style") == "influencer"}
    imeta = {k: v for k, v in meta.items() if k in iids}
    meta = {k: v for k, v in meta.items() if k not in iids}
    claims = [c for c in read_jsonl(d / "claims.jsonl") if c.get("episode_id") not in iids]
    if not (ranked or report or claims or iep):
        return None
    title = (ranked or {}).get("title")  # a one-off issue: a chosen set of episodes, titled instead of dated
    manifest_path = d.parent.parent / "runs" / name / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    kind = run_kind(manifest, manifest_path)
    date_ = run_date(name, manifest, ranked, report)
    by_ep: dict[str, list[dict]] = {}
    for c in claims:
        by_ep.setdefault(c.get("episode_id", ""), []).append(c)
    eps = []
    if ranked:
        for i, e in enumerate(ranked.get("episodes") or [], 1):
            eid = e.get("episode_id", "")
            cl = by_ep.get(eid) or [{"speaker": c.get("speaker"), "timestamp": c.get("timestamp"), "text": c.get("claim"),
                                      "tickers": c.get("ticker") or [], "novelty": c.get("novelty"),
                                      "verifiable": c.get("verifiable"), "link": ""} for c in e.get("claims") or []]
            m = meta.get(eid, {})
            eps.append({"id": eid, "rank": e.get("rank") or i, "score": e.get("score"), "title": e.get("title"),
                        "show": e.get("source") or m.get("source"), "published": e.get("published"),
                        "reason": None, "url": e.get("url"), "claims": cl, **link_fields(m, cl),
                        "transcript_url": (by_ep.get(eid) or [{}])[0].get("transcript_url") or e.get("transcript_url")})
    else:
        titles = {e.get("episode_id"): e for e in (report or {}).get("essential") or []}
        order = [e.get("episode_id") for e in (report or {}).get("episodes") or []] or list(by_ep)
        for i, eid in enumerate(order, 1):
            cl = by_ep.get(eid, [])
            first = cl[0] if cl else {}
            m = meta.get(eid, {})
            rep = next((e for e in (report or {}).get("episodes") or [] if e.get("episode_id") == eid), {})
            eps.append({"id": eid, "rank": i, "score": first.get("score"),
                        "title": first.get("title") or m.get("title") or rep.get("headline"),
                        "show": first.get("show") or m.get("show") or m.get("source") or titles.get(eid, {}).get("show"),
                        "published": first.get("published") or m.get("published"),
                        "reason": rep.get("headline") if first.get("title") else None,
                        "url": first.get("url") or rep.get("url") or m.get("url"), "claims": cl, **link_fields(m, cl),
                        "transcript_url": first.get("transcript_url") or rep.get("transcript_url")})
    scored = [e for e in ((ranked or (scores if isinstance(scores, dict) else None) or {}).get("episodes") or [])
              if isinstance(e, dict) and isinstance(e.get("score"), int) and scored_here(e, name)]
    own = [e for e in iep if scored_here(e, name)]
    influencer = {"name": name, "meta": imeta, "rubric": iscores.get("rubric") or 1 if isinstance(iscores, dict) else 1,
                  "scored": [e for e in own if isinstance(e.get("score"), int)],
                  "claims": [{"episode_id": e["episode_id"], "title": e.get("title"), "show": e.get("source"), "published": e.get("published"),
                              "url": e.get("url"), "run": name, "speaker": c.get("speaker"), "timestamp": c.get("timestamp"),
                              "text": c.get("claim"), "tickers": [t for t in c.get("ticker") or [] if isinstance(t, str) and t],
                              "novelty": c.get("novelty"), "verifiable": c.get("verifiable"), "link": ""}
                             for e in own for c in e.get("claims") or [] if isinstance(c, dict) and c.get("claim")]}
    return {"name": name, "kind": kind, "title": title, "date": date_, "until": (manifest.get("window") or {}).get("until"), "episodes": eps, "claims": claims, "dir": d, "meta": meta,
            "influencer": influencer, "themes": load_themes(d) if ranked else None, "scored": scored,
            "rubric": (ranked or (scores if isinstance(scores, dict) else None) or {}).get("rubric") or 1}


def load_runs(published: Path) -> list[dict]:
    runs = [r for d in sorted(published.iterdir()) if d.is_dir() and not d.name.startswith(".") and (r := load_run(d))] if published.is_dir() else []
    runs.sort(key=lambda r: (r["date"], r["name"]), reverse=True)
    return runs


def evidence_of(t: dict) -> list[dict]:
    return [x for x in t.get("evidence") or [] if isinstance(x, dict)]


def social_listed(e: dict) -> bool:
    """A Social episode is listed (home feed, /social/episodes.json, the coverage guard) when its score meets the feed floor."""
    return isinstance(e.get("score"), int) and e["score"] >= MIN_SCORE


def ticker_path(sym: str, ext: str = "html") -> str:
    return f"/tickers/{quote(slug(sym))}.{ext}"


def person_path(pslug: str, ext: str = "html") -> str:
    return f"/people/{quote(pslug)}.{ext}"


def episode_path(eid: str, ext: str = "html") -> str:
    return f"/episodes/{quote(slug(eid))}.{ext}"


GENERIC = {"host", "guest", "unknown", "anchor", "analyst", "panelist", "speaker", "narrator", "moderator", "interviewer",
           "reporter", "journalist", "partner", "unclear", "co-host", "cohost", "unnamed", "other"}
ROLE_TOKENS = {"ceo", "cto", "cfo", "coo", "cio", "cso", "president", "chairman", "founder", "partner", "analyst",
               "economist", "director", "vp", "professor", "engineer", "journalist", "investor"}
ROLE_BASES = {"host", "guest", "co-host", "cohost", "panelist", "speaker", "moderator", "interviewer", "guest host"}
PARTICLES = {"van", "von", "de", "der", "da", "di", "del", "la", "le", "bin", "al", "el", "ter", "den", "du"}
_NAME_WORD = re.compile(r"^(?:[A-Z][A-Za-z'’-]*[a-z]|[A-Z]\.|[A-Z][a-z]+\.)$")


def looks_like_name(s: str) -> bool:
    words = s.split()
    if not 2 <= len(words) <= 5 or not _NAME_WORD.match(words[0]):
        return False
    for w in words:
        if w.lower() in GENERIC or not (_NAME_WORD.match(w) or w in PARTICLES or w in ("II", "III", "Jr.", "Sr.")):
            return False
    return True


def parse_speaker(speaker) -> tuple:
    """'Andy Jassy (Amazon CEO)' -> ('Andy Jassy', 'Amazon CEO'); generic or unclear speakers -> (None, role-or-None)."""
    s = " ".join(str(speaker or "").split())
    if not s:
        return None, None
    m = re.match(r"^(.*?)\s*\((.*)\)\s*$", s)
    base, inner = (m.group(1).strip(), m.group(2).strip()) if m else (s, "")
    if looks_like_name(base):
        return base, inner or None
    if not inner or " or " in inner or "unclear" in inner.lower():
        return None, s
    part = inner.split(",")[0].strip()
    if base.lower() in ROLE_BASES and looks_like_name(part):  # "analyst (New Street Research)" is a firm, not a person
        rest = ", ".join(x.strip() for x in inner.split(",")[1:] if x.strip())
        return part, ", ".join(x for x in [base, rest] if x) or None
    toks = inner.split()
    k = len(toks)
    while k > 0 and (_NAME_WORD.match(toks[k - 1]) or toks[k - 1] in PARTICLES) and toks[k - 1].lower() not in GENERIC:
        k -= 1
    if len(toks) - k >= 2 and k > 0 and toks[k - 1].lower().strip(",") in ROLE_TOKENS:
        name = " ".join(toks[k:])
        if looks_like_name(name):
            return name, ", ".join(x for x in [base, " ".join(toks[:k])] if x)
    return None, s


def person_slug(name: str) -> str:
    a = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", a).strip("-")


def claim_date(c: dict) -> str:
    return str(c.get("date") or c.get("published") or "")[:10]


def claim_ts(c: dict) -> int:
    t = c.get("timestamp")
    return t if isinstance(t, int) else 10 ** 9


def uniq_claims(claims: list[dict]) -> list[dict]:
    """Drop repeats of the same moment (a daily pick and the weekly ranking can both carry it); keeps the first seen."""
    seen, out = set(), []
    for c in claims:
        k = (c.get("episode_id"), c.get("timestamp"), c.get("text"))
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def ts_link(url: str, ts) -> str:
    """Deep link to a moment: a YouTube watch URL gets &t=<s>s; anything else stays as it is."""
    return f"{url}&t={ts}s" if isinstance(ts, int) and "youtube.com/watch" in url else url


def public_tickers(c: dict) -> list[str]:
    seen = []
    for t in c.get("tickers") or []:
        if isinstance(t, str) and t and not is_private(t) and t not in seen:
            seen.append(t)
    return seen


def episode_link(row: dict) -> str:
    """The first link in an episode or claim row that opens the episode itself; "" when it holds none."""
    return next((u for k in ("youtube_url", "url", "apple_url", "spotify_url") if is_episode_link(u := safe_url(row.get(k)))), "")


def link_claims(runs: list[dict]) -> None:
    """Point every claim and theme evidence item at its own episode (in place). A link that already opens one is kept. An empty
    link, a homepage, or a page several episodes give as their own (a show page) is replaced from the claim's row, else from the
    newest run that knows a link for the same episode id. The replacement carries no time: nothing here shows that the other
    recording lines up with the transcript. A homepage with no replacement becomes None."""
    known: dict[str, str] = {}
    users: dict[str, set] = {}
    for r in runs:
        for eid, row in [*r["meta"].items(), *((c.get("episode_id"), c) for c in r["claims"])]:
            if (url := safe_url(row.get("url"))) and not yt_id(url):
                users.setdefault(url.rstrip("/"), set()).add(eid)
    shared = {url for url, eids in users.items() if len(eids) > 1}

    def own(row: dict) -> str:
        return episode_link({**row, "url": None} if safe_url(row.get("url")).rstrip("/") in shared else row)

    for r in runs:
        for eid, m in r["meta"].items():
            if link := own(m):
                known.setdefault(eid, link)
    for r in runs:
        for c in [*r["claims"], *(ev for t in (r.get("themes") or {}).get("themes", []) for ev in evidence_of(t))]:
            link = c.get("link")
            opens = is_episode_link(safe_url(link))
            if not opens or link.rstrip("/") in shared:
                c["link"] = own(c) or known.get(c.get("episode_id")) or (link if opens else None)


def enrich(runs: list[dict], base_url: str) -> dict:
    """Add stable id, person, role and absolute page URLs (on base_url) to every claim (in place). Returns slug -> person info."""
    base = base_url.rstrip("/")
    people: dict[str, dict] = {}
    for r in runs:
        count: dict[str, int] = {}
        for c in r["claims"]:
            eid = c.get("episode_id") or ""
            count[eid] = count.get(eid, 0) + 1
            c.setdefault("run", r["name"])
            c["id"] = f"{r['name']}:{eid}:{count[eid]}"
            name, role = parse_speaker(c.get("speaker"))
            ps = person_slug(name) if name else ""
            c["person"] = name if ps else None
            c["role"] = role
            c["episode_page"] = base + episode_path(eid) if eid else None
            c["person_page"] = base + person_path(ps) if ps else None
            c["ticker_pages"] = {t: base + ticker_path(t) for t in public_tickers(c)}
            m = r["meta"].get(eid) or {}
            if m.get("youtube_url") and not c.get("youtube_url"):  # a video found after the claim was written
                c["youtube_url"] = m["youtube_url"]
                c["link"] = ts_link(m["youtube_url"], c.get("timestamp"))
            for k in ("apple_url", "spotify_url", "spotify_kind"):
                if m.get(k) and not c.get(k):
                    c[k] = m[k]
            c["_ep_path"] = episode_path(eid) if eid else ""
            c["_person_slug"] = ps
    link_claims(runs)
    for r in runs:
        for c in uniq_claims(r["claims"]):
            if c["_person_slug"]:
                p = people.setdefault(c["_person_slug"], {"slug": c["_person_slug"], "names": Counter(), "roles": Counter(),
                                                          "claims": []})
                p["names"][c["person"]] += 1
                if c.get("role"):
                    p["roles"][c["role"]] += 1
                p["claims"].append(c)
    for p in people.values():
        p["claims"] = uniq_claims(p["claims"])
        p["name"] = p["names"].most_common(1)[0][0]
    return people


EDITOR_PROJECTION = (*EDITOR_FIELDS, "_editor_youtube_url", "_hosted_source")
CLAIM_IDENTITY = ("title", "show", "published", "url", "youtube_url", "transcript_url")


def one_release(a: dict, b: dict) -> bool:
    """Two episode records ({show, published}) can be one release: the same show, published within a day of each other. The five
    feed/YouTube pairs seen live (2026-11-07) were minutes apart; one show's next part comes days later."""
    try:
        apart = abs(date.fromisoformat(str(a.get("published"))[:10]) - date.fromisoformat(str(b.get("published"))[:10])).days
    except ValueError:
        return False
    return bool(norm_show(a.get("show"))) and norm_show(a.get("show")) == norm_show(b.get("show")) and apart <= 1


def merge_same_episodes(runs: list[dict]) -> dict[str, str]:
    """{merged-away id: kept id}; every run is rewritten to the kept id, so nothing downstream sees the other one. `runs` is one
    registry's: the issues for Deep, or their `influencer` parts for Social, which never share an episode.
    An episode is ingested twice when its podcast feed entry (rss:...) and its YouTube upload (yt:...) both arrive. They are one
    episode when the feed copy's youtube_url (its meta's, or a claim's) is the yt: copy's video and one_release agrees. Two feed
    copies of one video (a show's full recording and its cut) pair the same way. Pairs do not chain: an id that would pair with two
    others pairs with neither.
    The kept copy has the most claims, then the larger editor write-up, then the feed id, then the longer whisper transcript. It
    takes the other's links and issues. A Pick keeps its own editorial and source regardless of which ID owns the claims.
    The other's claims still reach the people and ticker pages, but the episode lists only the kept copy's (_restated): the two
    copies word the same moments differently, and a write-up's timestamps belong to one transcript."""
    info: dict[str, dict] = {}

    def row(eid):
        return info.setdefault(eid, {"videos": set(), "claims": [], "insights": 0, "minutes": 0, "scored": False, "fields": set(), "release": {}})

    def release(eid, show, published):
        rel = row(eid)["release"]
        for k, v in (("show", show), ("published", published)):
            if v and not rel.get(k):
                rel[k] = v

    for r in runs:
        for c in r["claims"]:
            if eid := c.get("episode_id"):
                row(eid)["claims"].append(c)
                row(eid)["videos"].add(yt_id(c.get("youtube_url")))
                row(eid)["fields"] |= {k for k in CLAIM_IDENTITY if c.get(k)} | ({"published"} if c.get("date") else set())
        for eid, m in r["meta"].items():
            if eid:
                release(eid, m.get("show") or m.get("source"), m.get("published"))
                row(eid)["videos"].add(yt_id(m.get("youtube_url")))
                row(eid)["insights"] = max(row(eid)["insights"], len(m.get("key_insights") or []))
                if label := WHISPER_MINUTES.match(m.get("transcript_source") or ""):
                    row(eid)["minutes"] = max(row(eid)["minutes"], int(label.group(1)))
                row(eid)["fields"] |= {k for k, v in m.items() if v}
        for x in r["scored"]:
            row(x["episode_id"])["scored"] = True
            release(x["episode_id"], x.get("source") or x.get("show"), x.get("published"))
    for r in runs:
        for c in r["claims"]:
            if eid := c.get("episode_id"):
                release(eid, c.get("show"), c.get("published") or c.get("date"))
    pairs, refused = [], []
    feeds: dict[str, list[str]] = {}
    for eid, x in sorted(info.items()):
        for v in x["videos"] - {None} if not eid.startswith("yt:") else ():
            feeds.setdefault(v, []).append(eid)
    for eid, x in info.items():
        for v in sorted(x["videos"] - {None}) if not eid.startswith("yt:") else ():
            for mirror in [f"yt:{v}", *(f for f in feeds[v] if f > eid)]:
                if mirror in info and (eid, mirror) not in pairs + refused:
                    (pairs if one_release(x["release"], info[mirror]["release"]) else refused).append((eid, mirror))
    count = Counter(i for pair in pairs for i in pair)
    refused += [p for p in pairs if count[p[0]] > 1 or count[p[1]] > 1]
    if refused:
        print(f"[site] warning: {len(refused)} episode pairs name one video but are not merged (different show or date, or more "
              "than one candidate): " + "; ".join(f"{a} / {b}" for a, b in refused[:5]))
    alias: dict[str, str] = {}
    for g in [set(p) for p in pairs if count[p[0]] == 1 and count[p[1]] == 1]:
        keep = max(sorted(g), key=lambda i: (len(uniq_claims(info[i]["claims"])), info[i]["insights"], not i.startswith("yt:"),
                                                  info[i]["minutes"]))
        alias.update({i: keep for i in g if i != keep})
    for r in runs:
        for c in r["claims"]:
            if keep := alias.get(c.get("episode_id")):
                c["_restated"] = bool(info[keep]["claims"])
                c["episode_id"] = keep
        for eid in [k for k in r["meta"] if k in alias]:
            m, keep = r["meta"].pop(eid), alias[eid]
            if m.get("user_pick") and m.get("key_insights"):
                r.setdefault("_pick_edits", {})[keep] = m
            own = info[keep]["fields"] | (set(EDITOR_PROJECTION) if info[keep]["insights"] else set())
            transcript_id = m.get("_transcript_id")
            m = {k: v for k, v in m.items() if k not in own and not (k == "source" and "show" in own)}
            dest = r["meta"].setdefault(keep, {})
            if m.get("key_insights"):
                dest["_transcript_id"] = transcript_id
            for k, v in {**m, "episode_id": keep}.items():
                if v and not dest.get(k):
                    dest[k] = v
        r["scored"] = [{**x, "episode_id": alias[x["episode_id"]]} if x["episode_id"] in alias else x for x in r["scored"]
                       if x["episode_id"] not in alias or not info[alias[x["episode_id"]]]["scored"]]
        eps: dict[str, dict] = {}
        for e in r.get("episodes", []):
            own = e["id"] not in alias
            e["id"] = alias.get(e["id"], e["id"])
            if kept := eps.get(e["id"]):
                if own and e["claims"] or not kept["claims"]:
                    kept["claims"] = e["claims"]
                kept.update({k: e[k] for k in LINK_FIELDS if e.get(k) and not kept.get(k)})
            else:
                eps[e["id"]] = e
        if "episodes" in r:
            r["episodes"] = list(eps.values())
        for t in (r.get("themes") or {}).get("themes", []):
            for ev in evidence_of(t):
                ev["episode_id"] = alias.get(ev.get("episode_id"), ev.get("episode_id"))
    return alias


def episode_scores(runs: list[dict]) -> dict[str, tuple[dict, int]]:
    """{episode id: (the scored record the site shows, its rubric)} from runs newest first, as load_runs orders them: the first
    score under the newest rubric. sigma.coverage expects the Social list from this same choice."""
    kept: dict[str, tuple[dict, int]] = {}
    for r in reversed(runs):
        for x in r["scored"]:
            if r["rubric"] > kept.get(x["episode_id"], ({}, 0))[1]:
                kept[x["episode_id"]] = (x, r["rubric"])
    return kept


def replace_editorial(episode: dict, edit: dict) -> None:
    for field in EDITOR_PROJECTION:
        episode.pop(field, None)
        if field in edit:
            episode[field] = edit[field]


def build_episodes(runs: list[dict]) -> dict:
    """episode_id -> info merged across issues (newest issue wins), including episodes with no claims."""
    reg: dict[str, dict] = {}
    picked_edits = set()

    def entry(eid):
        return reg.setdefault(eid, {"id": eid, "title": None, "show": None, "published": None, "url": None,
                                    "youtube_url": None, "apple_url": None, "spotify_url": None, "spotify_kind": None,
                                    "transcript_url": None, "runs": [], "claims": [],
                                    "score": None, "reason": None, "tier": None, "rubric": 0})

    def fill(e, **kw):
        for k, v in kw.items():
            if v and not e.get(k):
                e[k] = v

    for r in runs:
        for c in r["claims"]:
            eid = c.get("episode_id")
            if not eid:
                continue
            e = entry(eid)
            if r["name"] not in e["runs"]:
                e["runs"].append(r["name"])
            if c.get("_restated"):
                continue
            claim_published = c.get("published") or c.get("date")
            manifest_published = (r["meta"].get(eid) or {}).get("published")
            if manifest_published and len(str(manifest_published)) > 10 and str(manifest_published)[:10] == str(claim_published or "")[:10]:
                claim_published = manifest_published
            fill(e, title=c.get("title"), show=c.get("show"), published=claim_published, url=safe_url(c.get("url")),
                 youtube_url=safe_url(c.get("youtube_url")), transcript_url=safe_url(c.get("transcript_url")))
            e["claims"].append(c)
        for eid, m in r["meta"].items():
            if eid:
                if m.get("user_pick"):
                    entry(eid)["user_pick"] = True
                    if r["name"] not in entry(eid)["runs"]:
                        entry(eid)["runs"].append(r["name"])
                if "topics" in m and "topics" not in entry(eid):
                    entry(eid)["topics"] = m["topics"]
                episode = entry(eid)
                edit = r.get("_pick_edits", {}).get(eid, m)
                source_id = edit.get("_transcript_id")
                transcript_source = (r["name"], source_id) if source_id else None
                if edit.get("key_insights") and (not episode.get("key_insights") or
                                                (edit.get("user_pick") and eid not in picked_edits)):
                    replace_editorial(episode, edit)
                    episode["_editor_youtube_url"] = safe_url(edit.get("youtube_url"))
                    episode["_hosted_source"] = transcript_source
                    if edit.get("user_pick"):
                        picked_edits.add(eid)
                elif transcript_source and not episode.get("key_insights"):
                    episode.setdefault("_hosted_source", transcript_source)
                fill(entry(eid), title=m.get("title"), show=m.get("show") or m.get("source"), published=m.get("published"),
                     url=safe_url(m.get("url")), youtube_url=safe_url(m.get("youtube_url")), apple_url=safe_url(m.get("apple_url")),
                     spotify_url=safe_url(m.get("spotify_url")), spotify_kind=m.get("spotify_kind"),
                     image_url=safe_url(m.get("image_url")), show_image_url=safe_url(m.get("show_image_url")),
                     transcript_url=safe_url(m.get("transcript_url")),
                     speakers=m.get("speakers"), transcript_source=m.get("transcript_source"))
    for r in reversed(runs):
        for x in r["scored"]:
            fill(entry(x["episode_id"]), title=x.get("title"), show=x.get("source"), published=x.get("published"),
                 url=safe_url(x.get("url")), tier=x.get("tier"))
    for eid, (x, rubric) in episode_scores(runs).items():
        entry(eid).update(score=x["score"], reason=x.get("reason"), rubric=rubric)
    for e in reg.values():
        e["claims"] = sorted(claimdedupe.dedupe(uniq_claims(e["claims"]))[0], key=claim_ts)  # two runs can word one moment differently
        e["page"] = episode_path(e["id"]) if e["claims"] or e.get("key_insights") or e.get("user_pick") else ""
        e["date"] = clock.publication_day(e["published"] or max([claim_date(c) for c in e["claims"]] or [""]))
    return reg
