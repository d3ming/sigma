"""Find recorded episodes and their source and editorial artifacts."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import library, library_map, passages, same, transcripts, voices, xlinks
from .catalog import exported_links
from .links import get_json
from .markup import fmt_ts
from .paths import data_root


PASSAGE_CHARS = 700


def published_catalog(site: str, include_people: bool) -> tuple[dict, dict, dict]:
    url = urlsplit(site)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.query or url.fragment:
        raise ValueError("--site needs an HTTP(S) site URL")
    base = site.rstrip("/")
    feed = get_json(f"{base}/episodes.json")
    rows = {row["episode_id"]: row for row in feed["episodes"]}
    names = {}
    if include_people:
        index = get_json(f"{base}/find-index.json")
        names = {row["i"]: [index["people"][slug] for slug in row["p"]] for row in index["eps"]}
    return rows, feed.get("merged", {}), names


def link_keys(eid: str, *rows: dict) -> set:
    """Every way to name an episode: its id, its page address, and the platform id inside each YouTube, Apple or Spotify link."""
    keys = {eid} | ({("youtube", eid[3:])} if eid.startswith("yt:") else set())
    for row in rows:
        for url in filter(None, (row.get(key) for key in ("url", "youtube_url", "apple_url", "spotify_url"))):
            keys |= {url, xlinks.classify(url)}
    return keys - {None}


def subject_ids(catalog: dict[str, dict], subject: str) -> set[str]:
    """The episodes filed under a subject or one of its topics, by the id entities.json gives it."""
    wanted = subject.strip().casefold()
    if not catalog:
        raise ValueError("--subject reads the local library folder; run sigma library map first")
    if not (found := {eid for eid, e in catalog.items() if wanted in e["subjects"]}):
        raise ValueError(f"no episode is filed under {subject!r}; subjects: {', '.join(sorted({s for e in catalog.values() for s in e['subjects']}))}")
    return found


def spoken_near(turns: list[passages.Turn], text: str, second: int) -> list[int]:
    """The lines of this copy that hold an indexed minute. The minute may come from another copy of the recording, on another clock, so its
    words decide; its time does only when the two copies share no wording."""
    tokens = lambda said: re.findall(r"\w+", said.lower())
    heard = tokens(text)
    grams = {tuple(heard[i:i + 4]) for i in range(len(heard) - 3)}
    stream = [(word, i) for i, t in enumerate(turns) for word in tokens(t.said)]
    shared = [0] * len(turns)
    for k in range(len(stream) - 3):
        if tuple(word for word, _ in stream[k:k + 4]) in grams:
            shared[stream[k][1]] += 1
    window = lambda i: [n for n in range(i, len(turns)) if turns[n].at <= turns[i].at + 2 * library.CHUNK_SECONDS]
    if any(shared):
        start = max((i for i in range(len(turns)) if shared[i]), key=lambda i: sum(shared[n] for n in window(i)))
        near = window(start)
        return [n for n in near if n <= max(m for m in near if shared[m])]
    return window(passages.line_holding(turns, second))


def _voice_entry_for(root: Path, rel_path: str, eid: str) -> dict | None:
    import hashlib

    p = root / rel_path
    if not p.is_file():
        return None
    vmaps = voices.load(p.parent, check=False)
    if not vmaps:
        return None
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    cand = vmaps.get(eid)
    if cand and cand.get("source_sha256") == sha:
        return cand
    return next((v for v in vmaps.values() if v.get("source_sha256") == sha), None)


def passage(root: Path, hit: dict, known: dict | None, eid: str = "") -> dict:
    """The words of a hit from the file the map points at, with its time, its lines, resolved speaker names and the part that holds it."""
    out = {"kind": "transcript", "timestamp": hit["timestamp"], "snippet": hit["text"], "words": hit["words"]}
    if not known or not known["parts"] or not (root / known["path"]).is_file():
        return out
    voice_entry = _voice_entry_for(root, known["path"], eid or hit.get("episode_id") or "")
    turns = voices.apply_diarization(passages.turns_of((root / known["path"]).read_text(encoding="utf-8", errors="replace")), voice_entry)
    near = spoken_near(turns, hit["text"], hit["timestamp"])
    alone = library.lines_saying([turns[i].said for i in near], hit["words"])
    joined = library.lines_saying([f"{turns[i].said} {turns[i + 1].said if i + 1 < len(turns) else ''}" for i in near], hit["words"])
    middle = near[max(range(len(near)), key=lambda n: (2 * alone[n] + joined[n], -n))]
    first = last = middle
    while (size := sum(len(t.text) + 12 for t in turns[first:last + 1])) < PASSAGE_CHARS and (first > 0 or last + 1 < len(turns)):
        if last + 1 < len(turns) and (last - middle <= middle - first or first == 0):
            last += 1
        else:
            first -= 1
    part = next((p for p in reversed(known["parts"]) if p[0] <= turns[middle].at), known["parts"][0])
    chosen_turns = turns[first:last + 1]

    def fmt_line(t: passages.Turn) -> str:
        if voice_entry and t.speaker:
            shown = voices.format_speaker(t.speaker, t.at, voice_entry, keep_raw=True)
            return f"[{fmt_ts(t.at)}] {shown}: {t.said}"
        return f"[{fmt_ts(t.at)}] {t.text}"

    return {**out, "timestamp": turns[middle].at, "snippet": "\n".join(fmt_line(t) for t in chosen_turns),
            "file": known["path"], "lines": [turns[first].line, turns[last].line], "map": known["map"],
            **({"voices": voices.describe_voices(chosen_turns, voice_entry)} if voice_entry else {}),
            "part": {"title": part[4], "start": part[0], "end": part[1], "lines": part[2:4],
                     "url": f"{known['page'].removesuffix('.md')}/t{part[0]}.md" if known["public"] else None}}


def search(args, root: Path) -> dict:
    published, merged, names = published_catalog(args.site, bool(args.person)) if args.site else ({}, {}, {})
    copies = same.load(root)

    def kept(eid: str) -> str:
        return copies.get(merged.get(eid, eid), merged.get(eid, eid))

    db = root / "library.sqlite"
    catalog = library_map.saved(root).get("episodes", {})
    within = subject_ids(catalog, args.subject) if args.subject else None
    local, speakers, hits, unsaid = {}, {}, {}, []
    has_library = db.is_file()
    if has_library:
        local, speakers = library.episode_catalog(db)
        if args.text:
            about = {eid: " ".join([row["title"] or "", row["show"] or "", *speakers.get(eid, [])]) for eid, row in local.items()}
            unsaid, found = library.rank_passages(db, args.text, about)
            for eid, hit in sorted(found.items(), key=lambda pair: -pair[1]["score"]):
                hits.setdefault(kept(eid), hit)
    if not has_library and not args.site:
        raise ValueError("no local library; select SIGMA_DATA_ROOT or pass --site to search published episodes")

    episode, exported = args.episode, {}
    if episode:
        exported = exported_links(root)
        episode = kept(episode)
        if episode.startswith(("http://", "https://")):
            url = xlinks.resolve(episode)
            episode = xlinks.classify(url) or url
    terms = re.findall(r'"([^"]+)"', library.fts_query(args.text).casefold()) if args.text else []
    rows = []
    members: dict[str, list[str]] = {}
    for eid in sorted(published.keys() | local.keys()):
        members.setdefault(kept(eid), []).append(eid)
    for eid, ids in members.items():
        ids.sort(key=lambda i: i != eid)
        live = next((published[i] for i in ids if i in published), {})
        record = next((local[i] for i in ids if i in local), {})
        row = {**record, **live}
        date = (row.get("published") or "")[:10]
        title = row.get("title") or eid
        show = row.get("show") or ""
        source = row.get("youtube_url") or row.get("url")
        if within is not None and eid not in within:
            continue
        if episode and not any(episode in link_keys(key, local.get(key, {}), published.get(key, {}), *exported.get(key, [])) for key in ids):
            continue
        if (args.since and date < args.since) or (args.until and (not date or date > args.until)):
            continue
        if args.person:
            people = names.get(urlsplit(live.get("page") or "").path, [])
            guests = (catalog.get(eid) or {}).get("guests") or []
            known = [title, *people, *guests, *(name for key in ids for name in speakers.get(key, []))]
            if not any(args.person.casefold() in name.casefold() for name in known):
                continue
        match = text_match(terms, row, hits.get(eid), title, show)
        if terms and not match:
            continue
        rows.append({"_score": hits[eid]["score"] if eid in hits else 1.0, "episode_id": eid, "unpublished": not (live or catalog[eid]["page"]) if live or eid in catalog else None, "title": title, "show": show, "published": date, "source_url": source,
                     "summary_url": live.get("md"), "episode_url": live.get("page"), "match": match,
                     "public_transcript_url": live.get("hosted_transcript_url")})

    rows.sort(key=lambda row: (row["_score"], row["published"], row["episode_id"]), reverse=True)
    rows = rows[:args.limit]
    for row in rows:
        row.pop("_score")
        eid = row["episode_id"]
        hit = hits.get(eid)
        if row["match"] and row["match"]["kind"] == "transcript":
            known = catalog.get(eid)
            row["match"] = passage(root, hit, known, eid)
            second = row["match"]["timestamp"]
            row["match"]["url"] = (library.moment_link(known["clock"], known["link"], second) if row["match"].get("file")
                                   else moment(local, hit["episode_id"], second))
        candidates = [*members[eid]]
        if hit:
            candidates.insert(0, hit["episode_id"])
        local_copy = None
        for key in dict.fromkeys(candidates):
            if local_copy := transcripts.locate(root, key)["chosen"]:
                break
        row["local_transcript_path"] = local_copy["path"] if local_copy else None
        if row["match"] and row["match"].get("file"):
            row["local_transcript_path"] = str(root.resolve() / row["match"]["file"])
    return {"local_library": str(db.resolve()) if has_library else None, "published_site": args.site, "words_not_found": unsaid, "episodes": rows}


def moment(local: dict, eid: str, second: int) -> str | None:
    row = local[eid]
    clock = {"video": row["clock_video"], "offset": row["clock_offset"]} if row["clock_video"] else None
    return library.moment_link(clock, row["youtube_url"] or row["url"], second)


def text_match(terms: list[str], row: dict, hit: dict | None, title: str, show: str) -> dict | None:
    if not terms:
        return None
    for ref in row.get("references") or []:
        text = " ".join(ref.get(key) or "" for key in ("title", "source", "context"))
        if all(term in text.casefold() for term in terms):
            return {"kind": "reference", "title": ref["title"], "source": ref.get("source"), "url": ref.get("url"),
                    "timestamp": ref.get("start"), "relationship": ref.get("relationship"), "snippet": ref["context"]}
    if hit:
        return {"kind": "transcript"}
    if all(term in f"{title} {show}".casefold() for term in terms):
        return {"kind": "episode", "snippet": f"{title} ({show})"}
    sections = [row.get("context") or "", row.get("overview") or ""]
    sections.extend(item.get(field) or "" for key in ("key_insights", "dense_summary")
                    for item in row.get(key) or [] for field in ("title", "text", "why_it_matters", "inference"))
    for text in sections:
        if all(term in text.casefold() for term in terms):
            return {"kind": "editorial", "snippet": text}
    return None


def run(args) -> None:
    if args.limit < 1:
        sys.exit("[search] --limit must be positive")
    try:
        result = search(args, data_root())
    except (OSError, KeyError, ValueError) as exc:
        sys.exit(f"[search] {exc}")
    if catalog_age := library_map.behind(data_root()):
        print(f"[search] warning: the library folder is out of date ({catalog_age}); line numbers may be off until sigma library map", file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
        return
    for row in result["episodes"]:
        print(f"{row['published']} | {row['title']} | {row['episode_id']}" + (f" | {library_map.PRIVATE}: private, never quote or publish it" if row["unpublished"] else ""))
        if match := row["match"]:
            stamp = match.get("timestamp")
            print(f"  {match['kind']}{f' [{fmt_ts(stamp)}]' if stamp is not None else ''}: " + match["snippet"].replace("\n", "\n    "))
            if part := match.get("part"):
                print(f"  read: {match['file']} lines {match['lines'][0]}–{match['lines'][1]}; the whole part, {part['title']}, is lines {part['lines'][0]}–{part['lines'][1]}")
                print(f"  map: {match['map']}" + (f"; public part: {part['url']}" if part["url"] else "; no public transcript"))
            if match.get("url"):
                print(f"  match link: {match['url']}")
        print(f"  source: {row['source_url'] or 'unavailable'}")
        if row["summary_url"] or result["published_site"]:
            print(f"  published summary: {row['summary_url'] or 'not found in the selected catalog'}")
        print(f"  full transcript: {row['local_transcript_path'] or row['public_transcript_url'] or 'unavailable from the selected sources'}")
    if result["words_not_found"]:
        print(f"[search] said in no saved transcript: {', '.join(result['words_not_found'])}", file=sys.stderr)
    print(f"[search] {len(result['episodes'])} episode(s); library: {result['local_library'] or 'unavailable'}; "
          f"published catalog: {result['published_site'] or 'not requested'}", file=sys.stderr)
