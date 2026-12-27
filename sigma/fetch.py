from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import events, same, timing, xlinks
from .clock import PACIFIC
from .config import load_sources
from .episode_search import exported_links
from .ingest import Episode, discover
from .people import apply_source_tiers, discover_people, load_people
from .ingest import is_rerun, same_episode
from .manifest import update as update_manifest
from .transcribe import MIN_TRANSCRIPT_CHARS, fmt_ts, from_youtube, get_transcript, is_fallback, transcript_chars
from .transcripts import Copy, choose, copy_of, norm_audio, partial
from .triage import DEFAULT_TOP, can_whisper
from .whisper import Budget

DEFAULT_AUDIO_MINUTES = 3600


def slug(text: str, n: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n].rstrip("-")


def whisper_fields(media: float | None, complete: bool | None) -> dict:
    """What whisper knows and other sources do not: the media length and whether the budget let it reach the end."""
    return {"media_seconds": round(media), "transcript_complete": complete} if media and complete is not None else {}


def episode_md(ep, segs: list[dict] | None, tsrc: str | None) -> str:
    front = {"episode_id": ep.id, "title": ep.title, "source": ep.source_name, "source_id": ep.source_id,
             "tier": ep.tier, "style": ep.style, "published": ep.published_at.isoformat(), "url": ep.url,
             "youtube_id": ep.youtube_id, "transcript_source": tsrc or "none",
             **whisper_fields(ep.media_seconds, ep.transcript_complete)}
    body = ["---", yaml.safe_dump(front, sort_keys=False, allow_unicode=True).strip(), "---", "", f"# {ep.title}", ""]
    if ep.description:
        body += ["## Description", "", re.sub(r"<[^>]+>", " ", ep.description).strip(), ""]
    body += ["## Transcript", ""]
    if not segs:
        body.append("_No transcript found._")
    for s in segs or []:
        who = f"{s['speaker']}: " if s.get("speaker") else ""
        body.append(f"[{fmt_ts(s['start'])}] {who}{s['text']}")
    return "\n".join(body) + "\n"


def write_episode(run_dir: Path, ep: Episode, segs, tsrc, min_chars: int = MIN_TRANSCRIPT_CHARS) -> dict:
    fallback = is_fallback(segs, min_chars)
    identity = hashlib.sha256(ep.id.encode()).hexdigest()[:10]
    name = f"{ep.published_at.date()}-{slug(ep.source_id, 40)}-{slug(ep.title)}-{identity}.md"
    (run_dir / name).write_text(episode_md(ep, segs, tsrc))
    print(f"[episode] {ep.source_id}: transcript={tsrc or 'none'}")
    return {"episode_id": ep.id, "file": name, "title": ep.title, "source": ep.source_name, "source_tag": ep.source_id,
            "via": ep.via or "channel", "tier": ep.tier, "style": ep.style, "published": ep.published_at.isoformat(), "url": ep.url,
            "transcript_source": "fallback" if fallback else tsrc, "has_transcript": bool(segs) and not fallback and ep.transcript_complete is not False,
            "fallback_text": fallback, "fallback_from": tsrc if fallback else None, "transcript_chars": transcript_chars(segs),
            "transcript_minutes": round(segs[-1]["start"] / 60) if segs and not fallback else 0, "audio_url": ep.audio_url,
            "youtube_id": ep.youtube_id, "transcript_url": ep.transcript_url, "rerun": is_rerun(ep.title, ep.description), "duration": ep.duration,
            **whisper_fields(ep.media_seconds, ep.transcript_complete),
            **({"image_url": ep.image_url} if ep.image_url else {}),
            **({"show_image_url": ep.show_image_url} if ep.show_image_url else {}),
            "description": re.sub(r"<[^>]+>", " ", ep.description or "")[:1500]}


FAILED = "lookup-failed"
YT_BLOCKS = 2  # bot checks after which a run stops asking yt-dlp for audio: more requests only prolong the block
PREFETCH_AHEAD = 2  # podcast episodes downloaded ahead; YouTube gets one


def timed(spans, name: str | None, fn, *args, **kwargs):
    """Run fn on a pool thread, adding its spans to the caller's collector."""
    with timing.use(spans):
        if not name:
            return fn(*args, **kwargs)
        with timing.span(name):
            return fn(*args, **kwargs)


def safe_transcript(ep, budget):
    """One episode's lookup must never abort the whole fetch (timeouts, yt-dlp missing, blocked IP): record none and go on."""
    try:
        with timing.span("lookup_transcript"):
            return get_transcript(ep, budget)
    except Exception as exc:
        print(f"[transcript] {ep.id}: {type(exc).__name__}: {str(exc)[:80]}")
        return None, FAILED


