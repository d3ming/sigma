"""Read-only run inspector: which stage a run folder is in and the single next action for an agent."""
from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path

import jsonschema

from .paths import data_root

EVAL_SAMPLE = 6  # stored episodes the weekly re-scores blind to measure drift
RANKED_STAGES = ("fetch", "transcribe", "rank_prep", "readers", "rank_merge", "edit", "publish")
CUSTOM_STAGES = ("fetch", "transcribe")
PICK_STAGES = ("fetch", "transcribe", "rank_prep", "readers", "rank_merge", "edit", "export", "publish")


def _json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _pid_alive(pid: str) -> bool:
    try:
        os.kill(int(pid), 0)
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True
    return True


def run_kind(run: Path, manifest: dict) -> str:
    from .manifest import kind

    return kind(manifest, run / "manifest.json")


STARTING_LOG_SECONDS = 60


def _starting(run: Path) -> bool:
    """A transcribe child was just queued: transcribe.queued names a live pid, or the log was written seconds ago."""
    q = run / "transcribe.queued"
    if q.exists():
        try:
            return _pid_alive(q.read_text().strip())
        except OSError:
            return False
    log = run / "transcribe.log"
    try:
        return time.time() - log.stat().st_mtime < STARTING_LOG_SECONDS and not (run / "transcribe.lock").exists()
    except OSError:
        return False


# transcribe_skip reasons (sigma.fetch.skip_reason) that a rerun fixes; news, reruns, clips and no-audio are choices, not gaps
FIXABLE_SKIPS = ("partial transcript", "whisper stopped at", "triage cap", "audio budget", "YouTube bot check", "an earlier whisper", "whisper failed")
DELIBERATE_SKIPS = ("news or market-recap", "rerun of", "no audio or YouTube source", "not whispered:")


def transcribe_state(run: Path, manifest: dict) -> dict:
    from .fetch import decoded_unusable, transcriber
    from .triage import can_whisper, verdict

    eps = manifest.get("episodes", [])
    total = len(eps)
    done = sum(1 for e in eps if e.get("has_transcript"))
    missing = [e for e in eps if not e.get("has_transcript")]
    deliberate = [e for e in missing if (e.get("transcribe_skip") or "").startswith(DELIBERATE_SKIPS)]
    todo = [e for e in missing if can_whisper(e) and not decoded_unusable(e)
            and not e.get("rerun") and verdict(e) is not False
            and not (e.get("transcribe_skip") or "").startswith(DELIBERATE_SKIPS)]
    pid = transcriber(run)
    t = (manifest.get("timing") or {}).get("transcribe", {})
    running = pid is not None
    if running:
        state = "running"
    elif (todo or not t.get("end")) and _starting(run):
        state = "starting"  # queued child alive but has not taken the lock yet
    elif t.get("end"):
        state = "finished"
    elif t.get("start"):
        state = "interrupted"  # started, no end, no live process: crashed or killed
    elif not todo:
        state = "finished"  # nothing to whisper
    else:
        state = "not_started"
    errors = sum(1 for e in eps if e.get("whisper_error"))
    audio_min = round(sum(e.get("duration") or 0 for e in todo) / 60)
    fixable = [e for e in missing if (e.get("transcribe_skip") or "").startswith(FIXABLE_SKIPS)]
    return {"state": state, "pid": pid if running else None, "transcribed": done, "total": total,
            "whisper_pending": len(todo), "audio_minutes_pending": audio_min, "errors": errors,
            "skipped_fixable": len(fixable), "skipped_deliberate": len(deliberate)}


def _mtime(p: Path) -> float:
    return p.stat().st_mtime


