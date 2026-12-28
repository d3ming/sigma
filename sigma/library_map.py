"""The local library folder: from one entry file to subjects, shows and people, to one map per episode, to exact lines of a transcript.

Everything under <data root>/library is written by code from the runs and the published collection, and nothing else reads it to
decide anything. It copies no transcript: a map names the saved file and the lines each part holds. It covers private and
unpublished recordings, marks them, and stays out of git and out of the site build."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import os
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import clock, guide, passages, same, transcript_publication, transcripts, voices
from . import entities as ents
from .catalog import episode_path, parse_speaker, person_slug
from .collection import collect, hosted_transcripts, subject_episodes
from .library import video_clock
from .links import yt_id
from .markup import fmt_ts, human_date, md_of, plural
from .site_config import load as load_site_identity

FOLDER = "library"
STATE = "state.json"
PRIVATE = "UNPUBLISHED"
NOTICE = "Written by `sigma library map` from the saved runs. Do not edit: the next refresh replaces it."
INPUTS = ("published/**/*.json", "runs/*/manifest.json", "runs/*/editor.json", "runs/*/ranked.json", "runs/*/voices.json", "runs/*/*.md", "guides/*.json",
          "entities.json", same.RECORD, transcript_publication.POLICY, "withheld.json", "site.json", "sources.yaml")


@dataclass
class Recording:
    id: str
    title: str
    show: str
    date: str
    status: str
    path: str = ""
    page: str = ""
    public: bool = False
    turns: list = field(default_factory=list)
    parts: list = field(default_factory=list)
    names: dict = field(default_factory=dict)
    voice_map: dict | None = None
    note: str = ""
    overview: str = ""
    insights: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    guests: list = field(default_factory=list)
    topics: list = field(default_factory=list)
    guessed: bool = False
    copies: list = field(default_factory=list)
    digest: str = ""
    clock: dict | None = None
    link: str | None = None

    @property
    def map(self) -> str:
        return f"{FOLDER}/episodes/{Path(episode_path(self.id)).stem}.md"

    @property
    def private(self) -> bool:
        return not self.page

    @property
    def line(self) -> str:
        size = f"{fmt_ts(self.parts[-1].end)}, {plural(len(self.parts), 'part')}" if self.parts else "no transcript saved"
        return " | ".join(["- " + (self.date or "no date"), self.show or "no show", " ".join(self.title.split()), ", ".join(self.guests) or "no guest recorded",
                           PRIVATE if self.private else "published", size, self.map])

    def at(self, second: int) -> str:
        """The file and line where that second is spoken."""
        return f"{self.path}:{self.turns[passages.line_holding(self.turns, second)].line}" if self.turns else "no transcript saved"


def _read(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def _outlines(root: Path) -> dict[tuple[str, str], dict]:
    """{(run, episode id): what an editor wrote about it}."""
    return {(path.parent.name, e["episode_id"]): e for path in sorted((root / "runs").glob("*/editor.json"))
            for e in _read(path, {}).get("episodes", [])}


def _voices_maps(root: Path) -> dict[tuple[str, str], dict]:
    return {(path.parent.name, e["episode_id"]): e for path in sorted((root / "runs").glob("*/voices.json"))
            for e in _read(path, {}).get("episodes", [])}


def _ranked_claims(root: Path) -> dict[tuple[str, str], list[dict]]:
    return {(path.parent.name, e["episode_id"]): [{"text": c["claim"], "speaker": c.get("speaker"), "timestamp": c.get("timestamp")} for c in e.get("claims") or []]
            for path in sorted((root / "runs").glob("*/ranked.json")) for e in _read(path, {}).get("episodes", [])}


def _published(root: Path) -> tuple[object, dict, str]:
    """(the collection the site shows, its episodes by id, the public origin); an empty collection when nothing is published here."""
    if not (root / "published").is_dir():
        return None, {}, ""
    origin = load_site_identity(root / "site.json").base_url
    found = collect(root / "published", ents.load(root / "entities.json"), origin)
    return found, found.allreg, origin


def recordings(root: Path) -> tuple[list[Recording], list[dict]]:
    """Every episode that is published or has a saved transcript, newest first, and the subjects that have a page of their own."""
    ent = ents.load(root / "entities.json")
    found, shown, origin = _published(root)
    public = hosted_transcripts(root, found) if found else {}
    kept = same.load(root)
    rows: dict[str, list[tuple[Path, dict]]] = defaultdict(list)
    for run, row in transcripts.manifest_rows(root / "runs"):
        rows[kept.get(row["episode_id"], row["episode_id"])].append((run, row))
    outlines, ranked, vmaps = _outlines(root), _ranked_claims(root), _voices_maps(root)
    subjects = [{**g, "advice": guide.load(root, g["id"])} for g in ent.groups if not g["rated"]]
    out = []
    for eid in rows.keys() | shown.keys():
        e, saved = shown.get(eid, {}), rows.get(eid, [])
        copies = transcripts.runs_copies([(run, row) for run, row in saved if row.get("has_transcript")])
        cited = e.get("_hosted_source")
        chosen = next((c for c in copies if cited and (c.run, c.row["episode_id"]) == tuple(cited)), None) or transcripts.choose(copies)[0] or max(copies, key=lambda c: c.end, default=None)
        if not e.get("page") and not chosen:
            continue
        row = chosen.row if chosen else saved[-1][1] if saved else {}
        out.append(_recording(root, eid, e, row, chosen, copies, public, origin, outlines, ranked, vmaps, ent, subjects))
    return sorted(out, key=lambda r: (r.date, r.id), reverse=True), subjects


def _recording(root, eid, e, row, chosen, copies, public, origin, outlines, ranked, vmaps, ent, subjects) -> Recording:
    published_on = e.get("published") or row.get("published")
    r = Recording(eid, e.get("title") or row.get("title") or eid, e.get("show") or row.get("source") or "",
                  clock.publication_day(published_on)[:10] if published_on else e.get("date") or "", "",
                  page=origin + md_of(e["page"]) if e.get("page") else "", public=eid in public)
    raw = chosen.path.read_bytes() if chosen else b""
    r.digest = hashlib.sha256(raw).hexdigest()
    key = (chosen.run, chosen.row["episode_id"]) if chosen else None
    written = outlines.get(key) or {}
    if written.get("source_sha256") not in (None, r.digest):
        written = {}
    own = [c for c in e.get("claims") or [] if key and c.get("run") == key[0]] or ([] if e.get("page") else ranked.get(key) or [])
    r.claims = [c for c in own if isinstance(c.get("timestamp"), int)]
    use = e if e.get("page") else written
    r.insights, r.overview = use.get("key_insights") or [], use.get("overview") or ""
    if e.get("page"):
        r.topics = e.get("topics") or []
    else:
        r.topics = written.get("topics") or row.get("topics") or ent.show_topics.get(ents.slug(r.show), [])
        if not r.topics and chosen and (named := next((g for g in subjects if g["id"] in chosen.run.split("-")), None)):
            r.topics, r.guessed = named["topics"][:1], True
    if chosen:
        r.path = chosen.path.relative_to(root).as_posix()
        vmap = vmaps.get(key)
        if vmap and vmap.get("source_sha256") != r.digest:
            vmap = None
        r.voice_map = vmap
        r.turns = voices.apply_diarization(passages.turns_of(raw.decode("utf-8", errors="replace")), vmap)
        r.parts = passages.cut(r.turns, use.get("dense_summary") or [])
        tips = [s for g in subjects if g["advice"] for tip in g["advice"]["tips"] for s in tip["sources"] if s["episode_id"] == eid]
        r.names = vmap if vmap else passages.names_of(r.turns, passages.evidence_of(r.insights, r.claims, tips), use.get("context") or "")
        video = row.get("youtube_id") or yt_id(row.get("youtube_url") or e.get("youtube_url"))
        r.clock = video_clock({**row, "youtube_id": video, "youtube_clock": e.get("youtube_clock") or row.get("youtube_clock")})
        r.link = f"https://www.youtube.com/watch?v={r.clock['video']}" if r.clock else row.get("url") or e.get("url")
        short = transcripts.partial(chosen.row)
        r.note = (f"THIS TRANSCRIPT IS INCOMPLETE: {short}. " if short else "") + passages.clock_note(row.get("transcript_source"), r.clock)
        r.copies = sorted({c.path.relative_to(root).as_posix() for c in copies if c.path != chosen.path})
    named_from_voices = voices.named_people(r.voice_map) if r.voice_map else [name for name, _ in r.names.values()]
    said_by = [parse_speaker(x.get("speaker"))[0] for x in [*r.insights, *r.claims]] + named_from_voices
    listed = [s["name"] for s in e.get("speakers") or [] if isinstance(s, dict) and s.get("name")]
    r.guests = list({person_slug(n): n for n in map(passages.plain_name, [*listed, *filter(None, said_by)])}.values())
    r.status = (f"{PRIVATE}. Its transcript and notes are private to this data root, so do not quote or link them in public. The site may list its title." if r.private
                else "published, with its transcript" if r.public
                else "published, but its transcript is NOT public: do not quote the words below in public.")
    return r


def _points(r: Recording) -> list[str]:
    said = [(i["start"], f"{i['title']}. {i['text']}", i.get("speaker")) for i in r.insights] or [(c["timestamp"], c["text"], c.get("speaker")) for c in r.claims]
    return [f"- [{fmt_ts(second)}] {' '.join(text.split())} ({who or 'speaker not named'}) → {r.at(second)}" for second, text, who in sorted(said, key=lambda x: x[0])]


def _where(r: Recording, part: passages.Part) -> str:
    first, last = part.turns[0].line, part.turns[-1].line
    return f"`{r.path}` lines {first}–{last} (Read offset {first}, limit {last - first + 1}; `sed -n {first},{last}p`)"


def episode_map(r: Recording) -> str:
    out = [f"# {' '.join(r.title.split())}", "", f"{r.show}, {human_date(r.date) if r.date else 'date not recorded'}", "",
           f"- Status: {r.status}", f"- Episode id: `{r.id}`", *([f"- Public page: {r.page}"] if r.page else [])]
    if not r.parts:
        return "\n".join([*out, "- No timestamped transcript is saved in `runs/`.", ""])
    voice_line = ([f"- Voices: {voices.describe_voices(r.turns, r.voice_map, include_evidence=True)}. Stored in `runs/{r.path.split('/')[1]}/voices.json`."]
                  if r.voice_map else
                  [f"- Names: {passages.voices(r.turns, r.names)}. Names come from this episode's checked notes, not the recording, and a label can also take in a clip or an ad."]
                  if r.names else [])
    out += [f"- Whole transcript: `{r.path}`, {sum(p.chars for p in r.parts):,} characters, sha256 {r.digest[:12]}",
            f"- {r.note} A machine wrote down the words, so names and numbers can be wrong.",
            *voice_line,
            *([f"- Other saved copies, not used here: {', '.join(f'`{p}`' for p in r.copies)}"] if r.copies else [])]
    if r.overview:
        out += ["", " ".join(r.overview.split())]
    if points := _points(r):
        out += ["", "## Checked points", "", "Each one paraphrases what was said, and ends with the file and line to quote from.", "", *points]
    return "\n".join([*out, "", "## Map of the recording", "", passages.map_intro(r.parts) + " Read only the lines you need. If a part's first line does not carry the start time given here, this map is out of date.", "",
                      *passages.map_lines(r.parts, r.names, lambda p: _where(r, p))])


LINE = "Each line: date | show | title | guests | published or UNPUBLISHED | length | its map."


def _listing(title: str, rows: list[Recording], intro: str = "") -> str:
    return "\n".join([f"# {title}", "", *([intro, ""] if intro else []), LINE, "", *(r.line for r in rows), ""])


def _subject(group: dict, rows: list[Recording]) -> str:
    """A subject with its own page: its tips and every passage of its episodes, one line each, so one read or grep covers it."""
    known = {r.id: r for r in rows}
    out = [f"# {group['name']}", "", *([group["about"], ""] if group["about"] else []), "## Episodes", "", LINE, "", *(r.line for r in rows)]
    if any(r.guessed for r in rows):
        out += ["", "Filed here by the name of the run, because no topic is recorded: " + "; ".join(r.title for r in rows if r.guessed) + "."]
    if group["advice"]:
        out += ["", "## Tips", "", f"Each tip and the lines behind it. The full text is in `guides/{group['id']}.json`.", ""]
        for tip in group["advice"]["tips"]:
            cited = [f"{s['speaker']} {fmt_ts(a)}–{fmt_ts(b)} → {known[s['episode_id']].at(a)}" for s in tip["sources"] if s["episode_id"] in known for a, b in s["spans"]]
            out.append(f"- {tip['title']} | {'; '.join(cited)}")
    out += ["", "## Every passage", "", "Time, topic, words used most in it, first line. “Not summarized” marks a stretch no summary covers.", ""]
    for r in rows:
        out += [f"### {r.title} ({PRIVATE if r.private else 'published'})", "", f"Map: `{r.map}`", "",
                *(f"- {p.span} {p.name}: {', '.join(p.words)} → {r.path}:{p.turns[0].line}" for p in r.parts), ""]
    return "\n".join(out)


def _person(name: str, rows: list[Recording]) -> str:
    out = [f"# {name}", "", "Episodes they are credited in, newest first, with the checked points credited to them. Each point ends with the file and line to quote from.", ""]
    for r in rows:
        mine = [p for p in ([(i["start"], i["title"], i.get("speaker")) for i in r.insights] or [(c["timestamp"], c["text"], c.get("speaker")) for c in r.claims])
                if person_slug(parse_speaker(p[2])[0] or "") == person_slug(name)]
        out += [r.line, *(f"  - [{fmt_ts(at)}] {' '.join(text.split())} → {r.at(at)}" for at, text, _ in sorted(mine, key=lambda p: p[0]))]
    return "\n".join([*out, ""])


def _readme(root: Path, rows: list[Recording], subjects: list[str], counts: dict, made: str) -> str:
    heard = [r for r in rows if r.parts]
    private = sum(r.private for r in rows)
    return f"""# Sigma library: start here

