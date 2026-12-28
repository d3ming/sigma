"""The published collection: every episode, claim, person, company and passage, before anything is rendered.

The site (sigma.site) and the local library folder (sigma.library_map) read it from here, so both show the same episodes."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from . import entities as ents
from . import guide, passages, same, transcript_publication, voices
from .catalog import (build_episodes, claim_date, claim_ts, enrich, is_private, load_runs, merge_same_episodes, person_slug, public_tickers,
                      replace_editorial, uniq_claims)
from .creators import norm_show
from .library import video_clock
from .links import yt_id
from .paths import data_root


def show_styles(path: Path) -> dict[str, str]:
    """{show name or alias: its style in sources.yaml today}. A show's current style decides where all of its episodes appear,
    so changing it moves past episodes too. A show not listed keeps the kind it was scored as."""
    if not path.exists():
        return {}
    from .config import load_sources

    return {norm_show(n): s.style for s in load_sources(path)[0] for n in [s.name, *s.aliases]}


def collect_tickers(runs: list[dict]) -> tuple[dict, dict]:
    pub: dict[str, list[dict]] = {}
    priv: dict[str, list[dict]] = {}
    for r in runs:
        for c in r["claims"]:
            for t in set(x for x in c.get("tickers") or [] if isinstance(x, str) and x):
                (priv if is_private(t) else pub).setdefault(t[8:] if is_private(t) else t, []).append(c)
    return {k: uniq_claims(v) for k, v in pub.items()}, {k: uniq_claims(v) for k, v in priv.items()}


def collect_shows(reg: dict) -> dict[str, list[dict]]:
    """show name -> its episodes with claims, newest first."""
    by: dict[str, list[dict]] = {}
    for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        if e["claims"] and e["show"]:
            by.setdefault(e["show"], []).append(e)
    return by


def newest_first(claims: list[dict]) -> list[dict]:
    claims = sorted(claims, key=claim_ts)
    return sorted(claims, key=lambda c: (claim_date(c), c.get("episode_id") or ""), reverse=True)


def annotate(reg: dict, ent: ents.Entities) -> dict:
    """Add to each episode its show's topics, the companies it is about, the people who spoke, and its lenses.
    An episode is about a company when two claims name it, its title does, or a named speaker is affiliated with it.
    Returns company id -> {name, kind, ticker} for every company found, curated or not."""
    info: dict[str, dict] = {}
    for e in reg.values():
        cl = e["claims"]
        topics = e["topics"] if "topics" in e else ent.show_topics.get(person_slug(e["show"] or ""), [])
        count: Counter = Counter()
        copy_count: Counter = Counter()
        by_co: dict[str, list[dict]] = {}
        guests: set[str] = set()
        people: dict[str, dict] = {}
        for c in cl + e["_copy_claims"]:
            for t in {x for x in c.get("tickers") or [] if isinstance(x, str) and x}:
                cid, name, curated = ents.resolve_ticker(ent, t)
                (copy_count if c.get("_restated") else count)[cid] += 1
                by_co.setdefault(cid, []).append(c)
                if cid not in info:
                    cur = ent.companies.get(cid) or {}
                    info[cid] = {"name": name, "kind": cur.get("kind") or ("private" if is_private(t) else "public"),
                                 "ticker": cur.get("ticker") or (None if is_private(t) else t), "topics": cur.get("topics") or [],
                                 "curated": curated}
            if c.get("person") and not c.get("_restated"):
                ps = c["_person_slug"]
                p = people.setdefault(ps, {"name": c["person"], "slug": ps, "company": "", "role": ""})
                aff = ents.affiliation(ent, ps)
                if aff:
                    p["company"], p["role"] = aff
                    count[aff[0]] += 1
                    guests.add(aff[0])
                elif c.get("role") and not p["role"]:
                    p["role"] = c["role"]
        count |= copy_count
        hits = set(ents.title_hits(ent, e.get("title") or ""))
        for cid in guests | hits:
            if cid not in info:
                cur = ent.companies[cid]
                info[cid] = {"name": cur.get("name") or cid, "kind": cur.get("kind") or "private", "ticker": cur.get("ticker"),
                             "topics": cur.get("topics") or [], "curated": True}
        edges = {cid for cid, n in count.items() if n >= 2} | hits | guests
        e["topics"] = topics
        e["edges"] = {cid: {"claims": count[cid], "guest": cid in guests, "title": cid in hits} for cid in sorted(edges)}
        e["_co_claims"] = {cid: by_co.get(cid, []) for cid in edges}
        e["people"] = list(people.values())
        public = sum(1 for c in cl if public_tickers(c))
        roles = [x for x in [e.get("title")] + [c.get("role") for c in cl] + [q["role"] for q in people.values()] if x]
        e["lenses"] = ents.lenses_of(ent, topics, list(edges), public, roles)
    return info


def run_subject(r: dict, reg: dict) -> dict | None:
    """The unrated subject a run belongs to: every episode it holds is on one."""
    found = [reg[eid].get("_subject") if eid in reg else None for eid in r["meta"]]
    return found[0] if found and all(found) else None


def apply_subjects(reg: dict, runs: list[dict], ent: ents.Entities) -> None:
    """Take an episode on an unrated subject out of the investing view: no score, no line on why it earned one, no company or lens.
    entities.json decides which subjects those are (sigma.entities.subject); the reader's own files stay as they were."""
    for e in reg.values():
        if group := ents.unrated_subject(ent, e["topics"]):
            e.update(_subject=group, score=None, reason=None, edges={}, _co_claims={}, lenses=[])
    unrated = {eid for eid, e in reg.items() if e.get("_subject")}
    for r in runs:
        r["_subject"] = run_subject(r, reg)
        for x in r["episodes"]:
            if x["id"] in unrated:
                x["score"] = None
        for c in r["claims"]:
            if c.get("episode_id") in unrated:
                for field in ("score", "novelty", "verifiable"):
                    c.pop(field, None)


