from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import events, verify
from .config import STYLES
from .fetch import DEFAULT_AUDIO_MINUTES, scan, transcribe_run
from .paths import data_root
from .people import people_file
from .triage import DEFAULT_TOP
from .whisper import BACKEND_CHOICES

ROOT = Path(__file__).resolve().parent.parent


def export(args) -> None:
    run_dir = Path(args.run).resolve()
    if (run_dir / "ranked.json").exists():
        check_ranked(run_dir, args.top)
    after_stage(run_dir, ingest=True, top=args.top, name=args.name)


def check_ranked(run_dir: Path, top: int | None) -> None:
    from . import ranked, report

    manifest_path = run_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        data = json.loads((run_dir / "ranked.json").read_text())
        warnings = ranked.validate(data, picks=ranked.owner_pick_ids(manifest))
    except (OSError, ValueError) as exc:
        sys.exit(f"[export] invalid: {exc}")
    errors, grounding = report.ranked_verify(data, run_dir)
    for w in warnings + grounding:
        print(f"[export] warning: {w}")
    errors += grounding
    if errors:
        sys.exit("\n".join(f"[export] invalid: {e}" for e in errors))
    from . import themes

    if (run_dir / themes.FILE).exists():
        _, theme_errors, theme_warnings = themes.check_run(run_dir, data, top)
        for w in theme_warnings:
            print(f"[export] warning: {w}")
        theme_errors += theme_warnings
        if theme_errors:
            sys.exit("\n".join(f"[export] invalid: {e}" for e in theme_errors))
        print(f"[export] {themes.FILE} ok")
    from . import published

    try:
        published.validate_claim_inputs(run_dir)
    except Exception as exc:
        sys.exit(f"[export] invalid: {exc}")


def after_stage(run_dir: Path, ingest: bool = False, top: int | None = None, name: str | None = None) -> None:
    """Export a finished run to data/published/ and load it into the library. themes.json evidence must sit in the top
    `top` ranked episodes."""
    if ingest and not os.environ.get("SIGMA_NO_PUBLISHED"):
        from . import published

        try:
            dest, files = published.export(run_dir, name=name, top=top)
            rel = dest.relative_to(ROOT) if dest.is_relative_to(ROOT) else dest
            print(f"[published] {rel}: {', '.join(files)}")
        except Exception as exc:
            events.note(export_failed=1)
            sys.exit(f"[published] invalid: not exported ({type(exc).__name__}: {exc})")
    if ingest:
        from . import published

        try:
            published.validate_claim_inputs(run_dir)
        except Exception as exc:
            sys.exit(f"[library] invalid: not ingested ({type(exc).__name__}: {exc})")
    if ingest and not os.environ.get("SIGMA_NO_LIBRARY"):
        from . import library

        try:
            r = library.ingest_run(run_dir)
            print(f"[library] {run_dir.name}: {r.get('claims', 0)} claims, {r.get('episodes', 0)} episodes")
            events.note(claims=r.get("claims", 0), episodes=r.get("episodes", 0))
        except Exception as exc:
            events.note(library_failed=1)
            print(f"[library] warning: not ingested ({type(exc).__name__}: {exc}); run sigma library ingest {run_dir}")


def transcribe_cmd(args) -> None:
    run_dir = transcribe_run(args)
    from . import same, voices, whisper

    same.record_run(run_dir)
    if whisper.backend() == "mlx" and not os.environ.get("SIGMA_NO_DIARIZE"):
        try:
            dstat = voices.diarize_run(run_dir)
            if dstat["diarized"]:
                print(f"[voices] {run_dir.name}: diarized {dstat['diarized']} unlabelled transcript(s) into voices.json")
        except Exception as exc:
            print(f"[voices] warning: diarization skipped ({type(exc).__name__}: {exc})")
    if os.environ.get("SIGMA_NO_LIBRARY"):
        return
    from . import library

    try:
        r = library.ingest_run(run_dir, with_claims=False)
        print(f"[library] {r['run']}: {r['episodes']} episodes, {r['chunks']} transcript chunks searchable")
    except Exception as exc:
        events.note(library_failed=1)
        print(f"[library] warning: transcripts not searchable ({type(exc).__name__}: {exc}); run sigma library ingest {run_dir}")


def links(args) -> None:
    from . import published

    try:
        r = published.relink(Path(args.run), name=args.name)
    except FileNotFoundError as exc:
        sys.exit(f"[links] {exc}")
    print(f"[links] published/{args.name or Path(args.run).resolve().name}: {r['episodes']} episodes listed, "
          f"without a link {r['before']} -> {r['after']}")


def record_speakers(run: Path) -> dict:
    from .people import load_people
    from .speakers import record_run

    path = people_file()
    return record_run(run, load_people(path) if path.exists() else [])


def speakers_cmd(args) -> None:
    import shutil

    from . import edit, voices

    run = Path(args.run)
    try:
        if args.read:
            if not shutil.which("codex"):
                sys.exit("[speakers] codex is not installed")
            edit.read_speakers(run, args.only, args.jobs)
        r = record_speakers(run)
        v = voices.record_run(run, sources_path=data_root() / "sources.yaml")
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        sys.exit(f"[speakers] {exc}")
    print(f"[speakers] {args.run}: {r['named']} of {r['episodes']} episodes name a speaker"
          + (f"; voices.json: {v['episodes']} episode(s), {v['named']} named, {v['unknown']} unknown" if v["episodes"] else ""))
    if (data_root() / "published" / run.resolve().name / "episodes.json").is_file():
        print(f"[speakers] published/{run.resolve().name} is out of date: run `sigma export {args.run}` before publishing")


def voices_cmd(args) -> None:
    import shutil

    from . import edit, voices

    run = Path(args.run)
    sources_p = data_root() / "sources.yaml"
    try:
        if args.voices_cmd == "check":
            checked = voices.load(run, sources_path=sources_p)
            unmapped = voices.missing(run)
            print(f"[voices] {args.run}: {len(checked)} episode(s) valid"
                  + (f"; {len(unmapped)} still missing from voices.json" if unmapped else "; all numbered episodes covered"))
            if unmapped and args.strict:
                sys.exit(1)
            return
        if args.voices_cmd == "diarize":
            stat = voices.diarize_run(run, args.only)
            print(f"[voices] {args.run}: diarized {stat['diarized']}, skipped {stat['skipped']}, failed {len(stat['failed'])}")
            for f in stat["failed"]:
                print(f"[voices] failed {f['episode_id']}: {f['reason']}", file=sys.stderr)
            return
        if not shutil.which("codex"):
            sys.exit("[voices] codex is not installed")
        ids = args.only or [r["episode_id"] for r in voices.missing(run)]
        if ids:
            edit.read_speakers(run, ids, args.jobs, effort=args.effort)
        r = record_speakers(run)
        v = voices.record_run(run, sources_path=sources_p)
        print(f"[voices] {args.run}: {v['episodes']} episode(s) in voices.json ({v['named']} named, {v['unknown']} unknown); "
              f"{r['named']} of {r['episodes']} manifest rows name a speaker")
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        sys.exit(f"[voices] {exc}")


