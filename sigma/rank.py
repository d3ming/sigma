"""Scoring plumbing: split a run into reader batches, then merge the readers' outputs into scores.json (a daily run)
or ranked.json (a weekly or custom run).

Episodes from influencer sources (creators who pick stocks; `style: influencer` in sources.yaml) are a different kind of
signal from interviews, so they are scored apart: batches `rank/influencer-N-in.json` read by prompts/rank-influencer.md, merged
into `scores-influencer.json`. They never enter scores.json, ranked.json or the select candidates.

Every episode is scored once, by the first run that transcribes it; the library keeps that score. A later run reuses
it (`scored_in`) instead of reading the episode again, and may re-score a blind sample as an eval that measures drift.
Code does the mechanical parts (condensing, batching, dedupe, ordering, notes); the readers (agents following
prompts/rank.md) do the judgment (scores, claims).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path

from . import entities, ranked as ranking_rules, same, transcripts

ANCHOR_SECONDS = 30
RANK_DIR = "rank"
RUBRIC = Path(__file__).resolve().parent.parent / "prompts" / "rank.md"
INFLUENCER_RUBRIC = RUBRIC.with_name("rank-influencer.md")
INFLUENCER_STYLE = "influencer"
INFLUENCER_FILE = "scores-influencer.json"


def is_influencer(row: dict) -> bool:
    """A manifest row from an influencer source. Rows written before `style` existed are interviews."""
    return row.get("style") == INFLUENCER_STYLE


def rubric_version(path: Path = RUBRIC) -> int:
    """The `Rubric version: N` line at the top of prompts/rank.md. Scores are reused only within a version, so bumping
    it is how a rubric change re-scores the library (see skills/score-eval)."""
    m = re.search(r"^Rubric version: (\d+)", path.read_text(), re.M) if path.exists() else None
    return int(m.group(1)) if m else 1


def _seconds(stamp: str) -> int:
    parts = [int(x) for x in stamp.split(":")]
    return parts[0] * 3600 + parts[1] * 60 + parts[2] if len(parts) == 3 else parts[0] * 60 + parts[1]


def condense(md: str, step: int = ANCHOR_SECONDS) -> str:
    """Keep the front matter and description; join the transcript into paragraphs that start with a [timestamp] every `step`
    seconds or at each labeled speaker. Cuts reader input roughly in half without losing the timestamps claims must cite."""
    from .grounding import explicit_speaker

    out, buf, last, in_body, speaking = [], [], -10**9, False, None
    for line in md.splitlines():
        m = re.match(r"\[(\d+:\d+(?::\d+)?)\]\s?(.*)", line.strip())
        if not m:
            if not in_body:
                out.append(line)
            continue
        in_body = True
        t = _seconds(m.group(1))
        text, who = m.group(2), explicit_speaker(m.group(2))
        if t - last >= step or (buf and who and who != speaking):
            if buf:
                out.append(" ".join(buf))
                buf = []
            buf.append(f"[{m.group(1)}]")
            last = t
        elif who and who == speaking:
            text = text.partition(":")[2].lstrip()
        speaking = who
        buf.append(text)
    if buf:
        out.append(" ".join(buf))
    return "\n".join(out)


def _write_in(out: Path, name: str, items: list[dict]) -> None:
    """Write a reader input. A reader output made for different input is deleted: the merge would otherwise take it as
    complete and leave out the episodes added since (theta#37)."""
    text = json.dumps(items, indent=1, ensure_ascii=False) + "\n"
    target = out / f"{name}-in.json"
    if not target.exists() or target.read_text() != text:
        (out / f"{name}-out.json").unlink(missing_ok=True)
    target.write_text(text)


def _numbered(out: Path, prefix: str) -> dict[int, Path]:
    found = ((f.name[len(prefix) + 1:-len("-in.json")], f) for f in out.glob(f"{prefix}-*-in.json"))
    return dict(sorted((int(k), f) for k, f in found if k.isdigit()))


def _drop(out: Path, name: str) -> None:
    (out / f"{name}-in.json").unlink(missing_ok=True)
    (out / f"{name}-out.json").unlink(missing_ok=True)


def scorable(run_dir: Path, e: dict) -> bool:
    """A complete transcript on disk, by transcripts.partial: the only episodes read for a score or given a stored one."""
    return bool(e.get("has_transcript")) and not e.get("fallback_text") and not transcripts.partial(e) \
        and (run_dir / e["file"]).is_file()


def unprepped(run_dir: Path, manifest: dict) -> list[dict]:
    """Scorable episodes that no reader batch and no stored score covers: they were transcribed after `prep` ran, so
    nothing scores them until prep runs again."""
    covered: set[str] = set()
    for f in [*(run_dir / RANK_DIR).glob("*-in.json"), run_dir / RANK_DIR / "stored.json", run_dir / RANK_DIR / "influencer-stored.json"]:
        if f.exists() and f.name != "eval-in.json":
            covered |= {r["episode_id"] for r in json.loads(f.read_text())}
    covered |= entities.unrated_ids(run_dir, manifest)
    return [e for e in manifest["episodes"] if scorable(run_dir, e) and e["episode_id"] not in covered]


def _item(run_dir: Path, out: Path, e: dict) -> dict:
    from . import paths, voices

    source = (run_dir / e["file"]).read_bytes()
    text = source.decode()
    if entry := voices.load(run_dir, check=False).get(e["episode_id"]):
        if entry.get("diarization"):
            head, sep, _ = text.partition("## Transcript")
            labeled = voices.attach_labels(voices.parse_lines(text), entry["diarization"])
            if sep and labeled:
                from .markup import fmt_ts

                text = head + "## Transcript\n\n" + "\n".join(f"[{fmt_ts(at)}] {body}" for _, at, body in labeled) + "\n"
    (out / "cond" / e["file"]).write_text(condense(text))
    local_sp = run_dir.resolve().parent.parent / "sources.yaml"
    sources_p = local_sp if local_sp.is_file() else (paths.data_root() / "sources.yaml")
    hosts = voices.hosts_for(e.get("source") or "", sources_p)
    row = {"episode_id": e["episode_id"], "file": f"{RANK_DIR}/cond/{e['file']}", "title": e["title"],
           "source": e["source"], "tier": e["tier"], "style": e.get("style") or "interview", "published": e["published"], "url": e["url"],
           "source_sha256": hashlib.sha256(source).hexdigest(),
           "minutes": e.get("transcript_minutes"), "transcript_source": e.get("transcript_source")}
    if hosts:
        row["hosts"] = hosts
    return row


def _deal(todo: list[dict], n: int) -> list[list[dict]]:
    """Deal episodes, largest first, snaking across n batches so each carries similar total text."""
    todo.sort(key=lambda e: (-(e.get("transcript_chars") or 0), e["episode_id"]))
    groups: list[list[dict]] = [[] for _ in range(min(n, len(todo)))]
    for i, e in enumerate(todo):
        k = len(groups)
        groups[i % k if (i // k) % 2 == 0 else k - 1 - i % k].append(e)
    return groups


def _refresh(run_dir: Path, out: Path, prefix: str, rows: list[dict]) -> set[str]:
    """Keep each batch already dealt, and so its reader output, unless a transcript in it changed or an episode left the
    run. Returns the ids the batches hold."""
    by_id = {e["episode_id"]: e for e in rows}
    held: set[str] = set()
    for k, path in _numbered(out, prefix).items():
        before, now = json.loads(path.read_text()), []
        for old in before:
            if e := by_id.get(old["episode_id"]):
                new = _item(run_dir, out, e)
                now.append(old if all(old.get(key) == new[key] for key in ("file", "source_sha256")) else new)
        if not now:
            _drop(out, f"{prefix}-{k}")
        elif now != before:
            _write_in(out, f"{prefix}-{k}", now)
        held |= {i["episode_id"] for i in now}
    return held


def _write_batches(run_dir: Path, out: Path, prefix: str, todo: list[dict], batches: int, fresh: bool) -> tuple[int, int]:
    """Deal `todo` into batches numbered after the existing ones, or with `fresh` over them from 1. Returns how many batch
    files there are and how many episodes they hold."""
    first = 1 if fresh else max(_numbered(out, prefix), default=0) + 1
    groups = _deal(todo, batches)
    for k, group in enumerate(groups, first):
        _write_in(out, f"{prefix}-{k}", [_item(run_dir, out, e) for e in group])
    if fresh:
        for k in _numbered(out, prefix):
            if k > len(groups):
                _drop(out, f"{prefix}-{k}")
    paths = _numbered(out, prefix).values()
    return len(paths), sum(len(json.loads(p.read_text())) for p in paths)


def _eval_sample(out: Path, reuse: list[dict], eval_n: int, seed: str) -> list[str]:
    """The ids to re-score blind: those already sampled stay, so a later prep does not discard the re-score, topped up
    to `eval_n` as more stored episodes appear."""
    stored = [r["episode_id"] for r in reuse]
    before = json.loads((out / "eval-in.json").read_text()) if (out / "eval-in.json").exists() else []
    kept = [i["episode_id"] for i in before if i["episode_id"] in stored]
    rest = [i for i in stored if i not in kept]
    return kept + random.Random(seed).sample(rest, max(0, min(eval_n - len(kept), len(rest))))


def transcript_record(run_dir: Path, row: dict) -> dict | None:
    return transcripts.record(run_dir / row["file"], row)


def _reuse(run_dir: Path, rows: list[dict], stored: dict) -> list[dict]:
    """Stored scores, kept as they are. One whose record does not match this run's transcript, or that has no record,
    says so in `score_check` so `sigma score-audit` lists it for review."""
    out = []
    for e in rows:
        if (s := stored.get(e["episode_id"])) is None:
            continue
        check = transcripts.check(s.get("transcript"), transcript_record(run_dir, e))
        out.append({**{k: e[k] for k in ("episode_id", "title", "url", "source", "tier", "published")},
                    **{k: s[k] for k in ("score", "reason", "claims")}, "scored_in": s["scored_run"],
                    **({"transcript": s["transcript"]} if s.get("transcript") else {}),
                    **({} if check == "verified" else {"score_check": check})})
    return out


def prep(run_dir: Path, batches: int = 4, rescore: bool = False, eval_n: int = 0, db=None, influencer_batches: int = 2) -> dict:
    """Write rank/cond/<episode>.md and rank/batch-N-in.json for transcribed episodes the library has not scored
    (balanced by size), rank/stored.json for the ones it has, and with `eval_n` rank/eval-in.json: a blind sample of
    stored episodes to re-score. Batches already dealt stay, with their reader output; episodes transcribed since go into
    new numbers. `rescore` ignores stored scores and deals everything afresh. Influencer episodes
    go the same way into rank/influencer-N-in.json and rank/influencer-stored.json, checked against the stored scores made under
    the influencer rubric, and are left out of the interview batches, the stored list and the eval sample."""
    from . import library

    man = json.loads((run_dir / "manifest.json").read_text())
    unrated = entities.unrated_ids(run_dir, man)
    all_rows = [e for e in man["episodes"] if scorable(run_dir, e) and e["episode_id"] not in unrated]
    rows = [e for e in all_rows if not is_influencer(e)]
    irows = [e for e in all_rows if is_influencer(e)]
    out = run_dir / RANK_DIR
    (out / "cond").mkdir(parents=True, exist_ok=True)
    held = set() if rescore else _refresh(run_dir, out, "batch", rows)
    stored = {} if rescore else library.stored_scores(
        [e["episode_id"] for e in rows if not e.get("user_pick") and e["episode_id"] not in held], db, rubric=rubric_version())
    reuse = _reuse(run_dir, rows, stored)
    (out / "stored.json").write_text(json.dumps(reuse, indent=1, ensure_ascii=False) + "\n")
    todo = [e for e in rows if e["episode_id"] not in stored and e["episode_id"] not in held]
    n_batches, to_score = _write_batches(run_dir, out, "batch", todo, batches, rescore)
    iheld = set() if rescore else _refresh(run_dir, out, "influencer", irows)
    istored = {} if rescore else library.stored_scores(
        [e["episode_id"] for e in irows if not e.get("user_pick") and e["episode_id"] not in iheld], db,
        rubric=rubric_version(INFLUENCER_RUBRIC), style="influencer")
    ireuse = _reuse(run_dir, irows, istored)
    itodo = [e for e in irows if e["episode_id"] not in istored and e["episode_id"] not in iheld]
    if irows:
        (out / "influencer-stored.json").write_text(json.dumps(ireuse, indent=1, ensure_ascii=False) + "\n")
    in_batches, in_to_score = _write_batches(run_dir, out, "influencer", itodo, influencer_batches, rescore)
    sample = []
    if eval_n and reuse:
        by_id = {e["episode_id"]: e for e in rows}
        sample = [_item(run_dir, out, by_id[i]) for i in _eval_sample(out, reuse, eval_n, run_dir.name)]
        _write_in(out, "eval", sample)
    return {"transcribed": len(rows), "without_transcript": len(man["episodes"]) - len(all_rows) - len(unrated), "unrated": len(unrated), "batches": n_batches,
            "to_score": to_score, "stored": len(reuse), "eval": len(sample),
            **{c: sum(r.get("score_check") == c for r in reuse + ireuse) for c in ("unverifiable", "mismatch")},
            "influencer": len(irows), "influencer_batches": in_batches, "influencer_to_score": in_to_score, "influencer_stored": len(ireuse)}


def apply_tier3(ranked: list[dict], picks: set[str]) -> tuple[list[dict], list[str]]:
    """prompts/rank.md: at most 2 tier-3 episodes, and none in ranks 1-3. The rule spans batches, so the merge enforces it."""
    t3 = [r for r in ranked if r["tier"] == 3 and r["episode_id"] not in picks]
    if not t3:
        return ranked, []
    limited = {r["episode_id"] for r in t3}
    keep = {r["episode_id"] for r in t3[:2]}
    cut = [r["title"] for r in t3[2:]]
    rest = [r for r in ranked if r["episode_id"] not in limited or r["episode_id"] in keep]
    top = [r for r in rest if r["episode_id"] not in limited][:3]
    moved = [r["title"] for r in rest[:3] if r["episode_id"] in limited]
    head_ids = {r["episode_id"] for r in top}
    out = top + [r for r in rest if r["episode_id"] not in head_ids]
    return out, cut + moved


def reader_problem(batch: list[dict], rows: list[dict]) -> str | None:
    expected = {r["episode_id"]: r.get("source_sha256") for r in batch}
    if len(rows) != len(expected) or {r["episode_id"] for r in rows} != expected.keys():
        return "reader output does not cover exactly the assigned episodes"
    for r in rows:
        if not expected[r["episode_id"]] or expected[r["episode_id"]] != r.get("source_sha256") or "scored_in" in r:
            return f"{r['episode_id']}: stale or missing reader fingerprint"
    return None


def check_reader(out: Path) -> list[str]:
    """Every problem `sigma export` and `rank-merge` would find in one reader output (rank/<name>-out.json), before the merge:
    copied runs, timestamps, speaker labels, numbers, speaker names and voice maps. The run is the folder holding rank/."""
    from . import paths, report, speakers, voices

    run_dir = out.resolve().parent.parent
    rows = json.loads(out.read_text())
    source = out.with_name(out.name.replace("-out.json", "-in.json"))
    if not source.exists() or source == out:
        return ["missing reader input, rerun rank-prep"]
    if problem := reader_problem(json.loads(source.read_text()), rows):
        return [f"{problem}, rerun rank-prep and score again"]
    man = {e["episode_id"]: e for e in json.loads((run_dir / "manifest.json").read_text())["episodes"]}
    errors, warnings = report.ranked_check({"episodes": [{**r, "claims": r.get("claims") or []} for r in rows]}, run_dir)
    problems = [msg for _, _, msg in errors] + warnings
    saved_voices = voices.load(run_dir, check=False)
    local_sp = run_dir.parent.parent / "sources.yaml"
    sources_p = local_sp if local_sp.is_file() else (paths.data_root() / "sources.yaml")
    for r in rows:
        e = man.get(r["episode_id"])
        if e is None:
            continue
        transcript = (run_dir / e["file"]).read_text() if e.get("file") and (run_dir / e["file"]).is_file() else ""
        if r.get("speakers"):
            try:
                speakers.speakers_of(r["speakers"], [], e.get("title"), e.get("description"), transcript, f"{r['episode_id']}",
                                     show=e.get("source") or "", hosts=voices.hosts_for(e.get("source") or "", sources_p))
            except ValueError as exc:
                problems.append(str(exc))
        if "voices" in r and r["voices"] is not None:
            if not isinstance(r["voices"], dict):
                problems.append(f"{r['episode_id']}: voices must be a JSON object")
            elif e.get("file") and (run_dir / e["file"]).is_file():
                entry = {"episode_id": r["episode_id"], "source_sha256": hashlib.sha256((run_dir / e["file"]).read_bytes()).hexdigest(),
                         "voices": r["voices"]}
                if prev := saved_voices.get(r["episode_id"]):
                    if prev.get("diarization"):
                        entry["diarization"] = prev["diarization"]
                try:
                    voices.validate(run_dir, {"version": 1, "episodes": [entry]}, sources_path=sources_p, allow_pending=False)
                except ValueError as exc:
                    problems.append(str(exc))
    return problems


def merge(run_dir: Path, ranked_by: str, week_of: str | None = None, ranking: bool = True, influencer: bool = False) -> dict:
    """Merge rank/batch-*-out.json and rank/stored.json into ranked.json data. Two copies of one episode (sigma.same) keep the
    higher-scored row (then better tier); order is score, tier, newest first (prompts/rank.md). `ranking=False` (a
    daily's scores.json) keeps every scored episode, so the tier-3 cap is not applied. `influencer=True` merges the influencer
    batches (influencer-*-out.json, influencer-stored.json) for scores-influencer.json and accepts only influencer
    episodes; the interview merge refuses them, so neither list can carry the other's episodes."""
    man = json.loads((run_dir / "manifest.json").read_text())
    by_id = {e["episode_id"]: e for e in man["episodes"]}
    rows, dropped = [], []
    prefix = "influencer" if influencer else "batch"
    stored_p = run_dir / RANK_DIR / ("influencer-stored.json" if influencer else "stored.json")
    for f_in in sorted((run_dir / RANK_DIR).glob(f"{prefix}-*-in.json")):
        batch = json.loads(f_in.read_text())
        f_out = f_in.with_name(f_in.name.replace("-in.json", "-out.json"))
        if not f_out.exists():
            raise ValueError(f"{f_out.name} is missing: have a reader score {f_in.name}")
        result = json.loads(f_out.read_text())
        if problem := reader_problem(batch, result):
            raise ValueError(f"{f_out.name}: {problem}, rerun rank-prep and score again")
        rows.extend(result)
    if stored_p.exists():
        rows.extend(json.loads(stored_p.read_text()))
    unknown = [r for r in rows if r["episode_id"] not in by_id]
    if unknown:
        raise ValueError("readers returned ids not in the manifest: " + ", ".join(r["episode_id"] for r in unknown[:5]))
    wrong = [r["episode_id"] for r in rows if is_influencer(by_id[r["episode_id"]]) != influencer]
    if wrong:
        raise ValueError(f"{', '.join(wrong[:5])}: " + (
            "not an influencer episode; it is scored in a batch-N file under prompts/rank.md" if influencer else
            "an influencer episode; it is scored in an influencer-N file under prompts/rank-influencer.md"))
    unrated = entities.unrated_ids(run_dir, man)
    seen_ids, rows2 = set(unrated), []
    for r in rows:
        if r["episode_id"] not in seen_ids:
            seen_ids.add(r["episode_id"])
            rows2.append(r)
    copies, best = same.load(run_dir.resolve().parent.parent), {}
    for r in sorted(rows2, key=lambda r: (-r["score"], r["tier"], r["episode_id"])):
        kept = copies.get(r["episode_id"], r["episode_id"])
        if kept in best:
            dropped.append(r["title"])
        else:
            best[kept] = r
    ranked = sorted(best.values(), key=lambda r: (-r["score"], r["tier"], "".join(chr(255 - ord(c)) for c in r["published"][:10]),
                                                  r["episode_id"]))
    ranked, cut = apply_tier3(ranked, ranking_rules.owner_pick_ids(man)) if ranking and not influencer else (ranked, [])
    for r in ranked:
        if not r.get("scored_in"):
            rec = transcript_record(run_dir, by_id[r["episode_id"]])
            if not rec or r.get("source_sha256") != rec["sha256"]:
                raise ValueError(f"{r['episode_id']}: transcript changed or missing reader fingerprint; rerun rank-prep and score again")
            r["transcript"] = rec
    eps = [{**{k: r[k] for k in ("episode_id", "title", "url", "source", "tier", "published", "score", "reason", "claims")},
            **{k: r[k] for k in ("scored_in", "transcript", "score_check") if r.get(k)}, "rank": i} for i, r in enumerate(ranked, 1)]
    with_text = [e for e in man["episodes"] if scorable(run_dir, e) and e["episode_id"] not in unrated]
    apart = sum(is_influencer(e) for e in with_text)
    untranscribed = len(man["episodes"]) - len(with_text) - len(unrated)
    notes = (f"{len(man['episodes'])} episodes fetched; {len(eps)} with transcripts are ranked and {untranscribed} had no usable "
             f"transcript and are not ranked, so audio-only shows are underrepresented."
             + (f" {len(unrated)} are on a subject that is not rated." if unrated else "")
             + (f" {apart} influencer episodes are scored apart." if apart and not influencer else "")
             + (f" {sum(1 for e in eps if e.get('scored_in'))} keep the score they were given when first scored."
                if any(e.get("scored_in") for e in eps) else "")
             + (f" Same-transcript duplicates merged: {'; '.join(t[:60] for t in dropped)}." if dropped else "")
             + (f" Tier-3 cap (2, never top 3) removed or moved: {'; '.join(t[:60] for t in cut)}." if cut else ""))
    # an influencer's older video must not move the interview list's date, nor the reverse
    kind = [e for e in man["episodes"] if is_influencer(e) == influencer] or man["episodes"]
    return {"week_of": week_of or min(e["published"][:10] for e in kind), "run_dir": f"runs/{run_dir.name}",
            "ranked_by": ranked_by, "rubric": rubric_version(INFLUENCER_RUBRIC if influencer else RUBRIC), "notes": notes, "episodes": eps}

