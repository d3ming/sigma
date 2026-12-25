"""Resolve public copies from Sigma's canonical transcript archive."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

POLICY = "transcript-withheld.json"


def withheld(root: Path) -> set[str]:
    path = root / POLICY
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"{POLICY} must be a regular file")
    if not path.exists():
        return set()
    records = json.loads(path.read_text())
    if not isinstance(records, dict) or any(
        not eid.strip() or not isinstance(reason, str) or not reason.strip() for eid, reason in records.items()
    ):
        raise ValueError(f"{POLICY} must map episode IDs to nonempty reasons")
    return set(records)


def read(root: Path, run_name: str, eid: str) -> tuple[str, str] | None:
    from . import private_words, timing
    from .ranked import LOCAL_PATH, PEM_PRIVATE_KEY, SECRET_VALUE
    from .transcripts import STAMP, partial

    runs = root / "runs"
    run = runs / run_name
    manifest = run / "manifest.json"
    if runs.is_symlink() or run.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        return None
    rows = [row for row in json.loads(manifest.read_text())["episodes"] if row["episode_id"] == eid]
    if len(rows) != 1:
        return None
    row = rows[0]
    if not row.get("has_transcript") or row.get("excluded") or partial(row):
        return None
    try:
        url = urlsplit(row.get("url") or "")
        public_url = url.scheme in {"https", "http"} and bool(url.hostname) and url.username is None and url.password is None
    except ValueError:
        public_url = False
    if not public_url and not re.fullmatch(r"[\w-]{11}", row.get("youtube_id") or "", re.ASCII):
        return None
    path = run / (row.get("file") or "")
    if path.is_symlink() or not path.is_file() or run.resolve() not in path.resolve().parents:
        return None
    content = path.read_bytes()
    sections = re.split(r"(?m)^## Transcript[ \t]*\n", content.decode("utf-8"))
    if len(sections) != 2:
        return None
    body = re.split(r"(?m)^#{1,6}[ \t]+", sections[1], maxsplit=1)[0]
    transcript = "\n".join(line for line in body.splitlines() if STAMP.match(line))
    if not transcript:
        return None
    with timing.span("site_private_words"):
        # Not ranked.private_hits: its "our portfolio" rule is for prose we write. Here a guest is talking about their own.
        if LOCAL_PATH.search(transcript) or PEM_PRIVATE_KEY.search(transcript) or SECRET_VALUE.search(transcript.lower()):
            print(f"[site] transcript of {eid} in {run_name} not hosted: it holds a credential or a local path")
            return None
        cache = Path(os.environ.get("SIGMA_SCAN_CACHE") or root / "feed_cache" / "private-words")
        if kinds := private_words.kinds(transcript, *private_words.load(), cache=cache):
            print(f"[site] transcript of {eid} in {run_name} not hosted: it holds {', '.join(kinds)}")
            return None
    return hashlib.sha256(content).hexdigest(), transcript + "\n"