def window(since: date, until: date | None, now: datetime) -> tuple[datetime, datetime]:
    """UTC start and end of the Pacific days `since` through `until` (default today), inclusive; it never ends after now."""
    until = until or now.astimezone(PACIFIC).date()
    if until < since:
        raise SystemExit(f"[scan] --until {until} is before --since {since}")
    start = datetime.combine(since, datetime.min.time(), PACIFIC).astimezone(timezone.utc)
    end = min(datetime.combine(until + timedelta(days=1), datetime.min.time(), PACIFIC).astimezone(timezone.utc), now)
    if end <= start:
        raise SystemExit(f"[scan] the window starts {start.astimezone(PACIFIC):%Y-%m-%d %H:%M} Pacific, after now")
    return start, end


def scan_plan(args, now: datetime) -> tuple[str, str, date, date]:
    """(kind, run name, first day, last day). `--weekly` is the weekly issue's window: the 7 days before today, then today."""
    today = now.astimezone(PACIFIC).date()
    if args.weekly:
        if args.until:
            raise SystemExit("[scan] --weekly sets its own window; drop --until")
        since, until, kind = today - timedelta(days=7), today, "weekly"
        name = f"{today - timedelta(days=today.weekday())}-weekly"
    else:
        since, until, kind = args.since, args.until or today, "scan"
        name = f"{since}-scan" if since == until else f"{since}-to-{until}-scan"
    return kind, args.run_name or name, since, until