def themes_check(args) -> None:
    from . import themes

    try:
        _, errors, warnings = themes.check_run(args.run, top=args.top)
    except FileNotFoundError as exc:
        sys.exit(f"[themes-check] {exc}; write it with prompts/themes.md")
    for w in warnings:
        print(f"[themes-check] warning: {w}")
    if errors:
        sys.exit("\n".join(f"[themes-check] invalid: {e}" for e in errors))
    print(f"[themes-check] {Path(args.run) / themes.FILE} ok (evidence inside the top {args.top})")


def rank_prep(args) -> None:
    from .rank import prep

    r = prep(Path(args.run), args.batches, rescore=args.rescore, eval_n=args.eval)
    print(f"[rank-prep] {r['to_score']} of {r['transcribed']} transcribed episodes to score in {r['batches']} batches under "
          f"{args.run}/rank; {r['stored']} keep their stored score ({r['without_transcript']} without a transcript are not "
          f"scored)." + (f" {r['unrated']} are on a subject that is not rated and are left out." if r["unrated"] else "") + (f" rank/eval-in.json: {r['eval']} stored episodes to re-score blind." if r["eval"] else "")
          + (f" {r['influencer_to_score']} of {r['influencer']} influencer episodes to score in {r['influencer_batches']} rank/influencer-N-in.json "
             f"batches (prompts/rank-influencer.md); {r['influencer_stored']} keep their stored score." if r["influencer"] else "")
          + " Give each file to a reader (prompts/rank.md); save its output as rank/<name>-out.json, then run rank-merge."
          + (f" Kept for review (`sigma score-audit`): {r['unverifiable']} stored scores with no transcript record, "
             f"{r['mismatch']} made on a materially different transcript." if r["unverifiable"] or r["mismatch"] else ""))


def stance_cmd(args) -> None:
    from . import stance

    try:
        if args.cmd == "stance-prep":
            r = stance.prep(args.run, args.x, Path(args.published), args.batch)
            events.note(items=r["items"], to_label=r["to_label"], batches=r["batches"], labelled=r["labelled"])
            print(f"[stance-prep] {r['label']}: {r['to_label']} of {r['items']} items to label"
                  + (f" and {r['market_only']} labelled ones to read for market targets only" if r["market_only"] else "")
                  + f" in {r['batches']} batches under {r['folder']}; {r['labelled']} already labelled. "
                  f"Give each in-N.json to a reader (prompts/stance.md); "
                  f"save its output as out-N.json, then run stance-merge.")
        else:
            r = stance.merge(args.run, args.x, Path(args.published))
            events.note(added=r["added"], labels=r["labels"], kept=r["kept"], left=r["left"])
            print(f"[stance-merge] {r['label']}: {r['added']} items added ({r['labels']} labels) to {r['dest']}, "
                  f"{r['kept']} already labelled and kept; {r['left']} items still unlabelled."
                  + (f" {r['threads']} threads recorded over posts labelled one by one." if r.get("threads") else ""))
    except stance.StanceError as exc:
        sys.exit("\n".join(f"[{args.cmd}] {line}" for line in str(exc).splitlines()))


def tickers_refresh_cmd(args) -> None:
    from . import tickers

    tickers.refresh_cmd(args)


def score_eval_cmd(args) -> None:
    from . import scoreeval

    flow = Path(args.flow)
    if args.eval_cmd == "pool":
        rows = scoreeval.pool(args.db)
        print(json.dumps(rows, indent=1, ensure_ascii=False) if args.json else
              "\n".join(f"{r['score']}  t{r['tier']}  {r['episode_id']}  {r['show']}: {r['title'][:70]}" for r in rows))
    elif args.eval_cmd == "prep":
        r = scoreeval.prep(flow, args.variant, Path(args.rubric), args.reps, args.size)
        print(f"[score-eval] {r['variant']}: {r['episodes']} gold episodes x {r['reps']} reps in {r['batches']} batches "
              f"under {flow / r['variant']}/in. Give each file to a fresh reader (the variant's rubric.md); save its output "
              f"as out/<name>-out.json, then run grade.")
    elif args.eval_cmd == "grade":
        s = scoreeval.grade(flow, args.variant)
        for p in s["problems"]:
            print(f"[score-eval] {p}")
        print(scoreeval.table(flow))
    else:
        print(scoreeval.table(flow))


def rank_check(args) -> None:
    from .rank import check_reader

    try:
        problems = check_reader(Path(args.out))
    except (ValueError, KeyError, FileNotFoundError) as exc:
        sys.exit(f"[rank-check] {exc}")
    if problems:
        sys.exit("\n".join(f"[rank-check] {p}" for p in problems))
    print(f"[rank-check] {args.out}: ok")


def rank_merge(args) -> None:
    from . import ranked
    from .rank import INFLUENCER_FILE, merge

    run = Path(args.run)
    man = json.loads((run / "manifest.json").read_text())
    try:
        data = merge(run, args.ranked_by, args.week_of)
        warnings = ranked.validate(data, picks=ranked.owner_pick_ids(man))
    except (ValueError, ranked.RankedError, FileNotFoundError) as exc:
        sys.exit(f"[rank-merge] {exc}")
    for w in warnings:
        print(f"[rank-merge] warning: {w}")
    try:
        record_speakers(run)
        from . import voices

        voices.record_run(run, sources_path=data_root() / "sources.yaml")
    except (ValueError, FileNotFoundError) as exc:
        sys.exit(f"[rank-merge] {exc}")
    out = run / "ranked.json"
    # A special issue's hand-added title and issue date survive a re-merge: losing them once listed a custom set as a weekly
    # dated by its oldest episode (2026-10-26).
    try:
        prev = json.loads(out.read_text()) if out.exists() else {}
    except ValueError:
        prev = {}
    if prev.get("title") and "title" not in data:
        data = {**data, "title": prev["title"], **({} if args.week_of else {"week_of": prev.get("week_of") or data["week_of"]})}
    out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"[rank-merge] {out} ({len(data['episodes'])} episodes). Next: sigma status {args.run}")
    events.note(scored=len(data["episodes"]))
    rank_dir = run / "rank"
    if any(rank_dir.glob("influencer-*-in.json")) or (rank_dir / "influencer-stored.json").exists():
        try:  # influencer episodes are scored under their own rubric and never enter the interview list above
            idata = merge(run, args.ranked_by, args.week_of, ranking=False, influencer=True)
            ranked.validate(idata, ranking=False)
        except (ValueError, ranked.RankedError, FileNotFoundError) as exc:
            sys.exit(f"[rank-merge] influencer: {exc}")
        (run / INFLUENCER_FILE).write_text(json.dumps(idata, indent=1, ensure_ascii=False) + "\n")
        print(f"[rank-merge] {run / INFLUENCER_FILE} ({len(idata['episodes'])} influencer episodes, scored apart from the ranking)")
    if os.environ.get("SIGMA_NO_LIBRARY"):
        return
    from . import library

    try:  # store the scores now, so a later run reuses them instead of reading the episodes again
        events.note(stored=library.ingest_run(run).get("episodes", 0))
        ev = run / "rank" / "eval-out.json"
        if ev.exists():
            d = library.record_eval(json.loads(ev.read_text()), run.name)
            (run / "rank" / "eval.json").write_text(json.dumps(d, indent=1) + "\n")
            events.note(eval_n=d.get("n", 0), eval_mean_abs=d.get("mean_abs", 0), eval_crossed=d.get("crossed", 0))
            print(f"[eval] {d.get('n', 0)} stored episodes re-scored blind: mean change {d.get('mean', 0):+}, "
                  f"mean absolute {d.get('mean_abs', 0)}, {d.get('within_1', 0)} within 1 point, "
                  f"{d.get('crossed', 0)} crossed the 6 bar. Stored scores are unchanged.")
    except Exception as exc:
        print(f"[library] warning: scores not stored ({type(exc).__name__}: {exc}); run sigma library ingest {run}")


