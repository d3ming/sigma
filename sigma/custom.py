"""Custom runs: search for candidate episodes (`find`), then build a run folder from the ones an agent picked (`custom-run`).

The code supplies the mechanical steps; the agent decides which candidates are worth covering and what they said.
`find` searches without creating anything; `custom-run` builds the run folder; `transcribe` and `status` then work on it as on any
run. To put the set on the site as a one-off issue, rank it like a week (`rank-prep`, readers following prompts/rank.md,
`rank-merge --week-of <issue date>`), add a "title" to ranked.json and `publish` it: the site lists it under Special issues with
that title in place of "Week of".
"""
from __future__ import annotations

import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import people as ppl
from .fetch import ReuseIndex, write_episode
from .ingest import Episode, parse_date, same_episode
from .manifest import update as update_manifest
from .paths import data_root
from .transcribe import from_rss_tag, is_fallback

REQUIRED = ("episode_id", "title", "show", "published")
MEDIA = ("episode_id", "title", "published", "url", "audio_url", "youtube_id", "duration")


def candidate(ep: Episode, finder: str, person: ppl.Person | None = None, query: str | None = None) -> dict:
    return {"episode_id": ep.id, "title": ep.title, "show": ep.source_name, "published": ep.published_at.isoformat(),
            "url": ep.url, "audio_url": ep.audio_url, "youtube_id": ep.youtube_id, "feed_url": ep.feed_url,
            "description": ep.description or "", "duration": ep.duration,
            "minutes": round(ep.duration / 60) if ep.duration else None,
            "people": [person.name] if person else [], "queries": [query] if query else [], "via": [finder],
            "role": person.role if person and person.role else None, "transcribed": None}


def merge_candidates(found: list[dict]) -> list[dict]:
    """Collapse the same episode found by several searches; a copy with audio goes first so its id and links lead."""
    out: list[dict] = []
    for c in sorted(found, key=lambda c: not c["audio_url"]):
        dup = next((o for o in out if same_episode(to_episode(o), to_episode(c))), None)
        if not dup:
            out.append(c)
            continue
        for k in ("people", "queries", "via"):
            dup[k] += [x for x in c[k] if x not in dup[k]]
        for k in ("audio_url", "youtube_id", "feed_url", "duration", "minutes", "role"):
            dup[k] = dup[k] or c[k]
        if len(c["description"]) > len(dup["description"]):
            dup["description"] = c["description"]
    return sorted(out, key=lambda c: c["published"], reverse=True)


def search(people: list[ppl.Person], queries: list[str], now: datetime, days: int, youtube: bool = True, min_minutes: int = 20,
           workers: int = 3) -> tuple[list[dict], list[str]]:
    """(deduped candidates, error strings). A failed search (rate limit, YouTube blocking this IP) is reported, not fatal."""
    jobs = []  # (label, finder name, call, person, query)
    for p in people:
        jobs.append((f"{p.name}/itunes", "itunes", lambda p=p: ppl.from_itunes(p, now, days, min_minutes=min_minutes), p, None))
        if youtube:
            jobs.append((f"{p.name}/youtube", "youtube", lambda p=p: ppl.from_youtube_search(p, now, days, limit=8, min_minutes=min_minutes), p, None))
    for q in queries:
        jobs.append((f"{q!r}/itunes", "itunes", lambda q=q: ppl.from_itunes_query(q, now, days, min_minutes=min_minutes), None, q))
        if youtube:
            jobs.append((f"{q!r}/youtube", "youtube", lambda q=q: ppl.from_youtube_query(q, now, days, limit=8, min_minutes=min_minutes), None, q))

    def run(job):
        try:
            return job[2](), None
        except Exception as exc:  # one search failing must not hide the others
            return None, exc

    with ThreadPoolExecutor(max(1, min(workers, len(jobs)))) as pool:
        results = list(pool.map(run, jobs))
    found, errors = [], []
    for (label, finder, _, person, query), (eps, exc) in zip(jobs, results):
        if exc is not None:
            errors.append(f"{label}: {type(exc).__name__}: {str(exc)[:100]}")
            continue
        found += [candidate(e, finder, person, query) for e in eps]
    return merge_candidates(found), errors


def mark_transcribed(cands: list[dict], runs: Path) -> None:
    """Set `transcribed` on candidates whose transcript already sits in a run folder under `runs`."""
    reuse = ReuseIndex(runs)
    for c in cands:
        hit = reuse.locate({"episode_id": c["episode_id"], "youtube_id": c.get("youtube_id"), "audio_url": c["audio_url"], "title": c["title"], "source": c["show"]})
        if hit:
            c["transcribed"] = {"run": hit[0].name, "file": hit[1]["file"], "source": hit[1].get("transcript_source")}