def scan(args) -> Path:
    """Fetch the followed shows and the people search for one window into a run folder, then queue transcribe."""
    now = datetime.now(timezone.utc)
    kind, name, since, until = scan_plan(args, now)
    start, end = window(since, until, now)
    days = (end - start).total_seconds() / 86400
    python = None if args.no_transcribe else whisper_python()  # fail fast, before the slow fetch
    sources, t3_cap = load_sources(args.sources)
    if args.only:
        sources = [s for s in sources if s.id in args.only.split(",")]
    events.name_run(name)
    run_dir = Path(args.runs) / name
    run_dir.mkdir(parents=True, exist_ok=True)
    if pid := transcriber(run_dir):
        raise SystemExit(f"[scan] {run_dir / 'transcribe.lock'} held by running transcribe pid {pid}; wait for it to finish, then rerun")
    path = run_dir / "manifest.json"
    prior = json.loads(path.read_text()) if path.exists() else None
    span = {"since": since.isoformat(), "until": until.isoformat()}
    if prior and prior.get("kind") != kind:
        raise SystemExit(f"[scan] {run_dir} is a {prior.get('kind') or 'kind-less'} run, not a {kind} run; pick another name")
    if prior and {k: (prior.get("window") or {}).get(k) for k in span} != span:
        raise SystemExit(f"[scan] {run_dir} covers {prior.get('window')}, not {span}; pick another name")
    known = same.load(run_dir.parent.parent)
    have = {known.get(e["episode_id"], e["episode_id"]) for e in (prior or {}).get("episodes", [])}
    if prior:
        print(f"[run] {run_dir} exists ({len(have)} episodes); adding only new ones")
    manifest = {"run_at": now.isoformat(timespec="seconds"), "kind": kind,
                "window": {**span, "start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds")},
                "episodes": [], "skipped_seen": []}
    print(f"[scan] {kind} {since} to {until} (Pacific): {len(sources)} sources" + (" and the people search" if args.people else ""))
    from .timing import apply as timing_apply

    timing_apply(manifest, "fetch", "start", now.isoformat(timespec="seconds"))
    health = {}
    spans = timing.current()
    with ThreadPoolExecutor(2) as pool:
        feeds = pool.submit(timed, spans, "discover", discover, sources, end, days, t3_cap, per_source=args.per_source,
                            health=health)
        found = (pool.submit(timed, spans, "people", discover_people, load_people(args.people), end, days, [], args.per_person)
                 if args.people else None)
        eps = feeds.result()
        person_eps, people = found.result() if found else ([], None)
    with timing.span("match"):
        if people is not None:
            manifest["people"] = people
        apply_source_tiers(person_eps, load_sources(args.sources)[0])
        eps += [p for p in person_eps if not any(same_episode(p, e) for e in eps)]
        manifest["sources"] = health
        manifest["excluded"] = []
        keep_reruns = getattr(args, "include_reruns", False)
        limit = end + timedelta(hours=1) if end == now else end  # a feed may stamp an episode released now a little ahead
        for e in list(eps):
            why = "outside window" if not start <= e.published_at < limit else (
                "rerun" if is_rerun(e.title, e.description) and not keep_reruns else None)
            if why:
                eps.remove(e)
                manifest["excluded"].append({"episode_id": e.id, "title": e.title, "published": e.published_at.isoformat(), "why": why})
                print(f"[window] skip {why}: {e.title[:60]}")
        budget = Budget(args.whisper_minutes or 0, args.whisper_per_episode)
        news_ids = {s.id for s in sources if s.news}
        eps.sort(key=lambda e: (e.source_id.startswith("person:"), e.tier, -e.published_at.timestamp()))
        todo, queued = [], set()
        for ep in eps:
            kept = known.get(ep.id, ep.id)
            if kept in have:
                continue
            if getattr(args, "youtube_mirror", False) and "youtube_mirror" not in (ep.methods or []):
                ep.methods = [m for m in (ep.methods or ["podcast_transcript", "whisper"]) if m != "whisper"] + \
                    ["youtube_mirror", "whisper"]
            if kept in queued or any(same_episode(ep, k) for k in todo):
                manifest["skipped_seen"].append(ep.id)
                print(f"[dedupe] skip {ep.id}")
                continue
            queued.add(kept)
            todo.append(ep)
    # Transcript lookups are network-bound and independent, so run them side by side. Whisper is CPU-bound and shares the
    # budget, so a run that may whisper stays sequential.
    workers = 1 if args.whisper_minutes else min(4, max(1, len(todo)))
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda ep: timed(spans, None, safe_transcript, ep, budget), todo))
    for ep, (segs, tsrc) in zip(todo, results):
        row = write_episode(run_dir, ep, segs, None if tsrc == FAILED else tsrc, getattr(args, "min_transcript_chars", MIN_TRANSCRIPT_CHARS))
        row["news"] = ep.source_id in news_ids
        manifest["episodes"].append(row)
    manifest["whisper_minutes"] = round(budget.used / 60, 1)
    timing_apply(manifest, "fetch", "end")
    new = manifest

    def apply(m):
        if m is new:
            return
        ids = {e["episode_id"] for e in m.setdefault("episodes", [])}
        m["episodes"] += [r for r in new["episodes"] if r["episode_id"] not in ids]
        ids |= {r["episode_id"] for r in new["episodes"]}
        seen = set(m.setdefault("skipped_seen", []))
        m["skipped_seen"] += [i for i in dict.fromkeys(new["skipped_seen"]) if i not in seen and i not in ids]
        gone = {x["episode_id"] for x in m.setdefault("excluded", [])}
        m["excluded"] += [x for x in new["excluded"] if x["episode_id"] not in gone and x["episode_id"] not in ids]
        m["whisper_minutes"] = round(m.get("whisper_minutes", 0) + budget.used / 60, 1)
        m["window"]["end"] = max(m["window"].get("end", ""), new["window"]["end"])
        m["sources"] = new["sources"]
        if "people" in new:
            m["people"] = new["people"]
        if not (m.get("timing", {}).get("fetch") or {}).get("end"):
            timing_apply(m, "fetch", "start", new["timing"]["fetch"]["start"])
            timing_apply(m, "fetch", "end", new["timing"]["fetch"]["end"])

    final = update_manifest(path, apply, lambda: new)
    print(f"[run] {run_dir} ({len(final['episodes'])} episodes, +{len(new['episodes'])} new)")
    bad = [f"{k} ({v['error']})" for k, v in health.items() if v.get("error")]
    print(f"[scan] source errors {len(bad)}/{len(health)}" + (f": {'; '.join(bad)}" if bad else ""))
    events.note(episodes=len(final["episodes"]), new=len(new["episodes"]), skipped_seen=len(new["skipped_seen"]),
                sources=len(health), source_errors=len(bad))
    if args.no_transcribe:
        same.record_run(run_dir)
        print(f"[scan] transcribe later: sigma transcribe {run_dir}")
    else:
        pid = queue_transcribe(run_dir, args.minutes, python, args.news, args.top, args.people or None, not args.no_tier1_floor)
        print(f"[scan] transcribe queued pid={pid} log={run_dir / 'transcribe.log'}")
    print(f"[scan] next: sigma status {run_dir}")
    return run_dir


def error_text(exc: Exception) -> str:
    """'Type: message' for the failure record: the first 200 and last 300 characters of a long message (a command line
    runs long and its reason comes last), then the tail of a failed subprocess's stderr, which holds the real reason."""
    msg = str(exc)
    if len(msg) > 500:
        msg = f"{msg[:200]} ... {msg[-300:]}"
    err = getattr(exc, "stderr", None)
    err = err.decode(errors="replace") if isinstance(err, bytes) else err
    return f"{type(exc).__name__}: {msg}" + (f" | stderr: {err.strip()[-300:]}" if err and err.strip() else "")


