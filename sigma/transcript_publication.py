"""Resolve explicitly cleared copies from Sigma's canonical transcript archive."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

POLICY = "transcript-publications.json"


def approvals(root: Path) -> dict[str, dict]:
    path = root / POLICY
    if path.is_symlink():
        raise ValueError(f"{POLICY} must be a regular file")
    if not path.exists():
        return {}
    records = json.loads(path.read_text())
    if not isinstance(records, dict):
        raise ValueError(f"{POLICY} must map episode IDs to approvals")
    for eid, approval in records.items():
        if (not eid or not isinstance(approval, dict) or set(approval) != {"run", "sha256", "permission"}
                or not isinstance(approval["run"], str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", approval["run"])
                or not isinstance(approval["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", approval["sha256"])
                or not isinstance(approval["permission"], str) or not approval["permission"].strip()):
            raise ValueError(f"{POLICY}: invalid approval for {eid}")
    return records


def read(root: Path, eid: str, approval: dict) -> str:
    from .ranked import private_hits
    from .transcripts import STAMP, partial

    def fail(reason: str) -> ValueError:
        return ValueError(f"{POLICY}: {eid}: {reason}")

    exported = root / "published" / approval["run"] / "episodes.json"
    if exported.is_symlink() or not exported.is_file() or not any(
        row.get("episode_id") == eid for row in json.loads(exported.read_text())
    ):
        raise fail("the approved run must publish this episode")
    runs = root / "runs"
    run = runs / approval["run"]
    manifest = run / "manifest.json"
    if runs.is_symlink() or run.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        raise fail("source manifest missing or symlinked")
    rows = [row for row in json.loads(manifest.read_text())["episodes"] if row["episode_id"] == eid]
    if len(rows) != 1 or not rows[0].get("has_transcript") or partial(rows[0]):
        raise fail("one complete source transcript is required")
    path = run / (rows[0].get("file") or "")
    if path.is_symlink() or not path.is_file() or run.resolve() not in path.resolve().parents:
        raise fail("source transcript is missing or outside its run")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != approval["sha256"]:
        raise fail("approved source fingerprint differs")
    source = content.decode("utf-8")
    sections = re.split(r"(?m)^## Transcript[ \t]*\n", source)
    if len(sections) != 2 or not STAMP.match(transcript := sections[1].strip()):
        raise fail("source needs one unambiguous timestamped transcript section")
    if private_hits(transcript):
        raise fail("transcript failed the privacy check")
    return transcript + "\n"