def show_links(args) -> None:
    from . import showlinks

    path = Path(args.file)
    changed = showlinks.fill(Path(args.sources), path, set(args.only.split(",")) if args.only else None,
                              ytsearch=args.ytsearch)
    data = showlinks.load(path)
    for sid, got in changed.items():
        missing = [f for f in showlinks.FIELDS if not data[sid][f]]
        print(f"[show-links] {sid}: filled {', '.join(got) or '-'}; still blank {', '.join(missing) or '-'}")
    print(f"[show-links] {path} ({len(data)} shows). Edit any value to correct it; filled values are never overwritten.")


def find_cmd(args) -> None:
    from datetime import datetime, timezone

    from . import custom
    from .people import Person, load_people

    if not (args.person or args.query):
        sys.exit("[find] give at least one --person or --query")
    if args.role and not args.person:
        sys.exit("[find] --role goes with --person")
    known = {p.name.lower(): p for p in load_people(args.people)} if args.people and Path(args.people).exists() else {}
    people = [known.get(n.lower()) or Person(name=n, role=args.role or "", priority="watch", context=args.context or [])
              for n in args.person or []]
    if args.role or args.context:  # explicit flags win over the people.yaml entry
        people = [Person(**{**vars(p), **({"role": args.role} if args.role else {}),
                            **({"context": args.context} if args.context else {})}) for p in people]
    cands, errors = custom.search(people, args.query or [], datetime.now(timezone.utc), args.days, args.youtube, args.min_minutes)
    custom.mark_transcribed(cands, Path(args.runs))
    for e in errors:
        print(f"[find] warning: {e}", file=sys.stderr)
    if args.json:
        print(json.dumps(cands, indent=1, ensure_ascii=False))
    else:
        for c in cands:
            print(custom.line(c))
    free = sum(1 for c in cands if c["transcribed"])
    print(f"[find] {len(cands)} candidate(s) in the last {args.days} days, {free} already transcribed in {args.runs}"
          + (f"; {len(errors)} search(es) failed" if errors else ""), file=sys.stderr)


def custom_run_cmd(args) -> None:
    from . import custom, status as st

    run_dir = Path(args.runs) / args.name
    if url := args.url or args.notes_only:
        pick = custom.from_url(url, Path(args.runs), user_pick=bool(args.url),
                               sources=Path(args.sources) if args.sources else None)
        picks = [pick]
    else:
        picks = custom.load_picks(args.picks)
    if args.topic:
        from .entities import load

        if unknown := set(args.topic) - load().topic_names.keys():
            sys.exit(f"[custom-run] unknown topic ids {sorted(unknown)}; entities.json topic_names lists them")
        picks = [{**p, "topics": args.topic} for p in picks]
    r = custom.build_run(run_dir, picks, args.note, args.sources, new=args.new)
    n = len(json.loads((run_dir / "manifest.json").read_text())["episodes"])
    print(f"[custom-run] {run_dir}: +{r['added']} new ({r['reused']} reused a transcript from another run, "
          f"{len(r['skipped'])} already there), {n} episodes in total")
    info = st.inspect_run(run_dir)
    if info["stage"] == "transcribe" and info["next"]["type"] == "command":
        from .fetch import queue_transcribe

        pid = queue_transcribe(run_dir, DEFAULT_AUDIO_MINUTES)
        print(f"[custom-run] transcribe queued pid={pid} log={run_dir / 'transcribe.log'}")
        info = st.inspect_run(run_dir)
    print(st.render_text(info))


def timing_cmd(args) -> None:
    from . import timing

    if args.run:
        name = Path(args.run).name
        records, runs = events.read_events(run=name, last_days=None), [name]
    else:
        records = events.read_events()
        runs = timing.recent_runs(records, args.last)
        records = [r for r in records if r.get("run") in runs]
    if not records:
        sys.exit(f"[timing] no events for {args.run or 'any run in the last 14 days'} in {events.events_dir()}")
    summary = {"runs": runs, **timing.summarize(records)}
    print(json.dumps(summary, indent=2) if args.json else timing.render(summary))


def status_cmd(args) -> None:
    from . import status as st

    run = Path(args.run)
    info = st.inspect_run(run, arg=getattr(args, "label", None) or args.run, weekly=True if args.weekly else None)
    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
    else:
        print(st.render_text(info))


def score_audit_cmd(args) -> None:
    from . import scoreaudit

    report = scoreaudit.audit(data_root())
    print(json.dumps(report, indent=1, ensure_ascii=False) if args.json else scoreaudit.render(report))


def same_episodes_cmd(args) -> None:
    from . import same

    same.main(args, data_root())


def transcript_cmd(args) -> None:
    from . import transcripts

    found = transcripts.locate(data_root(), args.episode_id)
    if args.text:
        if not found["chosen"]:
            sys.exit(1)
        sys.stdout.write(transcripts.render_text(found, raw=args.raw))
        return
    print(json.dumps(found, indent=1, ensure_ascii=False) if args.json else transcripts.render(found))
    if not found["chosen"]:
        sys.exit(1)


