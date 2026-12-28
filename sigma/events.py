"""Pipeline event log: one JSON line per command, step or outcome, in data/events/<Pacific date>.jsonl.

Nothing here may change what a command prints or returns: every function swallows its own errors. `data/events/` is
written only through emit(); SIGMA_EVENTS_DIR moves it (tests, proofs) and SIGMA_NO_EVENTS=1 turns the log off (conftest.py
sets it, so tests never write the real log).

A line (keys with no value are left out; `v` is VERSION):
    {"v":1,"ts":"2026-10-27T02:39:08Z","run":"2026-10-26","step":"check","status":"warn","dur_s":2.1,"n":{"warnings":4},"warn":["..."]}
`ts` is UTC; the file is named for the Pacific date. `step` is the command ("rank_merge"), a subcommand adds its name
("x_prune", "library_ingest"), or the name a script passes to `sigma event`. `run` is the run folder, or the date for
`x` commands. `status` is warn when the command printed problem lines, fail on a non-zero exit or an exception. `by` is
SIGMA_BY (launchd, agent:<task>, manual). `n` holds counts a command adds with note(). `warn` holds up to MAX_WARN problem lines
(`n.warnings` is the true count), `err` the exit message or the exception's last ERR_CHARS characters, `t` seconds per
sub-stage (timing.Collector).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import clock, timing
from .paths import data_root

VERSION = 1
STATUSES = ("ok", "warn", "fail", "skip", "start")
LONG = {"scan", "transcribe"}  # also write a `start` line: a start with no end was interrupted
QUIET = {"status", "doctor", "find", "library_query", "library_stats", "score_audit", "transcript", "site", "timing"}  # polling, reads and site builds: logged only on failure or with timed spans
# A problem line as the commands print it: "[command] warning: ...", "[command] invalid: ...", "[transcribe] 12:00:00 FAILED ...".
# Anchored at the start of the line so data a command prints (a claim, a title) never marks the run as warn.
PROBLEM = re.compile(r"^\[[\w-]+\] (?:\d\d:\d\d:\d\d )?(?:warning:|invalid:|FAILED\b)")
MAX_WARN, WARN_CHARS, ERR_CHARS = 5, 200, 500
SUBCOMMANDS = {"x": "x_cmd", "library": "lib_cmd", "source": "src_cmd", "entities": "ent_cmd", "score-eval": "eval_cmd", "voices": "voices_cmd"}

_active: dict = {}  # the command being wrapped by run_command(): step, run, quiet, notes, tee


def enabled() -> bool:
    return not os.environ.get("SIGMA_NO_EVENTS")


def events_dir() -> Path:
    return Path(os.environ.get("SIGMA_EVENTS_DIR") or data_root() / "events")


def emit(step, run=None, status="ok", dur_s=None, n=None, warn=None, err=None, by=None, ref=None, t=None) -> None:
    """Append one event line, stamped now. Never raises and prints nothing."""
    try:
        if not enabled():
            return
        now = datetime.now(timezone.utc)
        n = dict(n or {})
        if isinstance(warn, str):
            warn = [warn]
        if warn:
            n.setdefault("warnings", len(warn))
            warn = [str(w)[:WARN_CHARS] for w in warn[:MAX_WARN]]
        by = by or os.environ.get("SIGMA_BY")
        rec = {"v": VERSION, "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "run": run, "step": step, "status": status,
               "dur_s": None if dur_s is None else round(dur_s, 1), "by": by, "n": n or None, "warn": warn or None,
               "err": str(err)[:ERR_CHARS] if err else None, "ref": ref,
               "t": {k: round(v, 3) for k, v in t.items()} if t else None}
        line = (json.dumps({k: v for k, v in rec.items() if v is not None}, ensure_ascii=False, separators=(",", ":"),
                           default=str) + "\n").encode()
        d = events_dir()
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(d / f"{now.astimezone(clock.PACIFIC).date().isoformat()}.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)  # one locked write per line, so two processes never interleave
            while line:
                line = line[os.write(fd, line):]
        finally:
            os.close(fd)  # closing releases the lock
    except Exception:
        pass


def read_events(data_root=None, run=None, last_days=14) -> list[dict]:
    """Event lines, oldest day first, from <data_root>/events (default: where emit() writes). `last_days` counts Pacific
    days including today; None reads every day. A line that is not a JSON object with `ts` and `step` is skipped."""
    d = Path(data_root) / "events" if data_root else events_dir()
    since = None if last_days is None else (clock.pacific_today() - timedelta(days=last_days - 1)).isoformat()
    out = []
    for path in sorted(d.glob("*.jsonl")):
        if since and path.stem < since:
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("ts") and rec.get("step") and (run is None or rec.get("run") == run):
                out.append(rec)
    return out


def name_run(run: str) -> None:
    """For a command that picks its run folder itself, so its event is counted with that run."""
    if _active:
        _active["run"] = run


def note(**counts) -> None:
    """Add counts to the event the wrapped command will write when it ends. A no-op outside a wrapped command."""
    try:
        _active.get("notes", {}).update(counts)
    except Exception:
        pass


class _Tee:
    """Passes everything to the real stdout, and keeps the lines that report a problem. Every other attribute is the stream's."""

    def __init__(self, stream):
        self._stream, self._partial, self.lines, self.count = stream, "", [], 0

    def write(self, s):
        written = self._stream.write(s)  # first, so the output is exactly what it was
        try:
            self._scan(s)
        except Exception:
            pass
        return written

    def _scan(self, s):
        *done, self._partial = (self._partial + s).split("\n")
        self._partial = self._partial[:4096]  # one huge line (a JSON dump) must not pile up
        for line in done:
            self._keep(line)

    def _keep(self, line):
        if PROBLEM.match(line):
            self.count += 1
            if len(self.lines) < MAX_WARN:
                self.lines.append(line.strip()[:WARN_CHARS])

    def finish(self):
        if self._partial:
            self._keep(self._partial)
            self._partial = ""

    def __getattr__(self, name):
        return getattr(self._stream, name)


