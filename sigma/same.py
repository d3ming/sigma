"""Which saved episodes are one recording, decided by comparing what was said and kept in <data root>/same-episodes.json.

Each pair in the file is one decision: the id kept, the id that is a copy of it, how much of what was said they share and how many
words each has. A pair that is in the file is never decided again, so setting its "same" to false undoes the merge for good.
A copy keeps its own transcript, claims and timestamps; only the id it is known by changes."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .manifest import update as update_json
from .transcripts import body, manifest_rows, partial

RECORD = "same-episodes.json"
PHRASE = 5
SHARED = 0.5
LENGTH = 0.85
MIN_WORDS = 1500
NEAR = 0.2
SAMPLE = 16


def pairs(root: Path) -> list[dict]:
    path = root / RECORD
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8")).get("pairs")
    if not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get("same"), bool) or
                                         any(not (r.get(k) or {}).get("id") for k in ("keep", "copy")) for r in rows):
        raise ValueError(f'{path}: every pair needs "same" (true or false) and the ids of "keep" and "copy"')
    return rows


def merged(rows: list[dict]) -> dict[str, str]:
    """{copy's id: the id kept}."""
    out: dict[str, str] = {}
    for r in rows:
        if r["same"] and out.setdefault(r["copy"]["id"], r["keep"]["id"]) != r["keep"]["id"]:
            raise ValueError(f"{RECORD}: {r['copy']['id']} is recorded as a copy of two episodes")
    if chained := sorted(set(out) & set(out.values())):
        raise ValueError(f"{RECORD}: {chained[0]} is both kept and a copy of another episode")
    return out


def load(root: Path) -> dict[str, str]:
    return merged(pairs(root))


def words(path: Path) -> list[str]:
    text = re.sub(r"^\[[\d:]+\]\s*(?:Speaker \d+:)?", "", body(path.read_text(encoding="utf-8", errors="replace")), flags=re.M)
    return re.findall(r"[^\W_]+", text.lower())


def phrases(said: list[str]) -> set[int]:
    return {hash(tuple(said[i:i + PHRASE])) for i in range(len(said) - PHRASE + 1)}


def published_weight(published: Path) -> dict[str, tuple[bool, bool, int]]:
    """{id: (is a Pick, has a write-up, claims)} of what readers have under it now. The highest is the id to keep: a
    Pick's address is the one people were sent, and a page's write-up, claims and transcript should come from one recording."""
    from .catalog import load_runs

    claims, edited, picks = defaultdict(set), set(), set()
    for r in load_runs(published):
        for part in (r, r["influencer"]):
            for c in part["claims"]:
                claims[c.get("episode_id")].add((c.get("timestamp"), c.get("text")))
            edited |= {i for i, m in part["meta"].items() if m.get("key_insights")}
            picks |= {i for i, m in part["meta"].items() if m.get("user_pick")}
    return {i: (i in picks, i in edited, len(claims[i])) for i in claims.keys() | edited | picks}


def compare(root: Path, rows: list[dict], only: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """(new pairs that are one recording, near misses with why) among the fullest complete transcript of every saved episode, or
    only those that involve an id in `only`. Pairs `rows` already decides are left alone."""
    best: dict[str, tuple[int, Path, dict]] = {}
    index = defaultdict(list)
    for folder, row in manifest_rows(root / "runs"):
        path = folder / (row.get("file") or "")
        if row.get("has_transcript") and not partial(row) and path.is_file():
            said = words(path)
            if len(said) > best.get(row["episode_id"], (0,))[0]:
                best[row["episode_id"]] = (len(said), path, row)
    copies = merged(rows)
    for eid in sorted(best.keys() - copies.keys()):
        for h in phrases(words(best[eid][1])):
            if h % SAMPLE == 0:
                index[h].append(eid)
    common = Counter((a, b) for ids in index.values() for n, b in enumerate(ids) for a in ids[:n]
                     if only is None or a in only or b in only)
    size = Counter(eid for ids in index.values() for eid in ids)
    decided = {frozenset((r["keep"]["id"], r["copy"]["id"])) for r in rows}
    matches, near = defaultdict(list), []

    def side(eid):
        n, _, row = best[eid]
        return {"id": eid, "title": row.get("title"), "show": row.get("source"), "published": str(row.get("published") or "")[:10], "words": n}

    for (a, b), n in common.items():
        if n < NEAR / 2 * min(size[a], size[b]) or frozenset((a, b)) in decided:
            continue
        x, y = (phrases(words(best[i][1])) for i in (a, b))
        shared = len(x & y) / min(len(x), len(y))
        short, long = sorted((best[a][0], best[b][0]))
        why = (f"share {shared:.0%} of the shorter one, under {SHARED:.0%}" if shared < SHARED else
               f"the shorter is {short / long:.0%} as long, under {LENGTH:.0%}: a clip, a cut or a compilation" if short < LENGTH * long else
               f"under {MIN_WORDS} words: an intro and an ad can fill that" if short < MIN_WORDS else None)
        if not why:
            matches[a].append((shared, b))
            matches[b].append((shared, a))
        elif shared >= (NEAR if short >= LENGTH * long else SHARED):
            near.append({"shared": round(shared, 3), "keep": side(a), "copy": side(b), "why": why})
    if not matches:
        return [], near
    weight = published_weight(root / "published")
    groups = defaultdict(set)
    for copy, keep in copies.items():
        groups[keep].add(copy)
    fixed = set(groups)
    new = []
    for eid in sorted(matches, key=lambda i: (i not in fixed, *(-n for n in weight.get(i, (0, 0, 0))), i.startswith("yt:"), i)):
        found = [(s, k) for s, k in matches[eid] if k in groups and not any(frozenset((eid, m)) in decided for m in groups[k])]
        if eid in fixed or not found:
            groups[eid]
            continue
        shared, keep = max(found)
        groups[keep].add(eid)
        new.append({"same": True, "shared": round(shared, 3), "keep": side(keep), "copy": side(eid),
                    "decided": datetime.now(timezone.utc).date().isoformat(), "by": "transcripts"})
    final = {**copies, **{r["copy"]["id"]: r["keep"]["id"] for r in new}}
    near += [{"shared": round(s, 3), "keep": side(a), "copy": side(b), "why": "one of them is a copy of an episode the other does not match"}
             for a, found in matches.items() for s, b in found if a < b and final.get(a, a) != final.get(b, b)]
    return new, sorted(near, key=lambda r: -r["shared"])


def record(root: Path, only: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    rows = pairs(root)
    new, near = compare(root, rows, only)
    if new:
        update_json(root / RECORD, lambda d: d["pairs"].extend(
            new if d["pairs"] == rows else compare(root, pairs(root), only)[0]), {"pairs": []})
    return new, near


def record_run(run_dir: Path) -> None:
    """Compare the run's transcripts with every other one. A failure is printed and never costs the run its transcripts."""
    run_dir = Path(run_dir).resolve()
    try:
        ids = {e["episode_id"] for e in json.loads((run_dir / "manifest.json").read_text())["episodes"]}
        for r in record(run_dir.parent.parent, ids)[0]:
            print(f"[same-episodes] {line(r)}")
    except (OSError, ValueError) as exc:
        print(f"[same-episodes] warning: transcripts not compared ({exc}); run sigma same-episodes")


def separate(root: Path, a: str, b: str) -> str:
    """Record that a and b are different episodes, undoing a merge between them."""
    known = {row["episode_id"]: row for _, row in manifest_rows(root / "runs")}
    if a == b or (missing := [i for i in (a, b) if i not in known]):
        raise ValueError(f"no saved episode {missing[0]}" if a != b else "name two different episodes")

    def apply(d):
        now = merged(d["pairs"])
        if a in now and now[a] == now.get(b):
            raise ValueError(f"both are copies of {now[a]}: name the one that is not, with {now[a]}")
        row = next((r for r in d["pairs"] if {r["keep"]["id"], r["copy"]["id"]} == {a, b}), None)
        if not row:
            row = {k: {"id": i, "title": known[i].get("title"), "show": known[i].get("source")} for k, i in (("keep", a), ("copy", b))}
            d["pairs"].append(row)
        row.update(same=False, decided=datetime.now(timezone.utc).date().isoformat(), by="person")

    update_json(root / RECORD, apply, {"pairs": []})
    return f"{a} and {b} are recorded as different episodes"


def line(r: dict) -> str:
    k, c = r["keep"], r["copy"]
    return (f"{r['shared']:.0%} shared, {k['words']} and {c['words']} words\n    {'keep' if r.get('same') else '    '} {k['id']}  {k['published']}  "
            f"{k['show']} | {k['title']}\n    {'copy' if r.get('same') else '    '} {c['id']}  {c['published']}  {c['show']} | {c['title']}")


def main(args, root: Path) -> None:
    try:
        if args.not_same:
            print(f"[same-episodes] {separate(root, *args.not_same)}")
            return
        new, near = compare(root, pairs(root)) if args.dry_run else record(root)
    except ValueError as exc:
        sys.exit(f"[same-episodes] {exc}")
    if args.json:
        print(json.dumps({"same": new, "near_misses": near}, indent=1, ensure_ascii=False))
        return
    for r in new:
        print(line(r))
    print(f"[same-episodes] {len(new)} cop{'y' if len(new) == 1 else 'ies'} {'found' if args.dry_run else 'recorded in ' + str(root / RECORD)}")
    for r in near:
        print(f"near miss: {line(r)}\n    left apart: {r['why']}")