def line(c: dict) -> str:
    who = ", ".join(c["people"] + [f"'{q}'" for q in c["queries"]])
    free = f"  [transcribed in {c['transcribed']['run']}]" if c["transcribed"] else ""
    mins = f"{c['minutes']:>3} min" if c["minutes"] else "  ? min"
    return f"{c['published'][:10]}  {mins}  {c['show'][:28]} | {c['title'][:80]} | {who} | {'+'.join(c['via'])}{free}"


def load_picks(path: str | Path) -> list[dict]:
    try:
        picks = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        sys.exit(f"[custom-run] cannot read {path}: {exc}")
    if not isinstance(picks, list) or not all(isinstance(p, dict) for p in picks):
        sys.exit(f"[custom-run] {path} must be a JSON list of candidates, as `sigma find --json` prints them")
    for i, p in enumerate(picks):
        if missing := [k for k in REQUIRED if not p.get(k)]:
            sys.exit(f"[custom-run] pick {i} ({p.get('title', '?')[:50]}) is missing {', '.join(missing)}")
        if not parse_date(p["published"]):
            sys.exit(f"[custom-run] pick {i} ({p['title'][:50]}): cannot read published {p['published']!r}")
        if not (p.get("audio_url") or p.get("youtube_id")):
            sys.exit(f"[custom-run] pick {i} ({p['title'][:50]}) has neither audio_url nor youtube_id, so it cannot be transcribed")
    return picks


def from_url(url: str, runs: Path | None = None, *, user_pick: bool = True, sources: Path | None = None) -> dict:
    from . import xlinks

    resolved = xlinks.resolve(url)
    key = xlinks.classify(resolved)
    if not key or key[0] == "spotify":
        sys.exit("[custom-run] use a YouTube video or Apple podcast episode URL")
    identity = ReuseIndex(runs).identity({"episode_id": f"{'yt' if key[0] == 'youtube' else key[0]}:{key[1]}"}) if runs else None
    if identity:
        pick = {**identity, "show": identity.get("source"), "via": ["user_pick"]}
    else:
        try:
            pick = xlinks.lookup_candidate(*key, resolved)
        except xlinks.AppleLookupError as exc:
            sys.exit(f"[custom-run] {exc}")
        if key[0] == "youtube":
            xlinks.attach_podcast(pick, sources or data_root() / "sources.yaml")
    if not all(pick.get(k) for k in REQUIRED) or not parse_date(pick.get("published")):
        sys.exit("[custom-run] URL lookup did not return a title, show and publication date")
    if not (pick.get("youtube_id") or pick.get("audio_url")):
        sys.exit("[custom-run] URL has no downloadable episode audio")
    pick["user_pick"] = user_pick
    return pick


def to_episode(pick: dict) -> Episode:
    tag = f"person:{pick['people'][0]}" if pick.get("people") else f"query:{pick['queries'][0]}" if pick.get("queries") else "custom"
    return Episode(id=pick["episode_id"], source_id=tag, source_name=pick["show"], tier=pick.get("tier") or 2, title=pick["title"],
                   url=pick.get("url") or "", published_at=parse_date(pick["published"]), youtube_id=pick.get("youtube_id"),
                   audio_url=pick.get("audio_url"), feed_url=pick.get("feed_url"), description=pick.get("description") or "",
                   via="+".join(pick.get("via") or []) or "custom", duration=pick.get("duration"),
                   transcript_urls=pick.get("transcript_urls"),
                   style=pick.get("style") or "interview")


def saved_copy(ep: Episode, reuse: ReuseIndex) -> dict | None:
    """The saved row of the one episode whose listing fits ep; None when none or more than one does."""
    fits = {}
    for key, row in reuse.identities.items():
        if key == f"id:{row['episode_id']}" and row.get("source") and parse_date(row.get("published")):
            saved = to_episode({**row, "show": row["source"], "duration": row.get("duration") or row.get("media_seconds")})
            if same_episode(ep, saved):
                fits.setdefault(reuse.kept(saved.id), row)
    return reuse.identities.get(f"id:{next(iter(fits))}", next(iter(fits.values()))) if len(fits) == 1 else None