{plural(len(rows), 'episode')}, {len(heard)} with a saved transcript. {len(rows) - private} have a public page and {private} do not. Made {made}.

Every path in this folder starts at the data root, the folder above this one: `{root}`.

## From a question to the exact words

1. **You know a likely word.** `grep -rniE "word|other word" library/episodes library/subjects` finds the topic. `grep -rniE "word|other word" runs --include="*.md" --exclude-dir=rank` searches everything said. A map names the copy its line numbers belong to. If a command line is available, `sigma search --text "words" --subject parenting` ranks passages instead.
2. **You know the subject, show or person.** Open one list below. Each line ends with the episode's map.
3. **Open the map.** It gives every part of the recording: time, topic, who speaks, size, and the lines that hold it. Stretches no summary covers are listed too, marked “Not summarized”.
4. **Read only those lines** of the transcript, then the lines before or after if the answer runs on.

Nothing found by topic does not mean it was never said: search `runs` before you say so. Quote with speaker, show, date and time. Use a name only where the map gives one.

## Lists

- `library/episodes.md`: every episode, newest first, one line each. It is long, so grep it.
- `library/shows.md`: {counts['shows']} shows, each with its own list.
- `library/people.md`: {counts['people']} people, each with what they are credited with and where they said it.
- Subjects: {'; '.join(subjects) or 'none recorded yet'}.