def inspect_run(run: str | Path, arg: str | None = None, weekly: bool | None = None) -> dict:
    run = Path(run)
    arg = arg or str(run)
    manifest = _json(run / "manifest.json") if (run / "manifest.json").exists() else None
    kind = run_kind(run, manifest) if manifest is not None else "weekly" if weekly else "scan"
    custom = kind == "custom"
    picks = [row for row in manifest.get("episodes", []) if row.get("user_pick")] if custom else []
    out = {"run": arg, "name": run.name, "kind": kind, "exists": run.is_dir(), "stages": {}, "blockers": [], "notes": []}
    st = out["stages"]
    if weekly is True and kind == "weekly":
        from . import scoreaudit

        out["notes"].append(scoreaudit.summary(scoreaudit.audit(run.resolve().parent.parent)))
    stages = PICK_STAGES if picks else CUSTOM_STAGES if custom else RANKED_STAGES if kind in ("weekly", "scan") else ()
    for s in stages:
        st[s] = "pending"

    def finish(stage, kind, summary, command=None, prompt=None):
        out["stage"] = stage
        out["next"] = {k: v for k, v in {"type": kind, "summary": summary, "command": command, "prompt": prompt}.items() if v}
        return out

    if manifest is None:
        out["stages"]["fetch"] = "pending"
        cmd = (f"sigma scan --weekly --run-name {run.name}" if kind == "weekly" else
               f"sigma scan --since YYYY-MM-DD --until YYYY-MM-DD --run-name {run.name}")
        return finish("fetch", "command", "No manifest.json: scan the window this run covers.", cmd)
    if kind == "daily":
        return _retired_daily(run, out, finish)
    st["fetch"] = "done"
    tm = manifest.get("timing") or {}
    errs = [f"{k} ({v['error']})" for k, v in (manifest.get("sources") or {}).items() if v.get("error")]
    if errs:
        out["notes"].append(f"{len(errs)} source error(s) in fetch: {'; '.join(errs[:5])}")
    out["episodes"] = {"total": len(manifest.get("episodes", [])),
                       "transcribed": sum(1 for e in manifest.get("episodes", []) if e.get("has_transcript"))}
    out["timing"] = {k: {kk: vv for kk, vv in tm[k].items() if kk in ("start", "end", "seconds")}
                     for k in ("fetch", "transcribe") if k in tm}
    if custom:
        return _custom(run, arg, manifest, out, finish, picks)
    return _ranked(run, arg, manifest, out, finish, kind)


def _retired_daily(run, out, finish):
    """The daily edition is retired; its runs stay because their published output is still on the site."""
    exported = data_root() / "published" / run.name
    if exported.is_dir():
        return finish("done", "done", f"A daily issue of the retired daily edition, exported to {exported}.")
    return finish("retired", "agent", "A run of the retired daily edition that was never exported; nothing more is done with it.")


def restart_command(arg: str) -> str:
    """Detached restart using the interpreter a queued transcribe would use (bare `sigma` may be a shim without whisper); appends to the log."""
    try:
        from .fetch import whisper_python

        py = whisper_python()
    except SystemExit:
        py = sys.executable
    return f"nohup {shlex.quote(py)} -m sigma.cli transcribe {arg} >> {arg}/transcribe.log 2>&1 &"


def _failures(manifest):
    return [f"{e['episode_id']}: the last attempt failed ({e['whisper_error']})"
            for e in manifest["episodes"] if e.get("whisper_error") and not e.get("has_transcript")]