def episode_event(run_dir: Path, e: dict, ok: bool, wall: float, used: float, budget, tsrc: str | None, rec: dict | None,
                  t: dict | None = None) -> None:
    """One event line for an episode the transcribe loop is done with: `ok` with a transcript, `fail` without."""
    events.emit("transcribe_episode", run_dir.name, "ok" if ok else "fail", wall,
                n={"minutes": round(used / 60, 1), "budget_used": round(budget.used / 60, 1),
                   **({"attempts": rec["attempts"]} if rec else {})},
                err=None if ok else str((rec or {}).get("error") or e.get("whisper_error") or "")[-events.ERR_CHARS:],  # the reason is last
                ref={"episode": e["episode_id"], **({"source": tsrc} if tsrc else {})}, t=t)


def record_failure(run_dir: Path, manifest: dict, e: dict, exc: Exception) -> dict:
    """Append to manifest['failures'] and transcribe.failed.log (one JSON line per failure)."""
    from .timing import now_iso
    from .whisper import DownloadError

    rec = {"at": now_iso(), "episode_id": e["episode_id"], "title": e.get("title", "")[:120], "stage": "transcribe",
           "error": str(exc) if isinstance(exc, DownloadError) else error_text(exc),
           "attempts": getattr(exc, "attempts", 1), "errors": getattr(exc, "errors", [type(exc).__name__]),
           "transient": getattr(exc, "transient", None)}
    manifest.setdefault("failures", []).append(rec)
    with open(run_dir / "transcribe.failed.log", "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    log(f"FAILED {e['episode_id']} after {rec['attempts']} attempt(s): {rec['error']}")
    return rec


def decoded_unusable(e: dict) -> bool:
    """The audio was read and gave too little text or is in another language, so another attempt gives the same result
    (--retry-errors forces one). Any other whisper_error, such as a failed download, is retried by the next transcribe run."""
    return e.get("whisper_error") in ("short", "empty", "WrongLanguage")


def skip_reason(e: dict, *, top: int, skip_news: bool, reruns: bool, retry: bool, tried: set, yt_left: set, budget) -> str | None:
    """Why an episode has no transcript after a transcribe run, in words the status page and the selector can show.
    None when it has one. Every episode without a transcript gets a reason: an unexplained gap looks like a bug."""
    if e.get("has_transcript"):
        return None
    if cut := partial(e):
        return f"{cut}: the audio budget ran out; left for the next transcribe run"
    tri, why = e.get("triage") or {}, (e.get("triage") or {}).get("reasons") or []
    if e.get("rerun") and not reruns:
        return "rerun of an earlier episode; not whispered (--include-reruns)"
    if skip_news and is_news(e):
        return "news or market-recap show; not whispered (--news)"
    if not can_whisper(e):
        return "no audio or YouTube source to transcribe"
    clip = next((r for r in why if r.startswith("clip of")), None)
    if clip or any(r.startswith("off-domain") for r in why):
        return f"not whispered: {clip or 'off-domain namesake'}"
    if decoded_unusable(e) and e["episode_id"] not in tried and not retry:
        return f"an earlier whisper attempt failed ({e['whisper_error']}); not retried (--retry-errors)"
    if e.get("whisper_error"):
        return f"whisper failed: {e['whisper_error']}"
    if top and tri.get("whisper") is False:
        return f"triage cap: rank {tri.get('rank')} (score {tri.get('score')}) is below the top {top}; rerun with a larger --top"
    if e["episode_id"] in yt_left:
        return "YouTube bot check; left for the next transcribe run"
    if e["episode_id"] not in tried:
        return f"audio budget used up ({round(budget.used / 60)} of {round((budget.used + budget.left) / 60)} min); left for the next transcribe run"
    return "not transcribed"


def transcribe_run(args) -> Path:
    from . import whisper
    from .triage import candidates, triage, verdict

    run_dir = Path(args.run)
    path = run_dir / "manifest.json"
    budget = Budget(args.minutes, args.per_episode)
    retry, reruns = getattr(args, "retry_errors", False), getattr(args, "include_reruns", False)
    min_chars, tried = getattr(args, "min_transcript_chars", MIN_TRANSCRIPT_CHARS), set()
    kind = json.loads(path.read_text()).get("kind") if path.exists() else None
    custom, scan = kind == "custom", kind == "scan"  # a custom run wants every pick, no triage; a scan wants every episode, triage only orders and sets clips aside
    if not whisper.available():
        raise SystemExit(f"[transcribe] neither mlx_audio nor faster_whisper is importable from {sys.executable}; "
                         "run with the venv that has one (.venv/bin/sigma) or set SIGMA_PYTHON")
    try:
        model = whisper.model_name()
    except ValueError as exc:
        raise SystemExit(f"[transcribe] {exc}")
    # News and market-recap shows are not whispered unless asked (--news): their audio is mostly wasted GPU time.
    # A free transcript is still kept, and a custom run's picks and every scan episode are always wanted.
    skip_news = not (custom or scan) and not getattr(args, "news", False)
    lock = take_run(run_dir)
    (run_dir / "transcribe.queued").unlink(missing_ok=True)
    reuse = ReuseIndex(run_dir.parent, exclude=run_dir)
    from .timing import apply as timing_apply, restore as timing_restore

    top = 0 if custom or scan else getattr(args, "top", 0) or 0
    prior_timing: dict = {}

    def start(m):
        prior_timing.update(json.loads(json.dumps((m.get("timing") or {}).get("transcribe") or {})))
        timing_apply(refresh_flags(m, run_dir, min_chars), "transcribe", "start")
        if scan or (top and (getattr(args, "retriage", False) or any(verdict(e) is None for e in candidates(m["episodes"])))):
            people = load_people(args.people) if getattr(args, "people", None) and Path(args.people).exists() else []
            floor = not getattr(args, "no_tier1_floor", False)
            picked = triage(m, people, None if scan else top, is_news=is_news, run_dir=run_dir, tier1_floor=floor)
            log(f"triage: whisper {len(picked)} of {m['triage']['candidates']} " + ("(no cap; clips and off-domain set aside)" if scan else
                f"(top {top} + core people{' + tier-1 floor' if floor else ''})"))

    prefetched: dict[str, whisper.Prefetch] = {}  # audio downloads while the current episode transcribes
    first = getattr(args, "first", None) or []
    first = [i.strip() for i in first.split(",")] if isinstance(first, str) else list(first)
    # After a bot check, YouTube-only episodes go behind the podcast audio; after YT_BLOCKS of them, only captions are tried.
    yt_blocks, yt_left, done_ok, done_fail = 0, set(), 0, 0
    log(f"backend {whisper.backend()} model {model} language {whisper.language()}")
    try:
        update_manifest(path, start)
        while True:
            manifest = json.loads(path.read_text())  # re-read every pass: picks that `custom-run` adds while this runs are taken up
            todo = [e for e in manifest["episodes"] if not e["has_transcript"] and can_whisper(e)
                    and e["episode_id"] not in tried and (retry or not decoded_unusable(e))
                    and not (e.get("rerun") and not reruns) and not (skip_news and is_news(e))
                    and (not (top or scan) or verdict(e) is True)]
            todo.sort(key=lambda e: (is_news(e), -e.get("triage", {}).get("score", 0),
                                     not e.get("source_tag", "").startswith("person:"), e["episode_id"]))
            if yt_blocks:
                todo.sort(key=lambda e: not e.get("audio_url"))
            todo.sort(key=lambda e: first.index(e["episode_id"]) if e["episode_id"] in first else len(first))
            if not todo or budget.take() < 60:
                break
            with timing.collect() as spans:
                e = todo[0]
                before, fails, rec, t_ep = dict(e), {}, None, time.monotonic()
                tried.add(e["episode_id"])
                e.pop("whisper_error", None)
                log(f"start {e['episode_id']} ({len(todo)} left, {round(budget.left / 60)} min budget) {e['title'][:60]}")
                with timing.span("lookup_transcript"):
                    hit = reuse.find(e)
                pf = prefetched.pop(e["episode_id"], None)
                if whisper.PREFETCH and budget.left >= 120:
                    prefetch_ahead(prefetched, todo[1:], reuse, youtube=not yt_blocks)
                asked = True
                try:
                    if hit:
                        segs, tsrc, used = hit[0], hit[1], 0.0
                        fields = {k: hit[4][k] for k in ("media_seconds", "transcript_complete") if k in hit[4]}
                        log(f"reuse {e['episode_id']} from {hit[2]}")
                        if pf:
                            pf.cleanup()
                        if hit[3]:
                            e["transcript_url"] = hit[3]
                    else:
                        t0 = time.monotonic()
                        if e.get("audio_url"):
                            segs, used, media = whisper.transcribe_prefetched(pf, budget) if pf else whisper.transcribe(e["audio_url"], budget)
                            tsrc = whisper.label(used)
                            fields = whisper_fields(media, whisper.complete(used, media))
                        else:  # YouTube-only: same label get_transcript's youtube_audio path writes
                            try:
                                if not pf and yt_blocks >= YT_BLOCKS:
                                    asked = False
                                    raise whisper.YouTubeBlocked(f"YouTube bot check; audio of {e['youtube_id']} not requested")
                                segs, used, media = (whisper.transcribe_prefetched(pf, budget) if pf
                                                     else whisper.transcribe_youtube(e["youtube_id"], budget))
                                tsrc = whisper.label(used, ", youtube audio")
                                fields = whisper_fields(media, whisper.complete(used, media))
                            except (subprocess.CalledProcessError, whisper.YouTubeBlocked) as exc:
                                yt_blocks += asked and isinstance(exc, whisper.YouTubeBlocked)
                                with timing.span("captions_fallback"):
                                    segs = from_youtube(e["youtube_id"])
                                used, media = 0.0, None
                                if not segs or is_fallback(segs, min_chars):
                                    raise
                                tsrc, fields = "youtube-captions", {}
                                e["transcript_url"] = f"https://www.youtube.com/watch?v={e['youtube_id']}"
                                log(f"YouTube audio failed for {e['episode_id']} ({type(exc).__name__}); using captions")
                        log(f"transcribed {round(used / 60)} of {round((media or 0) / 60)} audio min in {round(time.monotonic() - t0)} s wall")
                except Exception as exc:
                    if not asked:
                        yt_left.add(e["episode_id"])
                        events.emit("transcribe_episode", run_dir.name, "skip", time.monotonic() - t_ep, err="YouTube bot check",
                                    ref={"episode": e["episode_id"]}, t=spans.sums)
                        log(f"YouTube bot check: {e['episode_id']} left for the next transcribe run")
                        continue
                    segs, tsrc, used, fields = None, None, 0.0, {}
                    e["whisper_error"] = str(exc) if isinstance(exc, whisper.DownloadError) else type(exc).__name__
                    rec = record_failure(run_dir, fails, e, exc)
                if segs and is_fallback(segs, min_chars):
                    segs, e["whisper_error"] = None, "short"
                if segs:
                    md = run_dir / e["file"]
                    md.write_text(with_transcript(md.read_text(), segs, tsrc, fields))
                    for k in ("media_seconds", "transcript_complete"):
                        e.pop(k, None)
                    e.update(has_transcript=fields.get("transcript_complete") is not False, transcript_source=tsrc,
                             transcript_minutes=round(segs[-1]["start"] / 60), fallback_text=False,
                             transcript_chars=transcript_chars(segs), **fields)
                elif not e.get("whisper_error"):
                    e["whisper_error"] = "empty"
                changed = {k: v for k, v in e.items() if k not in before or before[k] != v}
                dropped = [k for k in before if k not in e]

                def apply(m):  # only this iteration's changes, onto the fresh manifest
                    for row in m["episodes"]:
                        if row["episode_id"] == e["episode_id"]:
                            row.update(changed)
                            for k in dropped:
                                row.pop(k, None)
                    m["whisper_minutes"] = round(m.get("whisper_minutes", 0) + (used if segs else 0) / 60, 1)
                    if fails:
                        m.setdefault("failures", []).extend(fails["failures"])

                update_manifest(path, apply)
                episode_event(run_dir, e, bool(segs), time.monotonic() - t_ep, used, budget, tsrc, rec, t=spans.sums)
                done_ok, done_fail = done_ok + bool(segs), done_fail + (not segs)
                log(f"done {e['episode_id']} {tsrc or e.get('whisper_error')}")
    finally:
        for pf in prefetched.values():
            pf.cleanup()

        def finish(m):
            if done_ok + done_fail == 0 and prior_timing.get("end"):
                timing_restore(m, "transcribe", prior_timing)
            else:
                timing_apply(m, "transcribe", "end")
            for row in m["episodes"]:
                why = skip_reason(row, top=top, skip_news=skip_news, reruns=reruns, retry=retry, tried=tried, yt_left=yt_left, budget=budget)
                row.pop("transcribe_skip", None)
                if why:
                    row["transcribe_skip"] = why

        try:
            update_manifest(path, finish)
        except (OSError, ValueError):
            pass
        os.close(lock)
    events.note(transcribed=done_ok, failed=done_fail, whisper_min=round(budget.used / 60, 1))
    log(f"finished, {round(budget.used / 60, 1)} min used")
    return run_dir


def prefetch_ahead(prefetched: dict, upcoming: list[dict], reuse: ReuseIndex, youtube: bool) -> None:
    from . import whisper

    for e in upcoming[:PREFETCH_AHEAD + 1]:
        if e["episode_id"] in prefetched or reuse.find(e):
            continue
        same_kind = sum(bool(pf.url) == bool(e.get("audio_url")) for pf in prefetched.values())
        if e.get("audio_url") and same_kind < PREFETCH_AHEAD:
            prefetched[e["episode_id"]] = whisper.Prefetch(e["audio_url"])
        elif not e.get("audio_url") and youtube and not same_kind:
            prefetched[e["episode_id"]] = whisper.Prefetch(video_id=e["youtube_id"])


NEWS = re.compile(r"halftime|squawk|power lunch|closing bell|fast money|mad money|news briefing|morning briefing|"
                  r"the exchange|worldwide exchange|markets daily|bloomberg surveillance", re.I)


def is_news(e: dict) -> bool:
    return bool(e.get("news")) or bool(NEWS.search(f"{e.get('source', '')} {e.get('source_tag', '')}"))


def take_run(run_dir: Path) -> int:
    """Hold the run's transcribe.lock for the life of this process (the kernel frees it when the process dies), with this
    pid written in it for `sigma status`. A second transcribe of the run stops."""
    import fcntl

    fd = os.open(run_dir / "transcribe.lock", os.O_RDWR | os.O_CREAT, 0o644)
    for _ in range(10):  # transcriber() in `sigma status` holds a shared lock for an instant
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            time.sleep(0.05)
    else:
        pid = os.read(fd, 32).decode(errors="replace").strip() or "?"
        os.close(fd)
        raise SystemExit(f"[transcribe] {run_dir / 'transcribe.lock'} held by running pid {pid}")
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd


def transcriber(run_dir: Path) -> str | None:
    """Pid of the transcribe holding the run's lock ("?" before it has written it), else None."""
    import fcntl

    try:
        fd = os.open(run_dir / "transcribe.lock", os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return None
    except BlockingIOError:
        return os.read(fd, 32).decode(errors="replace").strip() or "?"
    finally:
        os.close(fd)


def segments_from_md(text: str) -> list[dict]:
    def parse_ts(t: str) -> float:
        sec = 0
        for part in t.split(":"):
            sec = sec * 60 + int(part)
        return float(sec)

    body = text.partition("## Transcript")[2]
    out = []
    for line in body.splitlines():
        m = re.match(r"^\[([\d:]+)\]\s*(.*)$", line)
        if m:
            out.append({"start": parse_ts(m.group(1)), "speaker": None, "text": m.group(2)})
    return out


class ReuseIndex:
    """Transcripts already made in other run folders, keyed by episode id, enclosure and YouTube video."""

    def __init__(self, runs: Path, exclude: Path | None = None):
        self.by: dict[str, list] = {}
        self.identities = {}
        self.same = same.load(runs.parent)
        for mp in sorted(runs.glob("*/manifest.json")):
            if exclude and mp.parent.resolve() == exclude.resolve():
                continue
            try:
                eps = json.loads(mp.read_text()).get("episodes", [])
            except (OSError, ValueError):
                continue
            for e in eps:
                for k in self.keys(e):
                    self.identities.setdefault(k, e)
                if e.get("has_transcript"):
                    for k in self.keys(e):
                        self.by.setdefault(k, []).append((mp.parent, e))
        for eid, rows in exported_links(runs.parent).items():
            if saved := self.identities.get(f"id:{eid}"):
                for k in (k for row in rows for k in self.apple_keys(row.get("apple_url"))):
                    self.identities.setdefault(k, saved)

    @staticmethod
    def apple_keys(*urls: str | None) -> list[str]:
        return [f"id:apple:{link[1]}" for url in urls if url and (link := xlinks.classify(url)) and link[0] == "apple"]

    @staticmethod
    def keys(e: dict) -> list[str]:
        ks = [f"id:{e['episode_id']}"]
        if video := e.get("youtube_id") or (e["episode_id"][3:] if e["episode_id"].startswith("yt:") else None):
            ks.append(f"youtube:{video}")
        if norm_audio(e.get("audio_url")):
            ks.append(f"audio:{norm_audio(e.get('audio_url'))}")
        return ks + ReuseIndex.apple_keys(e.get("url"), (e.get("listen_links") or {}).get("apple_url"))

    def kept(self, eid: str) -> str:
        return self.same.get(eid, eid)

    def identity(self, e: dict):
        """The saved row e names: by its own id, video, enclosure or Apple page (saved with it or found at export), and from a
        copy to the episode kept."""
        row = next((self.identities[k] for k in self.keys(e) if k in self.identities), None)
        return row and self.identities.get(f"id:{self.kept(row['episode_id'])}", row)

    def best(self, e: dict) -> Copy | None:
        """The fullest complete copy of this episode's own media (sigma.transcripts.choose) long enough to stand as its
        transcript."""
        seen, copies = set(), []
        for k in self.keys(e):
            for d, old in self.by.get(k, []):
                if (d, old["file"]) in seen:
                    continue
                seen.add((d, old["file"]))
                if (c := copy_of(d, old)) and transcript_chars(segments_from_md(c.path.read_text())) >= MIN_TRANSCRIPT_CHARS:
                    copies.append(c)
        copies.sort(key=lambda c: c.run)
        return choose(copies, e)[0]

    def locate(self, e: dict):
        """(run folder, manifest row) of the copy `find` would reuse, else None."""
        c = self.best(e)
        return (c.path.parent, c.row) if c else None

    def find(self, e: dict):
        """(segments, transcript_source, run/file, transcript_url, manifest row) of the copy to reuse, else None."""
        c = self.best(e)
        if not c:
            return None
        old = c.row
        return segments_from_md(c.path.read_text()), old["transcript_source"], f"{c.run}/{old['file']}", old.get("transcript_url"), old


def refresh_flags(manifest: dict, run_dir: Path, min_chars: int) -> dict:
    for e in manifest["episodes"]:
        md = run_dir / e["file"]
        head, _, body = (md.read_text() if md.exists() else "").partition("## Transcript")
        text = re.sub(r"^\[[\d:]+\]\s*", "", body, flags=re.M).strip()
        e.setdefault("rerun", is_rerun(e["title"], head.partition("## Description")[2]))
        if e["has_transcript"] and len(text) < min_chars:
            e.update(has_transcript=False, fallback_text=True, fallback_from=e["transcript_source"],
                     transcript_source="fallback", transcript_chars=len(text), transcript_minutes=0)
            e.pop("whisper_error", None)
            log(f"fallback {e['episode_id']} ({len(text)} chars) {e['title'][:60]}")
    return manifest


def log(msg: str) -> None:
    print(f"[transcribe] {datetime.now().strftime('%H:%M:%S')} {msg}", flush=True)


def with_transcript(md: str, segs: list[dict], tsrc: str, fields: dict | None = None) -> str:
    head, _, _ = md.partition("## Transcript")
    head = re.sub(r"^(media_seconds|transcript_complete): .*\n", "", head, flags=re.M)
    extra = "".join(f"\n{k}: {str(v).lower() if isinstance(v, bool) else v}" for k, v in (fields or {}).items())
    head = re.sub(r"^transcript_source: .*$", lambda m: f"transcript_source: {tsrc}{extra}", head, count=1, flags=re.M)
    lines = [f"[{fmt_ts(s['start'])}] {s['speaker'] + ': ' if s.get('speaker') else ''}{s['text']}" for s in segs]
    return head + "## Transcript\n\n" + "\n".join(lines) + "\n"


ROOT = Path(__file__).resolve().parent.parent


def has_whisper(python: str) -> bool:
    import subprocess

    try:
        code = "import sys, sigma.whisper as w; sys.exit(0 if w.available() else 1)"  # mlx or faster, per SIGMA_WHISPER_BACKEND
        return subprocess.run([python, "-c", code], capture_output=True, timeout=120,
                              cwd=ROOT).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def whisper_python() -> str:
    """Interpreter for the background transcribe: SIGMA_PYTHON, this one, then the repo .venv."""
    cands = [os.environ.get("SIGMA_PYTHON"), sys.executable, str(ROOT / ".venv" / "bin" / "python")]
    for c in dict.fromkeys(x for x in cands if x):
        if (c == sys.executable or Path(c).exists()) and has_whisper(c):
            return c
    raise SystemExit("[scan] no interpreter with mlx_audio or faster_whisper (tried " + ", ".join(x for x in cands if x) +
                     "). Install with `pip install -e '.[whisper]'` (Mac: `'.[whisper,mac]'`) or set SIGMA_PYTHON; rerun with --no-transcribe to skip.")


def queue_transcribe(run_dir: Path, minutes: float, python: str | None = None, news: bool = False,
                     top: int = DEFAULT_TOP, people: str | None = None, tier1_floor: bool = True) -> int:
    import subprocess

    cmd = [python or whisper_python(), "-m", "sigma.cli", "transcribe", str(run_dir), "--minutes", str(minutes)]
    if news:
        cmd.append("--news")
    cmd += ["--top", str(top)] + (["--people", str(people)] if people else []) + ([] if tier1_floor else ["--no-tier1-floor"])
    with open(run_dir / "transcribe.log", "a") as log_file:
        proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True,
                                cwd=Path(__file__).resolve().parent.parent)
    # The child takes transcribe.lock a moment after it starts; until then `status` reads this marker as "starting".
    (run_dir / "transcribe.queued").write_text(str(proc.pid))
    return proc.pid
