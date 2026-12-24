"""Find recorded episodes and their source and editorial artifacts."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import library, same, transcripts, xlinks
from .links import get_json
from .paths import data_root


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


def exported_links(root: Path) -> dict[str, list[dict]]:
    """Export finds an episode's YouTube, Apple and Spotify links and saves them only here, not in the library."""
    found: dict[str, list[dict]] = {}
    for path in sorted((root / "published").glob("*/episodes.json")):
        for row in json.loads(path.read_text()):
            found.setdefault(row["episode_id"], []).append(row)
    return found


def search(args, root: Path) -> dict:
    published, merged, names = published_catalog(args.site, bool(args.person)) if args.site else ({}, {}, {})
    copies = same.load(root)

    def kept(eid: str) -> str:
        return copies.get(merged.get(eid, eid), merged.get(eid, eid))

    db = root / "library.sqlite"
    local, speakers, hits = {}, {}, {}
    has_library = db.is_file()
    if has_library:
        local, speakers = library.episode_catalog(db)
        if args.text:
            for hit in library.search_transcripts(db, args.text, since=args.since, until=args.until, limit=0):
                hits.setdefault(kept(hit["episode_id"]), hit)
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
        if episode and not any(episode in link_keys(key, local.get(key, {}), published.get(key, {}), *exported.get(key, [])) for key in ids):
            continue
        if (args.since and date < args.since) or (args.until and (not date or date > args.until)):
            continue
        if args.person:
            people = names.get(urlsplit(live.get("page") or "").path, [])
            known = [title, *people, *(name for key in ids for name in speakers.get(key, []))]
            if not any(args.person.casefold() in name.casefold() for name in known):
                continue
        match = text_match(terms, row, hits.get(eid), title, show)
        if terms and not match:
            continue
        rows.append({"episode_id": eid, "title": title, "show": show, "published": date, "source_url": source,
                     "summary_url": live.get("md"), "episode_url": live.get("page"), "match": match,
                     "public_transcript_url": live.get("hosted_transcript_url")})

    rows.sort(key=lambda row: (row["published"], row["episode_id"]), reverse=True)
    rows = rows[:args.limit]
    for row in rows:
        eid = row["episode_id"]
        hit = hits.get(eid)
        candidates = [*members[eid]]
        if hit:
            candidates.insert(0, hit["episode_id"])
        local_copy = None
        for key in dict.fromkeys(candidates):
            if local_copy := transcripts.locate(root, key)["chosen"]:
                break
        row["local_transcript_path"] = local_copy["path"] if local_copy else None
    return {"local_library": str(db.resolve()) if has_library else None, "published_site": args.site, "episodes": rows}


def text_match(terms: list[str], row: dict, hit: dict | None, title: str, show: str) -> dict | None:
    if not terms:
        return None
    for ref in row.get("references") or []:
        text = " ".join(ref.get(key) or "" for key in ("title", "source", "context"))
        if all(term in text.casefold() for term in terms):
            return {"kind": "reference", "title": ref["title"], "source": ref.get("source"), "url": ref.get("url"),
                    "timestamp": ref.get("start"), "relationship": ref.get("relationship"), "snippet": ref["context"]}
    if hit:
        return {"kind": "transcript", "timestamp": hit["timestamp"], "url": hit["link"], "snippet": hit["snippet"]}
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
    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
        return
    for row in result["episodes"]:
        print(f"{row['published']} | {row['title']} | {row['episode_id']}")
        if match := row["match"]:
            stamp = match.get("timestamp")
            moment = f" [{stamp // 60}:{stamp % 60:02d}]" if stamp is not None else ""
            print(f"  {match['kind']}{moment}: {match['snippet']}")
            if match.get("url"):
                print(f"  match link: {match['url']}")
        print(f"  source: {row['source_url'] or 'unavailable'}")
        print(f"  published summary: {row['summary_url'] or 'not found in the selected catalog'}")
        print(f"  full transcript: {row['local_transcript_path'] or row['public_transcript_url'] or 'unavailable from the selected sources'}")
    print(f"[search] {len(result['episodes'])} episode(s); library: {result['local_library'] or 'unavailable'}; "
          f"published catalog: {result['published_site'] or 'not requested'}", file=sys.stderr)