def build_companies(reg: dict, info: dict) -> dict:
    """company id -> {id, name, kind, ticker, topics, episodes: [(episode, edge)], claims, people, lenses}."""
    cos: dict[str, dict] = {}
    for e in sorted(reg.values(), key=lambda e: (e["date"], e["id"]), reverse=True):
        for cid, ed in e.get("edges", {}).items():
            c = cos.setdefault(cid, {"id": cid, **info[cid], "episodes": [], "claims": [], "people": {}, "lenses": set()})
            c["episodes"].append((e, ed))
            c["claims"] += e["_co_claims"].get(cid, [])
            c["lenses"] |= set(e["lenses"])
            for p in e["people"]:
                if p["company"] == cid:
                    c["people"][p["slug"]] = p
    for c in cos.values():
        c["claims"] = newest_first(uniq_claims(c["claims"]))
        c["lenses"] = sorted(c["lenses"])
    return cos


def subject_episodes(group: dict, reg: dict) -> list[dict]:
    """Every episode page tagged with one of the group's topics, newest first. One whose first topic is a rated subject is listed too, and keeps its rating and place elsewhere."""
    return sorted((e for e in reg.values() if e["page"] and set(e["topics"]) & set(group["topics"])),
                  key=lambda e: (e["date"], e["id"]), reverse=True)


