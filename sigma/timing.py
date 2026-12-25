"""Fetch and transcribe timings in manifest.json (`sigma status` reports them and reads transcribe's to tell a live run from
a dead one), the span collector whose sums go into an event's `t`, and the `sigma timing` summary of the event log."""
from __future__ import annotations

import math
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

STAGES = ("fetch", "transcribe")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply(manifest: dict, stage: str, event: str, at: str | None = None) -> dict:
    if stage not in STAGES or event not in ("start", "end"):
        raise ValueError(f"stage must be one of {STAGES} and event start|end")
    s = manifest.setdefault("timing", {}).setdefault(stage, {})
    s[event] = at or now_iso()
    if event == "start":
        done, ended = s.pop("seconds", None), s.pop("end", None)
        if ended and done is not None:
            s["earlier_seconds"] = done
    elif s.get("start"):
        s["seconds"] = s.get("earlier_seconds", 0) + round(
            (datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])).total_seconds())
    return manifest


def restore(manifest: dict, stage: str, entry: dict) -> dict:
    """Put one stage's timing back as it was, leaving the other stage's marks as they are now."""
    manifest.setdefault("timing", {})[stage] = entry
    return manifest


class Collector:
    def __init__(self) -> None:
        self._sums: dict[str, float] = {}
        self._lock = threading.Lock()

    def add(self, name: str, seconds: float) -> None:
        with self._lock:
            self._sums[name] = self._sums.get(name, 0.0) + seconds

    @property
    def sums(self) -> dict[str, float]:
        with self._lock:
            return dict(self._sums)


_collector: ContextVar[Collector | None] = ContextVar("sigma_timing_collector", default=None)


def current() -> Collector | None:
    return _collector.get()


@contextmanager
def use(collector: Collector | None):
    """Bind a collector to this context. A new thread starts with none: hand it `current()` and bind it there."""
    token = _collector.set(collector)
    try:
        yield collector
    finally:
        _collector.reset(token)


@contextmanager
def collect():
    with use(Collector()) as collector:
        yield collector


@contextmanager
def span(name: str):
    collector = current()
    if collector is None:
        yield
        return
    t0 = time.monotonic()
    try:
        yield
    finally:
        collector.add(name, time.monotonic() - t0)


def percentile(values: list[float], q: float) -> float:
    """Nearest rank: the smallest value with at least q of the values at or below it."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def busy_seconds(intervals: list[tuple[float, float]]) -> float:
    total, reached = 0.0, float("-inf")
    for start, end in sorted(intervals):
        if end > reached:
            total += end - max(start, reached)
            reached = end
    return total


def recent_runs(records: list[dict], last: int) -> list[str]:
    latest: dict[str, str] = {}
    for r in records:
        if r.get("run"):
            latest[r["run"]] = max(latest.get(r["run"], ""), r["ts"])
    return sorted(latest, key=latest.get, reverse=True)[:last]


def summarize(records: list[dict]) -> dict:
    """Stage, sub-stage, throughput and slowest-episode figures from event lines. Wall time is the union of the events'
    [ts - dur_s, ts] intervals, so idle gaps do not count and overlapping or nested events count once."""
    timed = [r for r in records if r.get("dur_s") is not None and r.get("status") != "start"]
    ends = [(datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).timestamp(), r["dur_s"]) for r in timed]
    wall = busy_seconds([(end - dur, end) for end, dur in ends])

    def rows(groups: dict) -> list[dict]:
        out = [{**dict(key), "count": len(v), "total_s": round(sum(v), 3), "p50_s": percentile(v, 0.5),
                "p95_s": percentile(v, 0.95), "share": round(sum(v) / wall, 4) if wall else None}
               for key, v in groups.items()]
        return sorted(out, key=lambda row: -row["total_s"])

    stages: dict = {}
    subs: dict = {}
    for r in timed:
        stages.setdefault((("stage", r["step"]),), []).append(r["dur_s"])
    for r in records:
        for name, seconds in (r.get("t") or {}).items():
            subs.setdefault((("stage", r["step"]), ("sub", name)), []).append(seconds)

    def audio_seconds(r: dict) -> float:
        n = r.get("n") or {}
        return n.get("audio_s") or n.get("minutes", 0) * 60

    episodes = [r for r in timed if (r.get("ref") or {}).get("episode")]
    heard = [r for r in episodes if r.get("status") == "ok" and audio_seconds(r) and r["dur_s"]]
    audio, spent = sum(map(audio_seconds, heard)), sum(r["dur_s"] for r in heard)
    return {"wall_s": round(wall, 1), "stages": rows(stages), "substages": rows(subs),
            "throughput": {"episodes": len(heard), "audio_s": round(audio), "wall_s": round(spent, 1),
                           "realtime_factor": round(audio / spent, 1) if spent else None},
            "slowest": [{"episode": r["ref"]["episode"], "run": r.get("run"), "stage": r["step"], "status": r.get("status"),
                         "dur_s": r["dur_s"], "audio_s": round(audio_seconds(r))}
                        for r in sorted(episodes, key=lambda r: -r["dur_s"])[:5]]}


def render(summary: dict) -> str:
    def table(header: list[str], rows: list[list]) -> list[str]:
        cells = [header] + [[str(c) for c in row] for row in rows]
        widths = [max(len(row[i]) for row in cells) for i in range(len(header))]
        return ["  ".join(c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))) for row in cells]

    def figures(row: dict) -> list:
        share = "-" if row["share"] is None else f"{row['share']:.1%}"
        return [row["count"], f"{row['total_s']:.1f}", f"{row['p50_s']:.1f}", f"{row['p95_s']:.1f}", share]

    columns = ["count", "total_s", "p50_s", "p95_s", "share"]
    out = [f"runs: {', '.join(summary['runs'])}",
           f"wall time: {summary['wall_s']:.1f} s (time covered by events; stages nest and overlap, so shares can pass 100%)", ""]
    out += table(["stage"] + columns, [[r["stage"]] + figures(r) for r in summary["stages"]])
    out.append("")
    if summary["substages"]:
        out += table(["sub-stage"] + columns, [[f"{r['stage']}.{r['sub']}"] + figures(r) for r in summary["substages"]])
    else:
        out.append("sub-stages: none recorded")
    t = summary["throughput"]
    factor = "-" if t["realtime_factor"] is None else f"{t['realtime_factor']}x real time"
    out += ["", f"throughput: {t['audio_s']} audio s / {t['wall_s']} wall s = {factor} ({t['episodes']} ok episodes with audio)"]
    if summary["slowest"]:
        out += ["", "slowest episodes:"]
        out += table(["episode", "stage", "status", "dur_s", "audio_s"],
                     [[r["episode"], r["stage"], r["status"], f"{r['dur_s']:.1f}", r["audio_s"]] for r in summary["slowest"]])
    return "\n".join(out)