def describe(args) -> tuple[str, str | None, bool]:
    """(step, run, quiet) for a parsed command line."""
    cmd = args.cmd
    step = cmd.replace("-", "_")
    if sub := getattr(args, SUBCOMMANDS.get(cmd, ""), None):
        step += "_" + sub.replace("-", "_")
    where = getattr(args, "run", None) or getattr(args, "run_name", None)
    if cmd == "x":
        where = getattr(args, "date", None)
    elif cmd == "check":
        where = getattr(args, "file", None) or (args.kind if Path(args.kind).suffix else None)  # one positional is the file
    elif where is None:
        where = getattr(args, "report", None) or getattr(args, "ranked", None)
    run = None
    if isinstance(where, str) and where:
        p = Path(where)
        run = (p.parent if p.suffix else p).name or None
    return step, run, step in QUIET


def discard() -> None:
    """The command was refused before it ran: write no event for it."""
    if _active:
        _active["skip"] = True


def command(args) -> None:
    """Called by cli.main once the command line is parsed: names the event the wrapper will write."""
    try:
        if not _active or _active.get("step"):  # the outermost command names the event
            return
        step, run, quiet = describe(args)
        _active.update(step=step, run=run, quiet=quiet)
        if step in LONG:
            emit(step, run, "start")
    except Exception:
        pass


def run_command(fn, argv=None):
    """Run fn(argv) and log it as one event (step, run, status, duration, problem lines, error). The exit code,
    the exception and the output are the command's own."""
    tee = None
    try:
        if enabled() and not _active:
            tee = _Tee(sys.stdout)
            _active.update(t0=time.monotonic(), notes={}, tee=tee, step=None, run=None, quiet=False)
            sys.stdout = tee
    except Exception:
        tee = None
        _active.clear()
    if tee is None:
        return fn(argv)
    with timing.collect() as spans:
        try:
            result = fn(argv)
        except BaseException as exc:
            _finish(argv, tee, exc=exc, t=spans.sums)
            raise
    _finish(argv, tee, result=result, t=spans.sums)
    return result


def _finish(argv, tee, exc=None, result=None, t=None) -> None:
    try:
        ctx = dict(_active)
        _active.clear()
        if sys.stdout is tee:
            sys.stdout = tee._stream
        tee.finish()
        status, err = "ok", None
        if exc is None:
            code = result
        elif isinstance(exc, SystemExit):
            code = exc.code
        else:
            code, err = 1, f"{type(exc).__name__}: {exc}"[-ERR_CHARS:]  # a traceback's reason is at the end
        if code not in (None, 0):
            status = "fail"
            if err is None:
                err = code if isinstance(code, str) else f"exit {code}"
        elif tee.lines:
            status = "warn"
        step = ctx.get("step") or next((a for a in (argv if argv is not None else sys.argv[1:]) if not a.startswith("-")), "sigma")
        if ctx.get("skip") or (ctx.get("quiet") and status != "fail" and not t):
            return
        n = dict(ctx.get("notes") or {})
        if tee.count:
            n["warnings"] = tee.count
        emit(step, ctx.get("run"), status, time.monotonic() - ctx["t0"], n=n, warn=tee.lines, err=err, t=t)
    except Exception:
        pass


def _value(text: str):
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return text


class _Quiet(Exception):
    """A bad `sigma event` argument: reported on stderr, never as an exit code."""


def event_main(argv) -> int:
    """`sigma event <step> [--run R] [--status S] [--dur SECONDS] [--n k=v ...] [--warn TEXT] [--err TEXT] [--by WHO]`: the
    entry point for shell scripts and agents. It has its own parser and always returns 0: a bad argument is printed to
    stderr and nothing is logged, so a script that logs an outcome can never fail because of the log."""
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            raise _Quiet(message)

    p = Parser(prog="sigma event", add_help=False)
    p.add_argument("step")
    p.add_argument("--run")
    p.add_argument("--status", choices=STATUSES, default="ok")
    p.add_argument("--dur", type=float)
    p.add_argument("--n", nargs="+", default=[])
    p.add_argument("--warn", action="append")
    p.add_argument("--err")
    p.add_argument("--by")
    try:
        args = p.parse_args(argv)
        n = {k: _value(v) for k, _, v in (kv.partition("=") for kv in args.n) if k}
        emit(args.step, args.run, args.status, args.dur, n=n, warn=args.warn or None, err=args.err, by=args.by)
    except (_Quiet, SystemExit, Exception) as exc:
        print(f"sigma event: ignored, nothing logged ({exc})", file=sys.stderr)
    return 0
