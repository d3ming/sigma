"""Checks of written text against the episode transcript it cites: copied wording, the speaker at a timestamp, the transcript's
last moment, and the words with the time they were spoken. report, editor, themes and rank use them."""
from __future__ import annotations

import re
from pathlib import Path

from .transcribe import numbered

PARAPHRASE_WORDS = 12  # a run this long copied verbatim from the transcript is a quote, not a paraphrase
TS_SLACK = 30  # seconds a timestamp may run past the last transcript line
NUM_TOKEN = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|[a-z]+|%")


def words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).split()


def norm_name(name: str) -> str:
    return " ".join(words(name))


def load_transcript(run_dir: Path, row: dict) -> tuple[float | None, set[tuple[str, ...]], list[tuple[float, str | None]]]:
    """(last timestamp, copied-word runs, explicit speaker labels) for the episode's .md."""
    from .fetch import segments_from_md

    md = run_dir / row["file"] if row.get("file") else None
    segs = segments_from_md(md.read_text()) if md and md.exists() else []
    if not segs:
        return None, set(), []
    said = words(" ".join(s["text"].partition(":")[2] if explicit_speaker(s["text"]) else s["text"] for s in segs))
    n = PARAPHRASE_WORDS
    grams = {tuple(said[i:i + n]) for i in range(len(said) - n + 1)}
    return max(s["start"] for s in segs), grams, [(s["start"], explicit_speaker(s["text"])) for s in segs]


def explicit_speaker(text: str) -> str | None:
    m = re.match(
        r"^([A-Z][A-Za-z0-9.'’\-]*(?:\s+(?:[A-Z][A-Za-z0-9.'’\-]*|speaker|host|guest|interviewer|moderator|analyst|ceo|cfo|of|de|van)){1,5}"
        r"(?:\s+\([A-Za-z0-9 ._'-]{1,40}\))?):\s+\S", text)
    if m:
        return m.group(1).strip()
    role = re.match(r"^(Host|Guest|Interviewer|Moderator|Analyst|CEO|CFO|Speaker\s+\d+):\s+\S", text, re.I)
    return role.group(1).strip() if role else None


def speaker_keys(name: str) -> set[str]:
    keys = {norm_name(name)}
    base = re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()
    if base != name:
        keys.add(norm_name(base))
    return keys


def speaker_error(name: str | None, timestamp: int | None, labels: list[tuple[float, str | None]]) -> str | None:
    if not name or norm_name(name) in {"unknown", "unidentified"} or timestamp is None:
        return None
    starts = [ts for ts, _ in labels if ts <= timestamp]
    if not starts:
        return None
    nearest = max(starts)
    current = [label for ts, label in labels if ts == nearest]
    if any(label is None for label in current) or (not numbered(name) and all(map(numbered, current))):
        return None
    at_time = current
    if not at_time or any(speaker_keys(name) & speaker_keys(label) for label in at_time):
        return None
    return ", ".join(dict.fromkeys(at_time))


def longest_copy(text: str, grams: set[tuple[str, ...]]) -> list[str]:
    """The longest run of words from text that is also in the transcript (>= PARAPHRASE_WORDS), else []."""
    said, n = words(text), PARAPHRASE_WORDS
    best: list[str] = []
    i = 0
    while i + n <= len(said):
        if tuple(said[i:i + n]) in grams:
            j = i + n
            while j < len(said) and tuple(said[j - n + 1:j + 1]) in grams:
                j += 1
            if j - i > len(best):
                best = said[i:j]
            i = j - n + 1
        i += 1
    return best


def whisper_digits(text: str) -> str:
    """Rejoin numbers Whisper splits: "$ 100, 000" or "70 000" -> 100,000; "$ 10, 950" -> 10,950; "$ 1. 1 trillion" -> 1.1 trillion."""
    if "000" in text:
        for _ in range(3):
            text = re.sub(r"(?<![\d.])(\d{1,3}(?:,\d{3})*)(?:, | )(000)(?!\d)", r"\1,\2", text)
    if "$" in text:
        text = re.sub(r"(\$ ?\d{1,3}), (\d{3})(?!\d)", r"\1,\2", text)
    if ". " in text:
        text = re.sub(r"(?<![\d.])(\d+)\. (\d+)(?=\s+(?:thousand|million|billion|trillion|percent)\b|%)", r"\1.\2", text, flags=re.I)
    return text


def stream(segs: list[dict]) -> list[tuple[str, float]]:
    """(word, segment start) for every word of the segments; speaker prefixes and hyphens removed."""
    return [(w, s["start"]) for s in segs
            for w in NUM_TOKEN.findall(whisper_digits(re.sub(r"^(?:speaker\s*\d+:)\s*", "", s["text"], flags=re.I))
                                       .lower().replace("-", " "))]