def translate_audio_cmd(args) -> None:
    from tempfile import NamedTemporaryFile

    from . import whisper

    source = Path(args.audio)
    output = Path(args.out)
    if not source.is_file():
        sys.exit(f"audio file not found: {source}")
    if output.exists() or output.is_symlink():
        sys.exit(f"translation already exists: {output}")
    os.environ["SIGMA_WHISPER_LANGUAGE"] = args.language
    default = "mlx-community/whisper-large-v3-mlx" if whisper.backend() == "mlx" else "large-v3"
    os.environ.setdefault("SIGMA_WHISPER_MODEL", default)
    try:
        segments, duration = whisper.translate_file(str(source))
    except ValueError as error:
        sys.exit(str(error))
    if not segments or not duration:
        sys.exit("no timestamped English translation was produced")
    result = {"language": "en", "source_language": whisper.language(), "model": whisper.model_name(),
              "duration": duration, "segments": segments}
    staged = None
    try:
        with NamedTemporaryFile(dir=output.parent, mode="w", encoding="utf-8", delete=False) as file:
            staged = Path(file.name)
            json.dump(result, file, indent=1, ensure_ascii=False)
            file.write("\n")
        os.link(staged, output)
    except OSError as error:
        sys.exit(f"cannot save translation: {error}")
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    print(f"[translate-audio] {len(segments)} English segments from {duration / 60:.1f} minutes into {output}")


def doctor_cmd(args) -> None:
    from . import doctor

    rows = doctor.run_checks()
    for level, name, msg in rows:
        print(f"[doctor] {level:<4} {name}: {msg}")
    fails = sum(1 for r in rows if r[0] == "fail")
    print(f"[doctor] {len(rows) - fails - sum(1 for r in rows if r[0] == 'warn')} ok, "
          f"{sum(1 for r in rows if r[0] == 'warn')} warn, {fails} fail")
    if fails:
        sys.exit(1)


def x_cmd(args) -> None:
    from . import xdaily

    from . import xprune

    {"status": xdaily.status_cmd, "scan-check": xdaily.scan_check_cmd, "prep": xdaily.prep_cmd, "check": xdaily.check_cmd,
     "publish": xdaily.publish_cmd, "prune": xprune.prune_cmd}[args.x_cmd](args)


def source_cmd(args) -> None:
    from . import sources

    sources.add_cmd(args)


def edit_cmd(args) -> None:
    from . import edit

    edit.edit_cmd(args)


def entities_cmd(args) -> None:
    from . import entities, guide

    entities.check_cmd(args)
    try:
        guide.check(data_root(), data_root() / "runs")
    except ValueError as e:
        sys.exit(str(e))


def refresh_folder(args) -> None:
    """Keep the local library folder in step with the runs after any command that may have changed them."""
    changes = args.cmd in {"transcribe", "rank-merge", "export", "edit", "custom-run", "same-episodes", "links", "speakers", "voices"}
    if (changes or getattr(args, "lib_cmd", None) == "ingest") and not getattr(args, "dry_run", False):
        from . import library_map

        library_map.keep_current(data_root())


def run_then_refresh(command, args) -> None:
    """A command can save part of its work and then exit with an error, so the folder is refreshed either way."""
    try:
        command(args)
    except (Exception, SystemExit):
        refresh_folder(args)
        raise
    refresh_folder(args)


def library_cmd(args) -> None:
    from . import library

    if args.lib_cmd == "map":
        from . import library_map

        return library_map.main(data_root(), args.check)
    db = args.db or library.default_db()
    if args.lib_cmd != "ingest" and not Path(db).exists():
        sys.exit(f"[library] no library at {db}; run sigma library ingest runs/<name> (or --all) first")
    if args.lib_cmd == "ingest":
        dirs = library.run_dirs(args.runs) if args.all else [Path(r) for r in args.run]
        if not dirs:
            sys.exit("[library] no run folders given (pass runs/<name> or --all)")
        from . import published

        failed = []
        for d in dirs:
            problems = []
            try:
                published.validate_claim_inputs(d)
            except Exception as exc:
                problems.append(f"claims and scores not ingested ({type(exc).__name__}: {exc})")
            try:
                r = library.ingest_run(d, db, transcripts=not args.no_transcripts, with_claims=not problems)
                print(f"[library] {r['run']}: {r['episodes']} episodes, {r['claims']} claims, {r['chunks']} transcript chunks -> {db}")
            except Exception as exc:
                problems.append(f"transcripts not ingested ({type(exc).__name__}: {exc})")
            if problems:
                failed.append(f"[library] failed: {d.name}: {'; '.join(problems)}")
        if failed:
            sys.exit("\n".join([*failed, f"[library] {len(failed)} of {len(dirs)} runs failed"]))
    elif args.lib_cmd == "query":
        try:
            if args.transcripts:
                if not args.text:
                    sys.exit("[library] --transcripts needs --text")
                rows = library.search_transcripts(db, args.text, args.since, args.until, args.person, args.limit, args.show)
            else:
                rows = library.query_claims(db, args.ticker, args.person, args.text, args.since, args.until, args.limit, args.show)
        except ValueError as exc:
            sys.exit(f"[library] {exc}")
        if args.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False))
            return
        for r in rows:
            mm, ss = divmod(int(r["timestamp"] or 0), 60)
            if args.transcripts:
                body = f"[{mm}:{ss:02d}] {r['snippet']}"
            else:
                body = f"{r['speaker'] or 'unknown'} [{mm}:{ss:02d}] {r['text']}" + (f" ({', '.join(r['tickers'])})" if r["tickers"] else "")
            print(f"{r['published']} | {r['show']} | {r['title']}\n  {body}\n  {r['link']}")
        print(f"[library] {len(rows)} result(s)", file=sys.stderr)
    elif args.lib_cmd == "export":
        if args.out:
            with open(args.out, "w") as fh:
                n = library.export_jsonl(db, fh, args.since, args.until)
            print(f"[library] {n} claims -> {args.out}")
        else:
            library.export_jsonl(db, sys.stdout, args.since, args.until)
    else:
        print(json.dumps(library.stats(db), indent=1))


def pacific_day(value: str):
    from datetime import date

    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a YYYY-MM-DD date") from None