def _custom(run, arg, manifest, out, finish, picks):
    st = out["stages"]
    tr = transcribe_state(run, manifest)
    out["transcribe"] = tr
    if note := manifest.get("note"):
        out["notes"].append(f"custom run: {note}")
    if tr["state"] in ("running", "starting"):
        st["transcribe"] = "running"
        out["blockers"].append(f"transcribe running, {tr['transcribed']}/{tr['total']} transcribed, {tr['whisper_pending']} queued, "
                               f"~{tr['audio_minutes_pending']} min of audio left")
        return finish("transcribe", "wait", f"Wait for transcribe to finish, then run status again (log: {arg}/transcribe.log).",
                      f"sigma status {shlex.quote(arg)}")
    if tr["whisper_pending"]:  # also after more picks were added to a run whose transcribe already ended
        failed = _failures(manifest)
        st["transcribe"] = "failed" if failed or tr["state"] == "interrupted" else "pending"
        out["blockers"].append(f"{tr['whisper_pending']} episode(s) still to transcribe (~{tr['audio_minutes_pending']} min of audio)")
        out["blockers"] += failed
        return finish("transcribe", "command", "Transcribe the picks without a transcript (detached; resumable).", restart_command(shlex.quote(arg)))
    if picks:
        from .transcripts import partial

        for row in picks:
            problem = partial(row) if row.get("has_transcript") and not row.get("fallback_text") else "transcript missing"
            if problem:
                reason = row.get("whisper_error") or row.get("transcribe_skip") or problem
                out["blockers"].append(f"{row['episode_id']}: {reason}")
        if out["blockers"]:
            st["transcribe"] = "failed"
            return finish("transcribe", "agent", "Recover a complete transcript for each owner pick before scoring.")
        st["transcribe"] = "done"
        return _owner_picks(run, shlex.quote(arg), out, finish, {row["episode_id"] for row in picks})
    if tr["errors"] and not tr["transcribed"]:
        st["transcribe"] = "failed"
        out["blockers"] += _failures(manifest)
        return finish("transcribe", "agent", "No episode has a usable transcript: recover one, or decode the audio again with "
                      f"`sigma transcribe {shlex.quote(arg)} --retry-errors`.")
    st["transcribe"] = "done"
    if tr["errors"]:
        out["notes"].append(f"{tr['errors']} episode(s) failed to transcribe (whisper_error); `transcribe --retry-errors` retries them")
    from . import voices

    if unmapped := voices.missing(run):
        return finish("voices", "command", f"Identify the voices in {len(unmapped)} transcribed episode(s) before analysis.",
                      f"sigma voices read {shlex.quote(arg)}", "prompts/speakers.md")
    return finish("analyse", "agent", f"{tr['transcribed']} of {tr['total']} episodes have a transcript. What to do with them is up to "
                  f"the agent: read the episode .md files in {arg}/ and write the analysis.")


def _owner_picks(run, arg, out, finish, ids):
    from . import edit, editor, entities, rank

    try:
        edits = editor.load(run)
    except (OSError, ValueError, jsonschema.ValidationError) as exc:
        out["stages"]["edit"] = "failed"
        out["blockers"].append(f"editor.json fails its check: {exc}")
        return finish("edit", "agent", "Repair the episode edit and rerun its source check.",
                      f"python -m sigma.editor {arg}", "prompts/edit.md")
    unedited = ids - edits.keys()
    editing = edit.holder(run)
    if unedited and editing:
        out["stages"]["edit"] = "running"
        out["notes"].append(f"sigma edit running (pid {editing}; log: {arg}/edit.log)")
    elif unedited and (run / "edit.log").exists():
        out["notes"].append(f"an earlier sigma edit ended without an entry for every pick; read {arg}/edit.log before rerunning it")
    unrated = ids & entities.unrated_ids(run, _json(run / "manifest.json") or {})
    if unrated:
        out["notes"].append(f"{len(unrated)} pick(s) on a subject that is not rated: no scoring. "
                            f"`sigma speakers {arg} --read` names who speaks, which the readers do for a scored episode")
    if rated := ids - unrated:
        result = _score(run, arg, out, finish, "ranked.json", rescore=True)
    else:
        out["stages"].update(rank_prep="skipped", readers="skipped", rank_merge="skipped")
        result = True
    if result is not True:
        if unedited and not editing:
            out["next"]["also"] = {"summary": "The edit does not wait for scores: start it now, detached, and score while it runs.",
                                   "command": f"nohup sigma edit {arg} >> {arg}/edit.log 2>&1 &", "prompt": "prompts/edit.md"}
        return result
    scored = [row for name in ("ranked.json", rank.INFLUENCER_FILE) for row in (_json(run / name) or {}).get("episodes", [])]
    if missing := rated - {row["episode_id"] for row in scored if not row.get("scored_in")}:
        out["stages"]["rank_prep"] = out["stages"]["rank_merge"] = "pending"
        out["blockers"].append(f"Owner picks missing from ranked.json: {', '.join(sorted(missing))}")
        return finish("rank_prep", "command", "Prepare fresh scoring batches including the missing owner picks.",
                      f"sigma rank-prep {arg} --rescore")
    if unedited and editing:
        return finish("edit", "wait", f"Wait for sigma edit (pid {editing}) to finish, then run status again.",
                      f"sigma status {arg}")
    if unedited:
        return finish("edit", "command", "Write a source-checked editorial for each owner pick, regardless of score.",
                      f"sigma edit {arg}", "prompts/edit.md")
    out["stages"]["edit"] = "done"
    from . import voices

    if unmapped := [r for r in voices.missing(run) if r["episode_id"] in ids]:
        return finish("voices", "command", f"Identify every numbered voice in {len(unmapped)} pick(s) before export.",
                      f"sigma voices read {arg}", "prompts/speakers.md")
    exported = data_root() / "published" / run.name
    rows = _json(exported / "episodes.json") or []
    if (not _export_matches(run, exported)
            or not ids <= {row["episode_id"] for row in rows if row.get("user_pick")}):
        return _review_export(finish, "export", f"sigma export {arg}")
    out["stages"]["export"] = "done"
    return finish("publish", "agent", "Verify the live episode and its Picks listing. If this export is not live, "
                  "run make publish, then verify both before closing the request.", "make publish",
                  "skills/ingest-request/SKILL.md")