## Private or public

`{PRIVATE}` on a line or a map means the recording has no public page and its transcript is private to this folder. Never quote, link or publish it. Everything else has a public page, named on its map.

## Is this up to date?

`sigma library map --check` says so, and names what changed. `sigma library map` rebuilds the folder. Transcribing, scoring, editing and exporting a run do it too. Without the command, `find runs published guides -newer library/README.md -name "*.json"` lists what changed since. {NOTICE}
"""


def catalog(rows: list[Recording], ent: ents.Entities) -> dict[str, dict]:
    """What `sigma search` needs to say where a passage is, by episode id."""
    groups = {topic: g["id"] for g in ent.groups for topic in g["topics"]}
    return {r.id: {"title": r.title, "show": r.show, "date": r.date, "guests": r.guests, "map": r.map, "path": r.path, "page": r.page, "public": r.public, "clock": r.clock, "link": r.link,
                   "subjects": sorted({*r.topics, *(groups[t] for t in r.topics if t in groups)}),
                   "parts": [[p.start, p.end, p.turns[0].line, p.turns[-1].line, p.name] for p in r.parts]} for r in rows}


def pages(root: Path) -> tuple[dict[str, str], dict[str, dict]]:
    """({path under library/: text}, catalog), all of it."""
    rows, subjects = recordings(root)
    out = {r.map.removeprefix(FOLDER + "/"): episode_map(r) for r in rows}
    out["episodes.md"] = _listing("Every episode", rows)
    shows, people, names = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        shows[ents.slug(r.show) or "no-show"].append(r)
        for name in r.guests:
            people[person_slug(name)].append(r)
            names[person_slug(name)].append(name)
    out |= {f"shows/{key}.md": _listing(own[0].show or "No show recorded", own) for key, own in shows.items()}
    out["shows.md"] = "\n".join(["# Shows", "", *(f"- {own[0].show or 'No show recorded'} | {plural(len(own), 'episode')} | {FOLDER}/shows/{key}.md"
                                                    for key, own in sorted(shows.items())), ""])
    out |= {f"people/{key}.md": _person(max(names[key], key=names[key].count), own) for key, own in people.items()}
    out["people.md"] = "\n".join(["# People", "", *(f"- {max(names[key], key=names[key].count)} | {plural(len(own), 'episode')} | {FOLDER}/people/{key}.md"
                                                      for key, own in sorted(people.items())), ""])
    listed, grouped = [], ents.load(root / "entities.json")
    for g in subjects:
        if own := [r for r in rows if set(r.topics) & set(g["topics"])]:
            out[f"subjects/{g['id']}.md"] = _subject(g, own)
            listed.append(f"{g['name']} ({len(own)}) `{FOLDER}/subjects/{g['id']}.md`")
    for g in grouped.groups:
        for topic in g["topics"] if g["rated"] else []:
            if own := [r for r in rows if topic in r.topics]:
                out[f"subjects/{topic}.md"] = _listing(grouped.topic_names[topic], own)
                listed.append(f"{grouped.topic_names[topic]} ({len(own)}) `{FOLDER}/subjects/{topic}.md`")
    if unfiled := [r for r in rows if not r.topics]:
        out["subjects/unfiled.md"] = _listing("No subject recorded", unfiled)
        listed.append(f"no subject recorded ({len(unfiled)}) `{FOLDER}/subjects/unfiled.md`")
    out["README.md"] = _readme(root, rows, listed, {"shows": len(shows), "people": len(people)}, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    return out, catalog(rows, grouped)


def _inputs(root: Path) -> dict[str, str]:
    """A fingerprint of everything the folder is made from, the code included."""
    found = {path.relative_to(root).as_posix(): path.stat() for pattern in INPUTS for path in root.glob(pattern)}
    code = hashlib.sha256(b"".join(Path(__file__).with_name(name).read_bytes() for name in ("library_map.py", "passages.py", "collection.py", "catalog.py", "voices.py")))
    return {**{name: f"{s.st_size}-{s.st_mtime_ns}" for name, s in sorted(found.items())}, "code": code.hexdigest()}


def _digest(text: bytes) -> str:
    return hashlib.sha256(text).hexdigest()[:16]


def saved(root: Path) -> dict:
    """The state the last refresh left, or an empty one when there is none to trust."""
    try:
        return _read(root / FOLDER / STATE, {})
    except ValueError:
        return {}


def _moved(now: dict[str, str], then: dict[str, str]) -> list[str]:
    return [f"{'new' if name not in then else 'gone' if name not in now else 'changed'}: {name}" for name in sorted(now.keys() | then.keys()) if now.get(name) != then.get(name)]


def behind(root: Path) -> str | None:
    """Why a folder that was made no longer matches the runs, in a few words; None when it matches or was never made."""
    then = saved(root).get("inputs")
    moved = _moved(_inputs(root), then) if then else []
    return f"{moved[0]}{f' and {len(moved) - 1} more' if len(moved) > 1 else ''}" if moved else None


def stale(root: Path) -> list[str]:
    """What makes the folder wrong now, one line each; empty when it matches the runs."""
    folder, state = root / FOLDER, saved(root)
    if not state:
        return ["the folder has not been made"]
    out = _moved(_inputs(root), state["inputs"])
    for name, digest in state["files"].items():
        path = folder / name
        if not path.is_file():
            out.append(f"missing: {FOLDER}/{name}")
        elif _digest(path.read_bytes()) != digest:
            out.append(f"edited by hand: {FOLDER}/{name}")
    return out


def refresh(root: Path) -> dict | None:
    """Bring the folder up to date, or return None when it already is. Readers never see half a file, and the entry file is written last."""
    root = root.resolve()
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    _keep_out_of_git(root)
    with open(folder / "refresh.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not stale(root):
            return None
        inputs = _inputs(root)
        with contextlib.redirect_stdout(io.StringIO()):
            made, episodes = pages(root)
        made[".ignore"] = "!*\nstate.json\nrefresh.lock\n"
        changed = 0
        for name in sorted(made, key=lambda n: n == "README.md"):
            changed += _put(folder / name, made[name].encode())
        for path in [p for sub in ("episodes", "shows", "people", "subjects") for p in (folder / sub).glob("*.md")]:
            if path.relative_to(folder).as_posix() not in made:
                path.unlink()
        _put(folder / STATE, json.dumps({"inputs": inputs, "episodes": episodes, "files": {name: _digest(text.encode()) for name, text in made.items()}}, ensure_ascii=False).encode())
        return {"files": len(made), "changed": changed, "bytes": sum(len(t.encode()) for t in made.values())}


def _keep_out_of_git(root: Path) -> None:
    """Exclude the folder in this checkout only. A .gitignore line would also hide it from search tools that honor .gitignore."""
    found = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel", "--git-path", "info/exclude"], capture_output=True, text=True)
    if found.returncode:
        return
    top, exclude = found.stdout.splitlines()
    if subprocess.run(["git", "-C", str(root), "check-ignore", "-q", f"{FOLDER}/README.md"], capture_output=True).returncode == 0:
        return
    path, rule = root / exclude, f"/{(root / FOLDER).relative_to(Path(top).resolve()).as_posix()}/*"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*lines, rule]) + "\n", encoding="utf-8")


def _put(path: Path, text: bytes) -> bool:
    if path.is_file() and path.read_bytes() == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(text)
    tmp.replace(path)
    return True


def main(root: Path, check: bool = False) -> None:
    if check:
        if wrong := stale(root.resolve()):
            sys.exit("\n".join([*(f"[library] {x}" for x in wrong[:20]), f"[library] out of date: {plural(len(wrong), 'difference')}; run sigma library map"]))
        print(f"[library] {root / FOLDER} is up to date")
        return
    done = refresh(root)
    print(f"[library] {root / FOLDER / 'README.md'}: " + (f"{done['files']} files, {done['changed']} changed, {done['bytes']:,} bytes" if done else "already up to date"))


def keep_current(root: Path) -> None:
    """After a command that may have changed a run. A failure here never fails that command: the folder stays as it was and --check says so."""
    if os.environ.get("SIGMA_NO_LIBRARY") or not (root / "runs").is_dir():
        return
    try:
        if done := refresh(root):
            print(f"[library] folder refreshed: {done['changed']} files changed", file=sys.stderr)
    except Exception as exc:
        print(f"[library] warning: folder not refreshed ({type(exc).__name__}: {exc}); run sigma library map", file=sys.stderr)