def add_scan_args(f) -> None:
    window = f.add_mutually_exclusive_group(required=True)
    window.add_argument("--since", type=pacific_day, metavar="YYYY-MM-DD", help="first Pacific day of the window")
    window.add_argument("--weekly", action="store_true",
                        help="the weekly issue: the 7 days before today plus today, run kind weekly, named <Monday>-weekly")
    f.add_argument("--until", type=pacific_day, metavar="YYYY-MM-DD",
                   help="with --since: last Pacific day of the window, inclusive (default: today, up to now)")
    f.add_argument("--sources", default=str(data_root() / "sources.yaml"))
    f.add_argument("--runs", default=str(data_root() / "runs"))
    f.add_argument("--only", help="comma-separated source ids")
    f.add_argument("--per-source", type=int, default=6, help="episodes kept per source in the window; the rest are listed in manifest sources.<id>.capped")
    f.add_argument("--people", default=str(people_file()), help="people watchlist; empty string disables")
    f.add_argument("--per-person", type=int, default=3)
    f.add_argument("--run-name", help="run folder name (default: <since>-to-<until>-scan, or <since>-scan for one day)")
    f.add_argument("--whisper-minutes", type=float, help="whisper minutes inside the scan (default 0; transcribe does the whispering)")
    f.add_argument("--whisper-per-episode", type=float, help="cap per episode in minutes (default: whole episode)")
    f.add_argument("--min-transcript-chars", type=int, default=5000, help="shorter text is flagged fallback, not a transcript")
    f.add_argument("--include-reruns", action="store_true", help="keep replays and re-airs")
    f.add_argument("--youtube-mirror", action="store_true",
                   help="for episodes without a feed transcript, search YouTube for the same episode and use its captions "
                        "(Mac/residential IP only; runs before whisper; for a machine where Whisper is slow, since the Mac "
                        "transcribes podcast audio first)")
    f.add_argument("--minutes", type=float, default=DEFAULT_AUDIO_MINUTES,
                   help="source-audio minutes for the queued transcribe (default: 3600; not wall-clock time)")
    f.add_argument("--no-transcribe", action="store_true", help="queue no transcribe; run `sigma transcribe <run>` yourself")
    f.add_argument("--news", action="store_true", help="weekly only: queued transcribe also whispers news shows, last (default: skip); a scan whispers them anyway")
    f.add_argument("--top", type=int, default=DEFAULT_TOP, help="weekly only: queued transcribe whispers only the top N by triage score, plus core people (0 = all); a scan has no cap")
    f.add_argument("--no-tier1-floor", action="store_true", help="queued transcribe: no extra whisper floor for tier-1 episodes")


def other_worktree(cwd: Path) -> Path | None:
    """The git worktree of this repository that `cwd` is in, when it is not the checkout this code runs from. The venv's
    `sigma` script always runs the main checkout, so in a worktree it tests the wrong code and writes the real data (a
    worker started a live daily run that way, 2026-10-27)."""
    for d in (cwd, *cwd.parents):
        if (d / ".git").exists():
            if d.resolve() == ROOT or not (d / ".git").is_file():
                return None
            gitdir = (d / ".git").read_text(encoding="utf-8", errors="replace")
            return d if str(ROOT / ".git" / "worktrees") in gitdir else None
    return None


def main(argv=None):
    if (argv := sys.argv[1:] if argv is None else list(argv))[:1] == ["event"]:
        return events.event_main(argv[1:])  # before the wrapper and the main parser: it must never fail or log itself
    return events.run_command(_main, argv)  # one event per command; the result, exit and output stay the command's own