def _export_matches(run, exported):
    from . import editor, rank

    for name in ("ranked.json", rank.INFLUENCER_FILE, editor.FILE, "voices.json"):
        src, dest = run / name, exported / name
        if src.is_file() != dest.is_file() or (src.is_file() and src.read_bytes() != dest.read_bytes()):
            return False
    return True


def _review_export(finish, stage, command):
    return finish(stage, "agent", "Independently review each new or changed write-up against the full source, "
                  "repair material findings, then export.", command, "prompts/review-edit.md")


def _score(run, arg, out, finish, target, eval_n=0, *, rescore=False):
    """Score what the library has not scored, reuse the rest, and re-score a blind sample when eval_n is set. Returns True
    when `target` exists and passes its checks."""
    st = out["stages"]
    rank = run / "rank"
    ins = sorted(rank.glob("batch-*-in.json")) if rank.is_dir() else []
    iins = sorted(rank.glob("influencer-*-in.json")) if rank.is_dir() else []  # influencer episodes: prompts/rank-influencer.md
    prep_cmd = f"sigma rank-prep {arg}" + (" --rescore" if rescore else f" --eval {eval_n}" if eval_n else "")
    if not ins and not iins and not (rank / "stored.json").exists():
        return finish("rank_prep", "command",
                      "Prepare fresh reader batches for the owner picks." if rescore else
                      "Condense the transcripts the library has not scored and split them into reader batches.",
                      prep_cmd)
    from .rank import reader_problem, unprepped

    if late := unprepped(run, _json(run / "manifest.json") or {"episodes": []}):
        st["rank_prep"] = "pending"
        shown = ", ".join(e["episode_id"] for e in late[:5]) + (f" and {len(late) - 5} more" if len(late) > 5 else "")
        out["blockers"].append(f"{len(late)} transcribed episode(s) are in no reader batch and have no stored score ({shown}): "
                               "rank-prep has to run again to cover them")
        return finish("rank_prep", "command", f"Score the {len(late)} transcribed episode(s) that rank-prep has not covered: "
                      "prepare reader batches for them, then give each batch to a reader.",
                      prep_cmd)
    st["rank_prep"] = "done"
    target_p = run / target
    todo = []
    for p in ins + iins + ([rank / "eval-in.json"] if (rank / "eval-in.json").exists() else []):
        result = p.with_name(p.name.replace("-in.json", "-out.json"))
        if not result.exists():
            todo.append(p)
        elif not target_p.exists() or _mtime(result) > _mtime(target_p):
            batch = _json(p) or []
            if any(not r.get("source_sha256") for r in batch):
                return finish("rank_prep", "command", "Rebuild reader inputs with transcript fingerprints.", prep_cmd)
            if reader_problem(batch, _json(result) or []):
                todo.append(p)
    out["readers"] = {"batches": len(ins), "done": len(ins) - len([p for p in todo if p.name.startswith("batch-")]),
                      "eval": (rank / "eval-in.json").exists()}
    inf_todo = [p for p in todo if p.name.startswith("influencer-")]
    inf_p = run / "scores-influencer.json"
    inf_wanted = bool(iins) or (rank / "influencer-stored.json").exists()
    if todo and (not target_p.exists() or inf_todo or any(p.name.startswith("batch-") for p in todo)):
        names = ", ".join(p.name for p in todo)
        extra = (" eval-in.json is a blind re-score of already-scored episodes: score it the same way and save "
                 "rank/eval-out.json; it measures drift and never changes a stored score." if any(p.name == "eval-in.json" for p in todo) else "")
        return finish("readers", "agent", f"{len(todo)} reader file(s) need fresh output. Give each to a reader (one per file): "
                      f"{names}; save as rank/<name>-out.json.{extra}"
                      + (f" The influencer-N-in.json files ({len(inf_todo)}) follow prompts/rank-influencer.md, not rank.md." if inf_todo else ""),
                      prompt="prompts/rank.md")
    st["readers"] = "done"
    newest = max((_mtime(p) for p in [*rank.glob("*-out.json"), rank / "stored.json", rank / "influencer-stored.json"] if p.exists()), default=0)
    if not target_p.exists() or _mtime(target_p) < newest or (inf_wanted and (not inf_p.exists() or _mtime(inf_p) < newest)):
        return finish("rank_merge", "command", f"Merge the reader outputs and stored scores into {target}.", f"sigma rank-merge {arg}")
    from . import ranked, report

    try:
        data = ranked.load(target_p, ranking=target == "ranked.json")
        errors = [m for part in report.ranked_verify(data, run) for m in part]
        if inf_wanted:
            idata = json.loads(inf_p.read_text())
            ranked.validate(idata, ranking=False)
            errors += [m for part in report.ranked_verify(idata, run) for m in part]
    except (ranked.RankedError, OSError, ValueError, KeyError) as exc:
        errors = [str(exc)]
    if errors:
        out["blockers"] += errors[:10]
        return finish("rank_merge", "command", f"{target} fails validation: fix the reader outputs and rerun rank-merge.",
                      f"sigma rank-merge {arg}")
    st["rank_merge"] = "done"
    return True


