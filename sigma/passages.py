"""One transcript cut into parts that can each be read alone, and the map that says what each part holds.

The site (sigma.site) and the local library folder (sigma.library_map) both use this, so they cut, name and describe a transcript the same way.
A part starts where a section of the episode's outline starts. A stretch the outline skips is its own part, marked as not summarized.
An episode with no outline is cut by time. A part's address is the second it starts at, on the transcript's own clock.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import voices as voice_mod
from .catalog import looks_like_name
from .grounding import explicit_speaker
from .markup import COMMON, fmt_ts, mt, plural
from .transcribe import numbered

SKIPPED_SECONDS = 90
TIMED_SECONDS = 480
MAX_CHARS = 16000
WORDS_SHOWN = 8
DOMINANT = 0.7
AGREEMENT = 0.9
STATED_AGREEMENT = 0.8
SPREAD = 0.2
LINE = re.compile(r"^\[(\d+(?::\d\d){1,2})\][ \t]*(.*)$")
WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]*[A-Za-z]")


@dataclass
class Turn:
    line: int
    at: int
    text: str

    @property
    def speaker(self) -> str | None:
        return explicit_speaker(self.text)

    @property
    def said(self) -> str:
        return self.text.partition(":")[2].strip() if self.speaker else self.text


@dataclass
class Part:
    kind: str
    turns: list[Turn]
    title: str = ""
    summary: str = ""
    covers: tuple[int, int] | None = None
    end: int = 0
    words: list[str] = field(default_factory=list)

    @property
    def start(self) -> int:
        return self.turns[0].at

    @property
    def key(self) -> str:
        return f"t{self.start}"

    @property
    def chars(self) -> int:
        return sum(len(t.text) + 12 for t in self.turns)

    @property
    def span(self) -> str:
        return f"{fmt_ts(self.start)}–{fmt_ts(self.end)}"

    @property
    def name(self) -> str:
        return self.title or ("Not summarized" if self.kind == "skipped" else "Timed part")


def turns_of(text: str) -> list[Turn]:
    """Every timestamped line with its line number, from an episode file or from a transcript alone."""
    lines = text.splitlines()
    first = next((n for n, line in enumerate(lines) if line.rstrip() == "## Transcript"), -1) + 1
    out = []
    for n, line in enumerate(lines[first:], first + 1):
        if first and re.match(r"^#{1,6}[ \t]+", line):
            break
        if m := LINE.match(line):
            seconds = 0
            for piece in m[1].split(":"):
                seconds = seconds * 60 + int(piece)
            out.append(Turn(n, seconds, m[2]))
    return out


def line_holding(turns: list[Turn], second: int) -> int:
    """Index of the first line at the stamp that is being spoken at `second`."""
    at = max((t.at for t in turns if t.at <= second), default=turns[0].at)
    return next(i for i, t in enumerate(turns) if t.at == at)


def _split(part: Part) -> list[Part]:
    pieces = math.ceil(part.chars / MAX_CHARS)
    if pieces < 2:
        return [part]
    groups, size = [[]], 0
    for turn in part.turns:
        if size >= part.chars / pieces and turn.at > groups[-1][0].at and len(groups) < pieces:
            groups.append([])
            size = 0
        groups[-1].append(turn)
        size += len(turn.text) + 12
    named = part.title and len(groups) > 1
    return [Part(part.kind, g, f"{part.title} ({n} of {len(groups)})" if named else part.title, part.summary if n == 1 else "",
                 part.covers) for n, g in enumerate(groups, 1)]


def _timed(kind: str, turns: list[Turn]) -> list[Part]:
    parts: list[Part] = []
    for turn in turns:
        if not parts or turn.at - parts[-1].start >= TIMED_SECONDS:
            parts.append(Part(kind, []))
        parts[-1].turns.append(turn)
    if len(parts) > 1 and turns[-1].at - parts[-1].start < TIMED_SECONDS / 2:
        parts[-2].turns += parts.pop().turns
    return parts


def cut(turns: list[Turn], outline: list[dict]) -> list[Part]:
    """Every line of the transcript in exactly one part, in order."""
    if not turns:
        return []
    sections = sorted(outline, key=lambda s: s["start"])
    marks: list[tuple[int, dict | None]] = []
    if not sections or sections[0]["start"] - turns[0].at >= SKIPPED_SECONDS:
        marks.append((0, None))
    for here, after in zip(sections, [*sections[1:], None]):
        marks.append((line_holding(turns, here["start"]) if marks else 0, here))
        until = after["start"] if after else turns[-1].at
        if until - here["end"] >= SKIPPED_SECONDS:
            marks.append((next(i for i, t in enumerate(turns) if t.at > here["end"]), None))
    parts: list[Part] = []
    for (first, section), after in zip(marks, [*marks[1:], None]):
        lines = turns[first:after[0] if after else len(turns)]
        if lines and section:
            parts += _split(Part("section", lines, section["title"], section["text"], (section["start"], section["end"])))
        elif lines:
            parts += [piece for part in _timed("skipped" if sections else "timed", lines) for piece in _split(part)]
    for part, after in zip(parts, [*parts[1:], None]):
        part.end = after.start if after else turns[-1].at
    _describe(parts)
    return parts


def _describe(parts: list[Part]) -> None:
    """Give each part the words it uses more than the rest of the episode does."""
    counts, shown = [], defaultdict(Counter)
    for part in parts:
        count: Counter = Counter()
        for word in WORD.findall(" ".join(t.said for t in part.turns).replace("’", "'")):
            low = re.sub(r"'s$", "", word.lower())
            if len(low) > 2 and low not in COMMON and low.split("'")[0] not in COMMON:
                count[low] += 1
                shown[low][re.sub(r"'s$", "", word)] += 1
        counts.append(count)
    spread = Counter(w for count in counts for w in count)
    for part, count in zip(parts, counts):
        score = {w: n * math.log((len(parts) + 1) / spread[w]) for w, n in count.items() if n > 1}
        part.words = [shown[w].most_common(1)[0][0] for w in sorted(score, key=lambda w: (-score[w], w))[:WORDS_SHOWN]]


def part_at(parts: list[Part], second: int) -> Part:
    return next((p for p in reversed(parts) if p.start <= second), parts[0])


def plain_name(name: str) -> str:
    return re.sub(r"^(?:Dr|Mr|Ms|Mrs|Prof)\.?\s+", "", " ".join(str(name or "").split()))


STATED = re.compile(r"(Speaker \d+) is (?:(?:the )?(?:co-?)?host |(?:the )?guest )?([A-Z][\w’'-]+(?: (?:[A-Z]\.|[A-Z][\w’'-]+))+)")


def names_of(turns: list[Turn], evidence: list[tuple[str, int, int]], note: str = "") -> dict[str, tuple[str, int]]:
    """{numbered voice: (name, how many checked attributions agree)} from (speaker, start, end) in the run's own checked output
    and from the editor's note, where it says "Speaker 1 is …". A voice the note does not name stays unnamed when fewer than two
    attributions fall in its turns, or when they sit close together: a news show reuses one label for guest after guest.
    Any voice stays unnamed when they disagree about who it is."""
    votes: dict[str, Counter] = defaultdict(Counter)
    when: dict[tuple[str, str], list[int]] = defaultdict(list)
    for name, start, end in evidence:
        name = plain_name(name)
        if not looks_like_name(name):
            continue
        heard: Counter = Counter()
        for t in turns:
            if start <= t.at <= end and t.speaker:
                heard[t.speaker] += len(t.said)
        if heard:
            voice, size = heard.most_common(1)[0]
            if numbered(voice) and size >= DOMINANT * sum(heard.values()):
                votes[voice][name] += 1
                when[voice, name].append(start)
    stated = {voice: plain_name(name) for voice, name in STATED.findall(note or "")}
    out = {}
    for voice in {**votes, **stated}:
        names = votes[voice] + Counter({stated[voice]: 2} if voice in stated else {})
        name, n = names.most_common(1)[0]
        heard_at = [t.at for t in turns if t.speaker == voice]
        spread = voice in stated or n > 1 and max(when[voice, name]) - min(when[voice, name]) >= SPREAD * (heard_at[-1] - heard_at[0])
        if n > 1 and n >= (STATED_AGREEMENT if voice in stated else AGREEMENT) * sum(names.values()) and spread and heard_at:
            out[voice] = (name, n)
    return out


def evidence_of(insights: list[dict], claims: list[dict], tips: list[dict]) -> list[tuple[str, int, int]]:
    """Checked attributions: an edited insight's interval, half a minute from a claim's timestamp, a guide tip's cited seconds."""
    return ([(i["speaker"], i["start"], i["end"]) for i in insights]
            + [(c["speaker"], c["timestamp"], c["timestamp"] + 30) for c in claims if c.get("speaker") and isinstance(c.get("timestamp"), int)]
            + [(t["speaker"], a, b) for t in tips for a, b in t["spans"]])


