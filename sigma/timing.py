"""Fetch and transcribe timings in manifest.json; `sigma status` reports them and reads transcribe's to tell a live run from a dead one."""
from __future__ import annotations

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
            s["earlier_seconds"] = s.get("earlier_seconds", 0) + done
    elif s.get("start"):
        s["seconds"] = s.get("earlier_seconds", 0) + round(
            (datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])).total_seconds())
    return manifest


def restore(manifest: dict, stage: str, entry: dict) -> dict:
    """Put one stage's timing back as it was, leaving the other stage's marks as they are now."""
    manifest.setdefault("timing", {})[stage] = entry
    return manifest