def collect(published: Path, ent: ents.Entities, base_url: str) -> SimpleNamespace:
    """Every published episode, claim, person and company as the site shows them.
    A show now marked Social leaves Deep everywhere, back to its first episode; its Social score lists it. An episode the owner sent stays in Deep."""
    runs = load_runs(published)
    copies = same.load(published.parent)
    shown_under = {c.get("episode_id"): c["show"] for r in runs for c in r["claims"] if c.get("show")}
    merged = merge_same_episodes(runs, copies)
    social_merged = merge_same_episodes([r["influencer"] for r in runs], copies)
    people = enrich(runs, base_url)
    reg = build_episodes(runs)
    iruns = [r["influencer"] for r in runs if r["influencer"]["scored"]]
    enrich(iruns, base_url)
    social = build_episodes(iruns)
    for eid, pick in social.items():
        if eid not in reg or not pick.get("user_pick"):
            continue
        episode = reg[eid]
        episode.update(user_pick=True, page=pick["page"], runs=list(dict.fromkeys(episode["runs"] + pick["runs"])))
        if pick.get("key_insights"):
            replace_editorial(episode, pick)
    style = show_styles(data_root() / "sources.yaml")
    moved = {k: reg.pop(k) for k in [k for k, e in reg.items() if style.get(norm_show(e.get("show"))) == "influencer" and not e.get("user_pick")]}
    pub = collect_tickers(runs)[0]
    shows = collect_shows(reg)
    ent.lenses = {key: value for key, value in ent.lenses.items() if key == "signals"}
    info = annotate(reg, ent)
    apply_subjects(reg, runs, ent)
    subjects = [g for g in ent.groups if not g["rated"] and subject_episodes(g, reg)]
    cos = build_companies(reg, info)
    ireg = {k: v for k, v in social.items() if isinstance(v["score"], int) and k not in reg
            and (v.get("user_pick") or style.get(norm_show(v.get("show"))) != "interview")}
    if unscored := [e["title"][:60] for k, e in moved.items() if k not in ireg]:
        print(f"[site] warning: {len(unscored)} episodes of shows now marked Social have no Social score and are listed nowhere: "
              + "; ".join(unscored[:5]))
    if nolink := [e["title"][:60] for e in ireg.values() if not e.get("youtube_url")]:
        print(f"[site] warning: {len(nolink)} Social episodes have no YouTube link (run `sigma show-links --ytsearch` on a Mac): "
              + "; ".join(nolink[:5]))
    for e in ireg.values():
        e.update(influencer=True, topics=[], edges={}, lenses=[], people=[], _show_path="")
    ipub = collect_tickers([{"claims": [c for c in r["claims"] if c.get("episode_id") in ireg]} for r in iruns])[0]
    allreg = {**reg, **ireg}
    return SimpleNamespace(runs=runs, merged=merged, social_merged=social_merged, shown_under=shown_under, people=people, reg=reg, iruns=iruns,
                           pub=pub, ipub=ipub, shows=shows, subjects=subjects, cos=cos, ireg=ireg, allreg=allreg)


def hosted_transcripts(root: Path, found: SimpleNamespace) -> dict[str, tuple[str, str]]:
    """{episode id: (content hash, transcript)} for every published episode whose transcript may be public. Nothing else decides that."""
    out = {}
    withheld = transcript_publication.withheld(root)
    for aliases in (found.merged, found.social_merged):
        for alias, canonical in aliases.items():
            if alias in withheld or canonical in withheld:
                withheld.update((alias, canonical))
    for eid, episode in found.allreg.items():
        if eid in withheld or not episode["page"] or not (source := episode.get("_hosted_source")):
            continue
        run, source_id = source
        if source_id not in withheld and (resolved := transcript_publication.read(root, run, source_id)):
            out[eid] = resolved
    return out


def add_passages(root: Path, found: SimpleNamespace, texts: dict[str, str]) -> None:
    """Cut each episode's transcript into parts and attach its canonical voice map (falling back to checked attributions only
    for runs that have no voices.json yet)."""
    advice = [g for group in found.subjects if (g := guide.load(root, group["id"]))]
    joined = {*found.merged.values(), *found.social_merged.values()}
    listed: dict[str, dict] = {}
    run_voices: dict[str, dict[str, dict]] = {}
    for eid, text in texts.items():
        e = found.allreg[eid]
        run, source_id = e["_hosted_source"]
        if run not in run_voices:
            pub_v = voices.load(root / "published" / run, check=False)
            run_voices[run] = pub_v or voices.load(root / "runs" / run, check=False)
        voice_entry = run_voices[run].get(source_id) or run_voices[run].get(eid)
        turns = voices.apply_diarization(passages.turns_of(text), voice_entry)
        if run not in listed:
            listed[run] = {row["episode_id"]: row for row in json.loads((root / "published" / run / "episodes.json").read_text(encoding="utf-8"))}
        row = listed[run].get(source_id, {})
        own = [c for c in e["claims"] if eid not in joined or c.get("run") == run]
        tips = [s for g in advice for tip in g["tips"] for s in tip["sources"] if s["episode_id"] == eid]
        e["_parts"] = passages.cut(turns, e.get("dense_summary") or [])
        e["_voice_map"] = voice_entry
        e["_voices"] = voice_entry if voice_entry else passages.names_of(turns, passages.evidence_of(e.get("key_insights") or [], own, tips), e.get("context") or "")
        e["_clock"] = video_clock({**row, "youtube_id": row.get("youtube_id") or yt_id(row.get("youtube_url")), "youtube_clock": e.get("youtube_clock") or row.get("youtube_clock")})
        e["_heard_in"] = row.get("transcript_source")
        e["_own_claims"] = own