def voices(turns: list[Turn], names: dict) -> str:
    """Who speaks in these lines, saying plainly which voices have no known name."""
    if isinstance(names, dict) and "voices" in names:
        return voice_mod.describe_voices(turns, names)
    heard = list(dict.fromkeys(t.speaker for t in turns if t.speaker))
    if not heard:
        return "the transcript does not mark who is speaking"
    known = [f"{v} is {names[v][0]}" for v in heard if v in names] + [v for v in heard if not numbered(v)]
    unknown = [v for v in heard if numbered(v) and v not in names]
    return "; ".join(known + ([f"{', '.join(unknown)}: name not known"] if unknown else []))


def clock_note(source: str | None, clock: dict | None) -> str:
    """Which recording the times belong to, and how the video differs."""
    if "youtube" in str(source or "").lower():
        return "Times are the YouTube video's."
    if not clock:
        return "Times are the podcast audio's. A video of the episode can run earlier or later."
    offset = clock["offset"]
    if not offset:
        return "Times are the podcast audio's, and the YouTube video matches them."
    return f"Times are the podcast audio's. The YouTube video reaches each moment {abs(offset)} seconds {'earlier' if offset > 0 else 'later'}."


def map_lines(parts: list[Part], names: dict[str, tuple[str, int]], where, claims: dict[str, list[str]] | None = None) -> list[str]:
    """The map: one entry per part, in order. `where(part)` is how to open it; `claims` are lines to list under a part, by its key."""
    out = []
    for part in parts:
        partial = part.covers and (part.end - part.covers[1] > 10 or part.covers[0] - part.start > 10) and not re.search(r"\(\d+ of \d+\)$", part.title)
        facts = [f"{part.chars:,} characters", voices(part.turns, names)]
        if partial:
            facts.append(f"the summary covers {fmt_ts(part.covers[0])}–{fmt_ts(part.covers[1])}")
        if part.words:
            facts.append(f"words used most here: {', '.join(part.words)}")
        out += [f"### {part.span} {mt(part.name)}", "", where(part) + " · " + " · ".join(mt(f) for f in facts), ""]
        if part.summary:
            out += [mt(part.summary), ""]
        if claims and claims.get(part.key):
            out += [*claims[part.key], ""]
    return out


def map_intro(parts: list[Part]) -> str:
    skipped = sum(p.kind == "skipped" for p in parts)
    length = fmt_ts(parts[-1].end)
    if parts[0].kind == "timed":
        return (f"This episode has no outline, so its transcript is cut by time into {plural(len(parts), 'part')}. Together they hold all of it, to {length}.")
    return (f"{plural(len(parts), 'part')} hold the whole transcript, to {length}."
            + (f" {skipped} of them {'is a stretch' if skipped == 1 else 'are stretches'} the outline skips, marked “Not summarized”." if skipped else ""))