def build_run(run_dir: Path, picks: list[dict], note: str | None = None, sources: str | None = None,
              now: datetime | None = None, new: bool = False) -> dict:
    """Write one .md and one manifest row per new pick under run_dir; reuse transcripts other runs already hold.
    Rerunning adds only the picks not already there, and is safe while `transcribe` runs on the folder (the manifest is updated
    under its lock). It does not write the dedupe database (fetch's `store`), so a later daily can still pick the same episode.
    Returns {added, reused, skipped}."""
    now = now or datetime.now(timezone.utc)
    path = run_dir / "manifest.json"
    prior = json.loads(path.read_text()) if path.exists() else None
    if prior and prior.get("kind") != "custom":
        sys.exit(f"[custom-run] {run_dir} is a {prior.get('kind') or 'daily/weekly'} run, not a custom run; pick another name")
    have = [to_episode({**e, "show": e["source"]}) for e in (prior or {}).get("episodes", [])]
    run_dir.mkdir(parents=True, exist_ok=True)
    reuse = ReuseIndex(run_dir.parent, exclude=run_dir)
    tiers = None
    if sources and Path(sources).exists():
        from .config import load_sources

        tiers = load_sources(sources)[0]
    rows, skipped, reused = [], [], 0
    marked = set()
    for pick in picks:
        pick = dict(pick)
        identity = reuse.identity({**pick, "source": pick["show"]})
        if not identity and not new and (identity := saved_copy(to_episode(pick), reuse)):
            print(f"[custom-run] {pick['title'][:70]!r} is already saved as {identity['source']} | {identity['title']} "
                  f"({identity['episode_id']}). If it is a different episode, run this again with --new")
        if identity and identity["episode_id"] != pick["episode_id"]:
            pick.update({k: identity.get(k) for k in MEDIA}, show=identity["source"])
        ep = to_episode(pick)
        existing = next((h for h in have if reuse.kept(h.id) == reuse.kept(ep.id) or same_episode(ep, h)), None)
        if pick.get("user_pick"):
            marked.add(existing.id if existing else ep.id)
        if existing:
            skipped.append(pick["episode_id"])
            print(f"[custom-run] already in run: {pick['title'][:70]}")
            continue
        if tiers:
            ppl.apply_source_tiers([ep], tiers)
        hit = reuse.find({"episode_id": ep.id, "youtube_id": ep.youtube_id, "audio_url": ep.audio_url, "title": ep.title, "source": ep.source_name})
        segs, tsrc = (hit[0], hit[1]) if hit else (None, None)
        if hit:
            ep.transcript_url = hit[3]
            ep.media_seconds, ep.transcript_complete = hit[4].get("media_seconds"), hit[4].get("transcript_complete")
            reused += 1
            print(f"[custom-run] reuse transcript from {hit[2]}")
        elif ep.transcript_urls:
            used: list = []
            try:
                found = from_rss_tag(ep.transcript_urls, used)
            except (ValueError, AttributeError, TypeError) as exc:  # a malformed publisher file leaves the audio to transcribe
                found = None
                print(f"[custom-run] publisher transcript unreadable: {type(exc).__name__}")
            if found and not is_fallback(found):
                segs, tsrc, ep.transcript_url = found, "podcast:transcript", used[0]
        row = write_episode(run_dir, ep, segs, tsrc)
        # The agent chose it on purpose, so a "replay" in the title is not a reason to drop it.
        if pick.get("user_pick"):
            row["user_pick"] = True
        if pick.get("topics"):
            row["topics"] = pick["topics"]
        row.update(rerun=False, matched=(pick.get("people") or []) + (pick.get("queries") or []))
        if hit:
            row["reused_from"] = hit[2]
        rows.append(row)
        have.append(ep)

    oldest = min([h.published_at for h in have] or [now])
    entry = {"at": now.isoformat(timespec="seconds"), "added": len(rows), "reused": reused}

    def apply(m):
        ids = {e["episode_id"] for e in m.setdefault("episodes", [])}
        m["episodes"] += [r for r in rows if r["episode_id"] not in ids]
        for e in m["episodes"]:
            if e["episode_id"] in marked:
                e["user_pick"] = True
        m.setdefault("custom", []).append(entry)
        m["days"] = max(m.get("days") or 0, math.ceil((now - oldest).total_seconds() / 86400))
        if note:
            m["note"] = note

    update_manifest(path, apply, lambda: {"run_at": now.isoformat(timespec="seconds"), "days": 0, "kind": "custom",
                                          "episodes": [], "skipped_seen": []})
    return {"added": len(rows), "reused": reused, "skipped": skipped}