def _main(argv=None):
    ap = argparse.ArgumentParser(prog="sigma")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan", help="fetch the followed podcasts and YouTube channels (sources.yaml) and the people search "
                                     "(people.yaml) published in a Pacific date range into a run folder, then queue transcribe")
    add_scan_args(sc)
    t = sub.add_parser("transcribe", help="whisper untranscribed episodes in a run folder; resumable, run it detached")
    t.add_argument("run")
    t.add_argument("--minutes", type=float, default=DEFAULT_AUDIO_MINUTES,
                   help="source-audio minutes to transcribe (default: 3600; not wall-clock time)")
    t.add_argument("--language", help="source language code for all new audio in this run, for example zh (default en)")
    t.add_argument("--first", action="extend", type=lambda value: [i.strip() for i in value.split(",") if i.strip()],
                   metavar="EPISODE_ID", help="episode IDs to transcribe before the rest; comma-separated or repeatable")
    ta = sub.add_parser("translate-audio", help="translate a local audio file into timestamped English JSON")
    ta.add_argument("audio")
    ta.add_argument("--language", required=True, help="source language code, for example zh")
    ta.add_argument("--out", required=True, help="new translation file; does not replace a source transcript")
    t.add_argument("--per-episode", type=float)
    t.add_argument("--retry-errors", action="store_true", help="also retry episodes whose audio was decoded but gave no usable transcript; a failed download is always retried")
    t.add_argument("--include-reruns", action="store_true")
    t.add_argument("--min-transcript-chars", type=int, default=5000)
    t.add_argument("--news", action="store_true", help="also whisper news/market-recap shows, last (default: skip them; a scan or custom run always does)")
    t.add_argument("--top", type=int, default=DEFAULT_TOP, help="triage: whisper only the top N by metadata score, plus core people (0 = all; a scan or custom run has no cap)")
    t.add_argument("--no-tier1-floor", action="store_true",
                   help="triage: do not also whisper every non-news, non-rerun tier-1 episode")
    t.add_argument("--people", default=str(people_file()))
    t.add_argument("--retriage", action="store_true", help="recompute triage even if the manifest already has it")
    fd = sub.add_parser("find", help="search iTunes and YouTube for candidate episodes (people and/or free text); creates no run")
    fd.add_argument("--person", action="append", help="person to look for; repeatable (people.yaml aliases and context apply)")
    fd.add_argument("--role", help="the --person's role, shown in the output")
    fd.add_argument("--context", action="append", help="for common names: a hit must mention one of these words; repeatable")
    fd.add_argument("--query", action="append", help="free-text episode search, e.g. a company name; repeatable")
    fd.add_argument("--days", type=int, default=30)
    fd.add_argument("--youtube", action=argparse.BooleanOptionalAction, default=True,
                    help="also search YouTube (default on; needs a residential IP, a block just yields no YouTube hits)")
    fd.add_argument("--min-minutes", type=int, default=20, help="drop anything shorter (default 20)")
    fd.add_argument("--json", action="store_true", help="a list of candidates that `custom-run --picks` reads as is")
    fd.add_argument("--people", default=str(people_file()))
    fd.add_argument("--runs", default=str(data_root() / "runs"), help="run folders searched for transcripts already made")
    cr = sub.add_parser("custom-run", help="build a one-off run from an episode URL or chosen candidates; queues transcription (set SIGMA_WHISPER_LANGUAGE for non-English audio)")
    cr.add_argument("name", help="run folder name under --runs")
    cr_input = cr.add_mutually_exclusive_group(required=True)
    cr_input.add_argument("--url", help="one YouTube or Apple episode URL, recorded as a user pick")
    cr_input.add_argument("--notes-only", metavar="URL", help="ingest a YouTube or Apple episode for private notes without marking it as a user pick")
    cr_input.add_argument("--picks", help="JSON list of candidates, as `find --json` prints them (filtered by the agent)")
    cr.add_argument("--topic", action="append", metavar="ID", help="what the episode is about, main subject first (repeat for more; ids from entities.json); an episode on a subject that is not rated is then never scored")
    cr.add_argument("--new", action="store_true", help="save it as its own episode even when its title, people, date and length match a saved one")
    cr.add_argument("--note", help="why this run exists; stored in the manifest")
    cr.add_argument("--runs", default=str(data_root() / "runs"))
    cr.add_argument("--sources", default=str(data_root() / "sources.yaml"), help="gives a pick the tier of its show (empty string: tier 2)")
    lk = sub.add_parser("links", help="look up again the listen links of every episode of a run already in data/published/<run>/ and update it in place")
    lk.add_argument("run")
    lk.add_argument("--name", help="the folder under data/published/ (default: the run folder's name)")
    sk = sub.add_parser("speakers", help="record who speaks in each episode of a run (the readers' speakers, checked against the text, with people.yaml profiles attached) in manifest.json")
    sk.add_argument("run")
    sk.add_argument("--read", action="store_true", help="first have Codex read each episode's description and transcript (prompts/speakers.md) into rank/speakers-<id>-out.json; the ones already read are skipped")
    sk.add_argument("--only", nargs="+", metavar="EPISODE_ID", help="with --read: read only these episodes, again")
    sk.add_argument("--jobs", type=int, default=4, help="with --read: Codex runs at a time")
    vc = sub.add_parser("voices", help="map numbered speakers in a run to grounded names or unknown reasons in voices.json")
    vsub = vc.add_subparsers(dest="voices_cmd", required=True)
    vck = vsub.add_parser("check", help="validate voices.json against source transcripts")
    vck.add_argument("run")
    vck.add_argument("--strict", action="store_true", help="exit 1 if any numbered episode is missing from voices.json")
    vrd = vsub.add_parser("read", help="have Codex identify speakers and voices (prompts/speakers.md) and write voices.json")
    vrd.add_argument("run")
    vrd.add_argument("--only", nargs="+", metavar="EPISODE_ID")
    vrd.add_argument("--jobs", type=int, default=4)
    vrd.add_argument("--effort", default="medium", choices=["low", "medium", "high"])
    vdr = vsub.add_parser("diarize", help="attach local Nemotron-3-Diarization turns in voices.json to unlabelled transcripts without modifying .md files")
    vdr.add_argument("run")
    vdr.add_argument("--only", nargs="+", metavar="EPISODE_ID")
    rp = sub.add_parser("rank-prep", help="condense transcripts the library has not scored and split them into reader batches")
    rp.add_argument("run")
    rp.add_argument("--batches", type=int, default=4)
    rp.add_argument("--rescore", action="store_true", help="score every episode again, ignoring stored scores")
    rp.add_argument("--eval", type=int, default=0, metavar="N", help="also write rank/eval-in.json: N stored episodes to re-score blind")
    rc = sub.add_parser("rank-check", help="check one reader output (rank/<name>-out.json) against the transcripts, as export and rank-merge will")
    rc.add_argument("out")
    rm = sub.add_parser("rank-merge", help="merge reader outputs and stored scores into ranked.json")
    rm.add_argument("run")
    rm.add_argument("--ranked-by", default="Claude")
    rm.add_argument("--week-of", help="YYYY-MM-DD (default: earliest published date in the run)")
    from .stance import BATCH

    sp = sub.add_parser("stance-prep", help="batch the claims (or the posts of an X day) that have no stance label yet for reader agents")
    sm = sub.add_parser("stance-merge", help="check the readers' stance labels and append them to data/published/")
    for q in (sp, sm):
        q.add_argument("run", nargs="?", help="run folder, e.g. data/runs/2026-10-26 (its claims come from data/published/<run>/)")
        q.add_argument("--x", metavar="DATE", help="label the scanned X posts of DATE instead of a run")
        q.add_argument("--published", default=str(data_root() / "published"))
    sp.add_argument("--batch", type=int, default=BATCH, help="most items per reader file")
    ai = sub.add_parser("signals-index", help="write data/published/signals/<date>.json and index.json: every Signals signal of the day (schema/signals-index.schema.json); never waits, names what is missing")
    ai.add_argument("date", nargs="?", help="the Pacific day, YYYY-MM-DD")
    ai.add_argument("--all", action="store_true", help="rebuild every day already in data/published/signals/ (after a prune of an earlier day)")
    ai.add_argument("--published", default=str(data_root() / "published"))
    tr = sub.add_parser("tickers-refresh", help="rebuild us-tickers.json (NYSE, Nasdaq, NYSE American, Cboe) from the SEC's list")
    tr.add_argument("--contact", help="contact address for the SEC's User-Agent (env SIGMA_SEC_CONTACT); never committed")
    tr.add_argument("--out", default=str(ROOT / "us-tickers.json"))
    se = sub.add_parser("score-eval", help="grade the scoring rubric against the gold set (see skills/score-eval)")
    ssub = se.add_subparsers(dest="eval_cmd", required=True)
    sflow = argparse.ArgumentParser(add_help=False)
    sflow.add_argument("--flow", default=str(data_root() / "score-eval"), help="eval folder (gold.jsonl, pairs.jsonl, variants)")
    spo = ssub.add_parser("pool", parents=[sflow], help="library episodes with a stored score and a transcript: gold candidates")
    spo.add_argument("--db")
    spo.add_argument("--json", action="store_true")
    spp = ssub.add_parser("prep", parents=[sflow], help="write blind reader batches of every gold episode for one variant")
    spp.add_argument("variant", help="baseline, v1, v2, ...")
    spp.add_argument("--rubric", default=str(ROOT / "prompts" / "rank.md"))
    spp.add_argument("--reps", type=int, default=2)
    spp.add_argument("--size", type=int, default=6, help="episodes per batch")
    sgr = ssub.add_parser("grade", parents=[sflow], help="grade a variant's reader outputs and print the status table")
    sgr.add_argument("variant")
    ssub.add_parser("table", parents=[sflow], help="status table over every graded variant")
    tc = sub.add_parser("themes-check", help="weekly: validate <run>/themes.json against ranked.json and the transcripts")
    tc.add_argument("run")
    tc.add_argument("--top", type=int, default=15, help="evidence must come from the top N ranked episodes (export's --top)")
    sl = sub.add_parser("show-links", help="fill blank per-podcast links (site, YouTube, Apple, Spotify) in show_links.yaml")
    sl.add_argument("--sources", default=str(data_root() / "sources.yaml"))
    sl.add_argument("--file", default=str(data_root() / "show_links.yaml"))
    sl.add_argument("--only", help="comma-separated source ids")
    sl.add_argument("--ytsearch", action="store_true", help="also search YouTube (yt-dlp) for blank channels; Mac/residential IP only")
    lib = sub.add_parser("library", help="durable insight library: ingest runs, query claims and transcripts, export")
    lsub = lib.add_subparsers(dest="lib_cmd", required=True)
    ldb = argparse.ArgumentParser(add_help=False)
    ldb.add_argument("--db", help="library database (default data/library.sqlite)")
    li = lsub.add_parser("ingest", parents=[ldb], help="add runs to the library (idempotent; replaces a run's rows)")
    li.add_argument("run", nargs="*", help="run folders, e.g. runs/2026-10-23")
    li.add_argument("--all", action="store_true", help="every folder under --runs")
    li.add_argument("--runs", default=str(data_root() / "runs"))
    li.add_argument("--no-transcripts", action="store_true", help="claims only; skip the transcript text index")
    lq = lsub.add_parser("query", parents=[ldb], help="find claims (or transcript passages with --transcripts)")
    lq.add_argument("--ticker")
    lq.add_argument("--person", help="speaker or episode title contains this")
    lq.add_argument("--show", help="podcast name contains this")
    lq.add_argument("--text", help="words to find; \"quote\" a phrase")
    lq.add_argument("--since", help="YYYY-MM-DD, by episode publish date")
    lq.add_argument("--until")
    lq.add_argument("--limit", type=int, default=20)
    lq.add_argument("--transcripts", action="store_true", help="search transcript text (needs --text)")
    lq.add_argument("--json", action="store_true")
    le = lsub.add_parser("export", parents=[ldb], help="all claims as JSON lines")
    le.add_argument("--since")
    le.add_argument("--until")
    le.add_argument("--out", help="file (default stdout)")
    lsub.add_parser("stats", parents=[ldb], help="what the library holds")
    lm = lsub.add_parser("map", help="write <data root>/library: one entry file, then subjects, shows and people, then a map of each recording that points at transcript lines")
    lm.add_argument("--check", action="store_true", help="change nothing; exit 1 and list what is out of date")
    p = sub.add_parser("export", help="check a run's ranked.json and themes.json, copy its outputs into "
                                      "data/published/<run> and load it into the library (make publish deploys)")
    p.add_argument("run")
    p.add_argument("--name", help="folder name under data/published/ (default: the run folder's name)")
    p.add_argument("--top", type=int, help="themes.json evidence must come from the top N ranked episodes (default: any ranked episode)")
    stp = sub.add_parser("status", help="where is this run, and what is the single next action (read-only)")
    stp.add_argument("run")
    stp.add_argument("--json", action="store_true", help="machine-readable output (schema/status.schema.json)")
    stp.add_argument("--weekly", action="store_true", help="force the weekly (rank) flow instead of auto-detecting")
    tg = sub.add_parser("timing", help="where the time went: per-stage and sub-stage seconds, throughput and slowest episodes, from the event log (read-only)")
    tg_which = tg.add_mutually_exclusive_group()
    tg_which.add_argument("run", nargs="?", help="run folder or its name (default: the --last recent runs)")
    tg_which.add_argument("--last", type=int, default=1, metavar="N", help="the N runs with the newest events in the last 14 days (default 1)")
    tg.add_argument("--json", action="store_true")
    sa = sub.add_parser("score-audit", help="list stored scores whose transcript is partial, short of the media, superseded by a fuller copy, missing or changed since scoring; changes nothing")
    sa.add_argument("--json", action="store_true")
    es = sub.add_parser("search", help="find recorded episodes, published summaries and full transcripts")
    es.add_argument("--text", help='words to find, best match first; "quoted" words must be said together')
    es.add_argument("--subject", help="only episodes filed under this subject or topic id, e.g. parenting or chips")
    es.add_argument("--person", help="match a published guest, indexed speaker or episode title")
    es.add_argument("--episode", help="episode ID, or its YouTube, Apple, Spotify or publisher page link in any form")
    es.add_argument("--since", type=lambda value: pacific_day(value).isoformat(), help="first episode publication date (YYYY-MM-DD)")
    es.add_argument("--until", type=lambda value: pacific_day(value).isoformat(), help="last episode publication date (YYYY-MM-DD)")
    es.add_argument("--site", help="include a Sigma website's published episode catalog")
    es.add_argument("--limit", type=int, default=5, help="maximum episodes (default 5)")
    es.add_argument("--json", action="store_true")
    sm_ = sub.add_parser("same-episodes", help="record which saved episodes are one recording, by comparing their transcripts (no network)",
                         description="Compares every saved transcript and writes the matches to same-episodes.json in the data root. Everything "
                                     "that looks up an episode reads that file. Transcribing a run does the same for its own episodes.")
    sm_.add_argument("--dry-run", action="store_true", help="list the merges and the near misses, write nothing")
    sm_.add_argument("--not-same", nargs=2, metavar=("ID", "ID"), help="record that two episodes differ; undoes a merge and stays that way")
    sm_.add_argument("--json", action="store_true")
    tx = sub.add_parser("transcript", help="find the fullest complete transcript of an episode",
                        description="Searches SIGMA_DATA_ROOT/runs (default: this checkout's data/runs). Reports the selected root, voice map, and why copies were skipped. Exits 1 if no complete transcript was found.")
    tx.add_argument("episode_id")
    tx.add_argument("--json", action="store_true")
    tx.add_argument("--text", action="store_true", help="print the transcript with resolved speaker names inline")
    tx.add_argument("--raw", action="store_true", help="with --text: print the unmodified transcript file")
    ed = sub.add_parser("edit", help="write the full editor.json entry (prompts/edit.md) for each owner pick (any score, no ranked.json needed), or else each ranked episode scoring --min-score or more, that has none: one Codex run each, checked alone, then merged",
                        description="Model and effort come from .codex/agents/podcast-editor.toml. Each draft is saved in <run>/edits/ and merged into editor.json only after `python -m sigma.editor` checks it against its transcript; a failed check is fed back to Codex up to --fixes times.")
    ed.add_argument("run")
    ed.add_argument("--min-score", type=int, help="lowest score to write in a run without owner picks (default: 7, sigma.editor.MIN_SCORE)")
    ed.add_argument("--limit", type=int, help="write at most this many episodes, best score first")
    ed.add_argument("--jobs", type=int, default=3, help="episodes written at the same time")
    ed.add_argument("--fixes", type=int, default=3, help="rewrites of a draft that fails the check, before giving up on it")
    si = sub.add_parser("site", help="build the site from the configured data root",
                        description="Reads published output from SIGMA_DATA_ROOT (default: repo/data). Research posts are selected by research/index.json, which lists slugs for research/posts/<slug>.json. Posts must match schema/research-post.schema.json and pass privacy checks; an invalid post stops the build before output is replaced.")
    si.add_argument("--out", default="dist")
    si.add_argument("--published", default=str(data_root() / "published"))
    si.add_argument("--base-url", default=None, help="public origin for absolute URLs (env SIGMA_BASE_URL)")
    en = sub.add_parser("entities", help="entities.json (topics, companies, people, lenses): list what is missing, and check the subject guides")
    esub = en.add_subparsers(dest="ent_cmd", required=True)
    ecom = argparse.ArgumentParser(add_help=False)
    ecom.add_argument("--file", help="entities file (default entities.json)")
    ecom.add_argument("--published", default=str(data_root() / "published"))
    esub.add_parser("check", parents=[ecom], help="new companies and people with 3+ claims, shows with no topic; exit 1 on a broken reference")
    so = sub.add_parser("source", help="sources.yaml: add a show from an Apple Podcasts, YouTube or feed url")
    ssub = so.add_subparsers(dest="src_cmd", required=True)
    scom = argparse.ArgumentParser(add_help=False)
    scom.add_argument("--sources", default=str(data_root() / "sources.yaml"))
    scom.add_argument("--links", default=str(data_root() / "show_links.yaml"))
    scom.add_argument("--entities", default=str(data_root() / "entities.json"))
    sad = ssub.add_parser("add", parents=[scom], help="add a show at tier 2 (or say it is already a source), fill its links and topics")
    sad.add_argument("url", help="Apple Podcasts show or episode url, a YouTube video or channel url, or a feed url")
    sad.add_argument("--tier", type=int, choices=[1, 2, 3], default=2, help="default 2: triage picks its best episodes; tier 1 transcribes all")
    sad.add_argument("--style", choices=STYLES, default="interview", help="influencer: a creator who picks stocks; scored apart from interviews (prompts/rank-influencer.md)")
    sad.add_argument("--topics", help="comma-separated topic ids from entities.json, e.g. ai,tech")
    sad.add_argument("--name", help="override the show name")
    sad.add_argument("--id", help="override the source id (default: slug of the name)")
    sad.add_argument("--news", action="store_true", help="daily news or market-recap show: not whispered unless transcribe --news")
    sad.add_argument("--dry-run", action="store_true")
    from . import xdaily

    xd = sub.add_parser("x", help="daily X edition: status, scan-check, prep, check, publish, prune (see skills/x-daily)")
    xsub = xd.add_subparsers(dest="x_cmd", required=True)
    xcom = argparse.ArgumentParser(add_help=False)
    xcom.add_argument("date", nargs="?", default=xdaily.today(), help="YYYY-MM-DD (default today)")
    xcom.add_argument("--published", default=str(data_root() / "published"))
    xst = xsub.add_parser("status", parents=[xcom], help="where the day stands and the one next step")
    xst.add_argument("--json", action="store_true")
    xsub.add_parser("scan-check", parents=[xcom], help="validate <x dir>/scan/<date>/ against schema/x-scan.schema.json; the scanner runs it before delivering")
    xpr = xsub.add_parser("prep", parents=[xcom], help="drop noise, rank, and write days/<date>/prep.md for the editor")
    xpr.add_argument("--keep", type=int, default=xdaily.PREP_KEEP)
    xsub.add_parser("check", parents=[xcom], help="check days/<date>/edition.json: cited ids in the scan, numbers in the cited text, no copied runs")
    xsub.add_parser("publish", parents=[xcom], help="write data/published/x/editions/<date>.json (ids and Sigma's sentences only)")
    xpn = xsub.add_parser("prune", parents=[xcom], help="remove the posts scan <date> reports gone from X (deleted, protected) from the editions, stances and scans, and write check-ids.json for the next scan")
    xpn.add_argument("--force", action="store_true", help="act on a gone list that looks like a failed lookup (over half the checked ids)")
    sub.add_parser("doctor", help="check Python, audio tools, network, the configured data root and disk")
    sub.add_parser("event", add_help=False, help="append one line to the pipeline event log (data/events/); always exits 0; the line format is in sigma/events.py")
    vf = sub.add_parser("verify", help="GET the live site: 200 and milliseconds to the event log; with --run, the home page and the run's page load")
    vf.add_argument("url", help="the site, e.g. https://sigma.example")
    vf.add_argument("--run", help="the run just published: home and /runs/<run>/ must load, and where that address redirects must exist")
    vf.add_argument("--signals", metavar="DATE", help="the Signals index of DATE must be served at /signals/DATE.json, valid, and listed in /signals/index.json")
    vf.add_argument("--expect", action="append", default=[], help="text the page (with --run, the page that shows the run) must contain; repeatable")
    for sp in (t, sc, ta):
        sp.add_argument("--backend", choices=BACKEND_CHOICES, help="whisper backend (env SIGMA_WHISPER_BACKEND; default auto)")
    args = ap.parse_args(argv)
    if wt := other_worktree(Path.cwd()):
        events.discard()  # a refused command did not run: it leaves no line in the real log
        sys.exit(f"sigma: this command runs the code in {ROOT}, but you are in its worktree {wt}, so it would test the wrong "
                 f"code and write the real runs/ and data/. From the worktree run "
                 f"`{sys.executable} -m sigma.cli {args.cmd} ...` instead.")
    events.command(args)
    if args.cmd == "transcribe" and args.language:
        os.environ["SIGMA_WHISPER_LANGUAGE"] = args.language
    if getattr(args, "backend", None):
        os.environ["SIGMA_WHISPER_BACKEND"] = args.backend  # the queued transcribe child inherits it
    own ={"status": status_cmd, "score-audit": score_audit_cmd, "same-episodes": same_episodes_cmd, "transcript": transcript_cmd, "translate-audio": translate_audio_cmd, "edit": edit_cmd,"find": find_cmd, "custom-run": custom_run_cmd, "doctor": doctor_cmd,
           "entities": entities_cmd,
           "source": source_cmd,
           "x": x_cmd,
           "verify": verify.verify_cmd,
           "timing": timing_cmd}
    if args.cmd == "search":
        from . import episode_search

        events.discard()
        return episode_search.run(args)
    if args.cmd == "signals-index":
        from . import signals_index

        return signals_index.signals_index_cmd(args)
    if args.cmd in own:
        return run_then_refresh(own[args.cmd], args)
    if args.cmd == "site":
        from . import site

        return site.main(["--out", args.out, "--published", args.published] + (["--base-url", args.base_url] if args.base_url else []))
    if args.cmd == "scan":
        from . import heavy

        heavy.nice()
    run_then_refresh({"scan": scan, "transcribe": transcribe_cmd, "export": export, "links": links, "show-links": show_links, "rank-prep": rank_prep, "rank-check": rank_check, "rank-merge": rank_merge, "stance-prep": stance_cmd, "stance-merge": stance_cmd, "tickers-refresh": tickers_refresh_cmd, "score-eval": score_eval_cmd, "themes-check": themes_check, "speakers": speakers_cmd, "voices": voices_cmd, "library": library_cmd}[args.cmd], args)


if __name__ == "__main__":
    main()