def _score_early(run, q, manifest, out, finish, eval_n):
    """While transcribe runs, what can already be prepared or read. None when there is nothing to do but wait."""
    from .rank import unprepped

    prep_cmd = f"sigma rank-prep {q}" + (f" --eval {eval_n}" if eval_n else "")
    if late := unprepped(run, manifest):
        return finish("rank_prep", "command", f"Transcribe is still running; prepare reader batches for the {len(late)} "
                      "transcribed episode(s) that have none, so scoring can start now.", prep_cmd)
    waiting = [p.name for p in sorted((run / "rank").glob("*-in.json"))
               if not p.with_name(p.name.replace("-in.json", "-out.json")).exists()]
    if waiting:
        return finish("readers", "agent", f"Transcribe is still running; {len(waiting)} reader file(s) can be scored now. Give "
                      f"each to a reader (one per file): {', '.join(waiting)}; save as rank/<name>-out.json."
                      + (" The influencer-N-in.json files follow prompts/rank-influencer.md, not rank.md."
                         if any(n.startswith("influencer-") for n in waiting) else ""), prompt="prompts/rank.md")
    return None


def _ranked(run, arg, manifest, out, finish, kind):
    """A scan or weekly run: transcribe, score, edit, export."""
    st = out["stages"]
    tr = transcribe_state(run, manifest)
    out["transcribe"] = tr
    q = shlex.quote(arg)
    eval_n = EVAL_SAMPLE if kind == "weekly" else 0
    if tr["state"] in ("running", "starting"):
        st["transcribe"] = "running"
        out["blockers"].append(f"transcribe still running, {tr['transcribed']}/{tr['total']} transcribed, "
                               f"{tr['whisper_pending']} queued, ~{tr['audio_minutes_pending']} min of audio left")
        if early := _score_early(run, q, manifest, out, finish, eval_n):
            return early
        return finish("transcribe", "wait", f"Wait for transcribe to finish (log: {arg}/transcribe.log), then run status again.",
                      f"sigma status {q}")
    if tr["state"] in ("not_started", "interrupted"):
        st["transcribe"] = "failed" if tr["state"] == "interrupted" else "pending"
        why = "was interrupted (no live process, no end recorded)" if tr["state"] == "interrupted" else "has not started"
        out["blockers"].append(f"transcribe {why}; {tr['whisper_pending']} episodes to whisper")
        return finish("transcribe", "command", f"Transcribe {why}: (re)start it detached; it is resumable.", restart_command(q))
    if tr["errors"] and tr["whisper_pending"] and not tr["transcribed"]:
        st["transcribe"] = "failed"
        out["blockers"] += _failures(manifest)
        return finish("transcribe", "command", "No episode has a transcript: transcribe again (detached; resumable).", restart_command(q))
    st["transcribe"] = "done"
    if tr["whisper_pending"]:
        out["notes"].append(f"transcribe finished with {tr['whisper_pending']} eligible episodes still without a transcript")
    if tr["errors"]:
        out["notes"].append(f"{tr['errors']} episode(s) failed to transcribe: {'; '.join(_failures(manifest)[:5])}; "
                            f"`sigma transcribe {q}` retries failed downloads")
    if tr["skipped_deliberate"]:
        out["notes"].append(f"{tr['skipped_deliberate']} episode(s) skipped by transcription policy (see transcribe_skip in manifest.json)")
    if tr["skipped_fixable"]:
        out["notes"].append(f"{tr['skipped_fixable']} episode(s) have no transcript for a fixable reason (see transcribe_skip in manifest.json); "
                            "they cannot be scored until `sigma transcribe --top 0` runs")
    if (done := _score(run, arg, out, finish, "ranked.json", eval_n)) is not True:
        return done
    ranked_p = run / "ranked.json"
    from . import editor, ranked

    try:
        todo = editor.unedited(run, ranked.load(ranked_p))
    except (OSError, ValueError, ranked.RankedError, jsonschema.ValidationError) as exc:
        st["edit"] = "failed"
        out["blockers"].append(f"editor.json fails its check: {exc}")
        return finish("edit", "agent", "editor.json fails check: fix the errors listed under blockers.",
                      f"python -m sigma.editor {arg}", "prompts/edit.md")
    if todo:
        st["edit"] = "pending"
        return finish("edit", "command", f"Write the full editor entry for the {len(todo)} ranked episode(s) scoring "
                      f"{editor.MIN_SCORE}+ that have none (one Codex run each, checked, then merged into editor.json).",
                      f"sigma edit {arg}", "prompts/edit.md")
    st["edit"] = "done"
    from . import voices

    if unmapped := voices.missing(run):
        return finish("voices", "command", f"Identify every numbered voice in {len(unmapped)} episode(s) missing from voices.json before export.",
                      f"sigma voices read {q}", "prompts/speakers.md")
    exported = data_root() / "published" / run.name
    if not _export_matches(run, exported):
        command = f"sigma export {q} --top 15"
        if (run / editor.FILE).exists():
            return _review_export(finish, "publish", command)
        return finish("publish", "command", "Export into data/published/.", command)
    st["publish"] = "done"
    return finish("done", "done", f"Finished. Exported to {exported}")


def render_text(info: dict) -> str:
    lines = [f"[status] {info['run']} ({info['kind']}) stage: {info.get('stage', '?')}"]
    lines.append("  " + "  ".join(f"{k}={v}" for k, v in info["stages"].items()))
    for n in info["notes"]:
        lines.append(f"  note: {n}")
    for b in info["blockers"]:
        lines.append(f"  blocker: {b}")
    nx = info.get("next", {})
    lines.append(f"  next ({nx.get('type')}): {nx.get('summary')}")
    if nx.get("prompt"):
        lines.append(f"    follow: {nx['prompt']}")
    if nx.get("command"):
        lines.append(f"    run: {nx['command']}")
    if also := nx.get("also"):
        lines.append(f"  in parallel: {also['summary']}")
        lines.append(f"    follow: {also['prompt']}")
        lines.append(f"    run: {also['command']}")
    return "\n".join(lines)
